r"""auto_label.py - Tầng 2: dùng Gemini hỗ trợ gán nhãn trên annotation_sheet.xlsx (chỉ chạy nếu Stage 2 xác nhận nhãn có ích).

Đặc điểm thiết kế:
  - Không ghi đè cột chính (mode/speaker/listener/state) hay cột confirmed khi chạy LLM; ghi vào cột riêng llm_*, qa_flag, confirmed_llm.
  - Bỏ qua dòng đã confirmed = Y (hoặc confirmed_llm = Y).
  - Gửi CẢ CHƯƠNG làm ngữ cảnh chỉ đọc, gán nhãn theo từng cảnh (cảnh > 80 đoạn mới chia nhỏ).
  - Chạy 2 lượt độc lập:
      * Lượt 1 (chỉ EN): suy mode, speaker, listener và state (thuần từ cảm xúc EN, tránh vòng tròn).
      * Lượt 2 (EN + VI + bảng pronoun_rules đảo ngược): xác định lại speaker/listener (KHÔNG suy state từ VI).
  - Tô màu theo hệ quả đại từ (resolve_rule + pronoun_qa):
      * Xanh nhạt: 2 lượt ra cùng bộ đại từ, không mâu thuẫn bản dịch gold, không state nhạy cảm.
      * Cam: 2 lượt lệch rule, hoặc mâu thuẫn đại từ bản dịch, hoặc nhân vật mới lệch nhãn thô, hoặc state nhạy cảm / không rõ.
  - Gộp nhanh sang cột chính sau khi duyệt: đánh 'Y' vào cột confirmed_llm rồi chạy --merge-llm.
  - Cache JSON thô theo hash trên đĩa để chạy lại không tốn quota.

Ví dụ:
  # Chạy thử không gọi API (xem số cảnh/request sẽ gửi)
  python auto_label.py --xlsx E:\...\annotation_sheet.xlsx --seed E:\...\seed --dry-run

  # Chạy gán nhãn (kèm ví dụ từ chương 1) trên chương 3
  python auto_label.py --xlsx E:\...\annotation_sheet.xlsx --seed E:\...\seed --few-shot-xlsx E:\...\annotation_sheet_annotated.xlsx --chapters 3

  # Gộp các dòng đã điền Y ở cột confirmed_llm sang mode/speaker/listener/state + confirmed=Y
  python auto_label.py --xlsx E:\...\annotation_sheet.xlsx --merge-llm

  # Đo độ chính xác llm_* so với bản gold (tách vùng xanh / vùng cam)
  python auto_label.py --xlsx E:\...\annotation_sheet_annotated.xlsx --seed E:\...\seed --eval-gold E:\...\annotation_sheet_annotated.xlsx --chapters 2
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
import warnings
from collections import defaultdict
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from stage1 import parse_chapters
from steps.step1_read_excel import MODES, STATES, read_rows
from steps.step4_seed_lookup import read_csv
from steps.step5_pronoun_rules import pos
from steps.step6c_qa_pronouns import QA, resolve_csv_rule
import dialogue_qa

PROMPT_VERSION = "v2"
MAX_SCENE_PARAS = 80
UNKNOWN_LABEL = "không rõ"
LLM_COLS = ["llm_mode", "llm_speaker", "llm_listener", "llm_state", "llm_conf", "llm_reason", "qa_flag", "confirmed_llm"]


# ---------------------------------------------------------------- Schema Pydantic (nạp muộn)
_MODELS = {}


def get_models():
    if not _MODELS:
        from typing import Literal
        from pydantic import BaseModel

        class ParaLabel(BaseModel):
            para: int
            mode: Literal["speech", "thought", "narration", "system", "sfx"]
            speaker: str
            listener: str = ""
            state: str = "normal"
            conf: Literal["high", "medium", "low"]
            reason: str

        class SceneLabels(BaseModel):
            items: list[ParaLabel]

        _MODELS.update(ParaLabel=ParaLabel, SceneLabels=SceneLabels)
    return _MODELS


# ---------------------------------------------------------------- Chuẩn bị tri thức nền
def split_scenes_rows(ch_rows):
    """Chia danh sách dòng của MỘT chương theo scene_break; cảnh > MAX_SCENE_PARAS sẽ cắt tiếp."""
    scenes, cur = [], []
    for r in ch_rows:
        brk = str(r.get("scene_break") or "").strip().upper() == "Y"
        if cur and brk:
            scenes.append(cur)
            cur = []
        cur.append(r)
    if cur:
        scenes.append(cur)

    batches = []
    for sc in scenes:
        for i in range(0, len(sc), MAX_SCENE_PARAS):
            batches.append(sc[i:i + MAX_SCENE_PARAS])
    return batches


def important_states(rules):
    """Đọc động các state có rule riêng (khác '*') từ pronoun_rules.csv."""
    found = sorted({(r.get("state") or "*").strip() for r in rules
                    if (r.get("confirmed") or "").strip().upper() == "Y"
                    and (r.get("state") or "*").strip() not in ("", "*")})
    return found or ["hostile", "panic"]


def invert_pronoun_rules(rules):
    """Đảo ngược pronoun_rules.csv: đại từ -> danh sách (speaker -> listener, mode, state) để LLM tham khảo."""
    by_pron = defaultdict(list)
    for r in rules:
        if (r.get("confirmed") or "").strip().upper() != "Y":
            continue
        pair = f"{r['speaker']} -> {r.get('listener') or '(trống)'} [{r.get('mode') or 'speech'}, {r.get('state') or '*'}]"
        for fld, role in ((r.get("self"), "tự xưng"), (r.get("address"), "gọi"), (r.get("refer"), "nhắc")):
            for tok in re.split(r"[/,]", fld or ""):
                tok = tok.strip()
                if tok:
                    by_pron[f"{role} '{tok}'"].append(pair)
    lines = []
    for k in sorted(by_pron):
        lines.append(f"- {k}: " + "; ".join(sorted(set(by_pron[k]))))
    return "\n".join(lines) or "(chưa có rule)"


def pick_few_shots(few_shot_xlsx, max_items=8):
    """Chọn tối đa max_items ví dụ đã gán tay từ Chương 1 (tránh rò rỉ sang Ch.2/3)."""
    if not few_shot_xlsx or not os.path.exists(few_shot_xlsx):
        return []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        rows = read_rows(few_shot_xlsx)
    ch1 = [r for r in rows if int(r["chapter"]) == 1 and str(r.get("confirmed") or "").upper() == "Y"]
    picked = []
    # Ưu tiên các ca khó: state đặc biệt (hostile/panic), nhóm, hoặc người nói khác Sensei
    for r in ch1:
        if r["mode"] in ("speech", "thought") and (
            r["state"] in ("hostile", "panic", "worried")
            or "," in str(r.get("listener") or "")
            or r.get("speaker") not in ("Sensei", "Narrator", "")
        ):
            picked.append(r)
        if len(picked) >= max_items:
            break
    return picked


def split_aliases(raw):
    return [x.strip() for x in re.split(r"[|;]", raw or "") if x.strip()]


def build_alias_map(chars):
    """Ánh xạ tên chính + mọi alias (không phân biệt hoa/thường) -> tên chuẩn trong characters.csv."""
    amap = {"narrator": "Narrator"}
    for c in chars:
        cname = (c.get("name") or "").strip()
        if not cname:
            continue
        amap[cname.lower()] = cname
        for al in split_aliases(c.get("aliases")):
            amap.setdefault(al.lower(), cname)
    return amap


def _normalize_char_field(val, alias_map=None):
    """Ánh xạ alias -> tên chính và sắp xếp thành viên nhóm theo bảng chữ cái."""
    v = (val or "").strip()
    if not v:
        return ""
    if alias_map and v.lower() in alias_map:
        v = alias_map[v.lower()]
    elif alias_map and "," in v:
        v = ", ".join(alias_map.get(x.strip().lower(), x.strip()) for x in v.split(",") if x.strip())
    if "," in v:
        v = ", ".join(sorted({x.strip() for x in v.split(",") if x.strip()}, key=lambda s: s.lower()))
    return v


def resolve_char_name(val, valid_names, alias_map=None):
    v = _normalize_char_field(val, alias_map)
    if not v:
        return ""
    if v in valid_names:
        return v
    if "," in v:
        parts = [x.strip() for x in v.split(",") if x.strip()]
        if all(p in valid_names for p in parts):
            return v
    return UNKNOWN_LABEL


def format_chars_block(chars):
    lines = []
    for c in chars:
        desc = (c.get("description") or "").strip()
        aliases = split_aliases(c.get("aliases"))
        al_txt = f" [tên gọi khác: {' | '.join(aliases)}]" if aliases else ""
        extra = f" | {desc}" if desc else ""
        lines.append(f"- {c['name']} ({c.get('kind') or 'person'}, {c.get('gender') or '?'}){al_txt}{extra}")
    lines.append(f"- {UNKNOWN_LABEL} (chỉ dùng khi thật sự không thể suy ra từ ngữ cảnh)")
    return "\n".join(lines)


def source_hints(ch_rows, chars):
    names = [c["name"] for c in chars if (c.get("kind") or "person") == "person"]
    hints = {}
    for segment in dialogue_qa.passages(ch_rows):
        guesses = dialogue_qa.infer_turns([r.get("source_en") for r in segment], names)
        hints.update((int(r["para"]), h) for r, h in zip(segment, guesses))
    return hints


def build_pass_prompt(ch_num, ch_rows, target_rows, chars, rules, focus_states, few_shots, with_vi=False, hints=None):
    allowed_names = [c["name"] for c in chars] + [UNKNOWN_LABEL]
    ctx_lines = []
    if hints is None:
        hints = source_hints(ch_rows, chars)
    for r in ch_rows:
        pa = int(r["para"])
        hint = hints.get(pa, {})
        en = str(r.get("source_en") or "").strip()
        if with_vi:
            vi = str(r.get("target_vi") or "").strip()
            ctx_lines.append(f"[{pa}] EN: {en} || VI: {vi}")
        else:
            ctx_lines.append(f"[{pa}] {en}")
        if hint.get("ambiguous"):
            ctx_lines.append("  Gợi ý EN mâu thuẫn, cần đọc lại người nói và người nghe.")
        elif hint:
            ctx_lines.append(f"  Gợi ý EN · {hint['speaker'] or '?'} → {hint['listener'] or '?'}"
                             f" · {', '.join(hint['evidence'])}")

    target_ids = [int(r["para"]) for r in target_rows]
    fs_block = ""
    if few_shots:
        fs_lines = []
        for ex in few_shots:
            vi_part = f" || VI: {ex['target_vi']}" if with_vi else ""
            fs_lines.append(
                f"- EN: {ex['source_en']}{vi_part}\n"
                f"  => mode={ex['mode']}, speaker={ex['speaker']}, listener={ex['listener'] or ''}, state={ex['state']}"
            )
        fs_block = "\n[VÍ DỤ MẪU TỪ CHƯƠNG 1]\n" + "\n".join(fs_lines) + "\n"

    vi_note = ""
    if with_vi:
        vi_note = (
            "\n[BẢNG THAM KHẢO XƯNG HÔ ĐẢO NGƯỢC (CHỈ LÀ BẰNG CHỨNG CHO speaker/listener)]\n"
            + invert_pronoun_rules(rules)
            + "\nLƯU Ý CHỐNG VÒNG TRÒN: Chỉ dùng bản dịch VI + bảng trên để suy `speaker` và `listener` "
            "(ví dụ: VI tự xưng 'em' và gọi 'thầy/Sensei' thì speaker là học sinh và listener là 'Sensei', KHÔNG ĐƯỢC gán ngược speaker='Sensei'). "
            "TUYỆT ĐỐI KHÔNG dùng đại từ tiếng Việt để suy `state` (state luôn đặt từ cảm xúc bản EN).\n"
        )

    return f"""Bạn đang gán nhãn ngữ cảnh hội thoại Chương {ch_num}.
Hãy đọc TOÀN BỘ ngữ cảnh Chương {ch_num} dưới đây, rồi trả về nhãn JSON cho ĐÚNG danh sách các đoạn mục tiêu: {target_ids}.
Dòng "Gợi ý EN" là dấu hiệu cần đối chiếu. Dấu ? biểu thị vai chưa rõ. Không mặc định hai người thay phiên nhau.

[DANH SÁCH NHÂN VẬT HỢP LỆ]
{format_chars_block(chars)}
{vi_note}{fs_block}
[QUY TẮC BẮT BUỘC]
1. `mode` thuộc: {MODES} (tuân thủ nghiêm ngặt dấu câu của đoạn gốc EN):
   - Đoạn bọc trong dấu ngoặc kép `"..."` hoặc `“...”` -> BẮT BUỘC `mode = "speech"` (kể cả lời thoại trong hồi tưởng; khi đó đặt `state = "recall"`).
   - Đoạn bọc trong dấu ngoặc đơn `'...'` hoặc `‘...’` -> BẮT BUỘC `mode = "thought"` (nếu là hồi tưởng hoặc tưởng tượng thì đặt `state = "recall"` hoặc `"imagine"`).
   - Đoạn bọc trong `「...」` (tin nhắn hệ thống, bảng thông báo, hoặc viết nhật ký/ghi chú) -> `mode = "system"` (nếu là viết nhật ký thì đặt `state = "write"`).
   - Tiếng động ngắn đứng riêng (`Bang!`, `Kwaaaaang!`, `BEEP!`) -> `mode = "sfx"`.
   - Còn lại là lời dẫn truyện -> `mode = "narration"`.
2. `speaker` và `listener`:
   - `narration` -> speaker = "Narrator", listener = "".
   - `sfx` / `system` -> speaker = "", listener = "".
   - `speech` / `thought` -> `speaker` PHẢI chọn đúng tên chính trong danh sách hợp lệ: {allowed_names} (nếu truyện dùng tên trong mục `[tên gọi khác: ...]` thì phải quy về tên chính). Nếu là độc thoại / chưa rõ người nghe thì `listener` = "".
   - QUY TẮC XÁC ĐỊNH `listener`: Nếu trong câu thoại có gọi trực tiếp tên hoặc danh xưng một người (vocative ở đầu/giữa/cuối câu, vd `"Sensei, ..."`, `"... right, Sensei?"`, `"Misaki, ..."`, `"Darling~"`), thì người được gọi đó GẦN NHƯ CHẮC CHẮN là `listener` (trừ khi đang nói với người thứ 3 về người đó).
   - Không tự bịa tên ngoài danh sách; nếu nhân vật chưa có trong danh sách thì chọn `{UNKNOWN_LABEL}` và giải thích ở `reason`.
3. `state` thuộc {STATES}:
   - Mặc định là `"normal"`.
   - Trọng tâm phân loại chính xác các state có rule xưng hô riêng: {focus_states} (chỉ dựa vào hành động/cảm xúc trong bản gốc EN).
   - Hướng dẫn chọn `state` sát cảm xúc câu thoại/suy nghĩ:
     * Câu hỏi ngạc nhiên, bối rối, nghi vấn chưa hiểu tình huống (`"Huh?"`, `"What do you mean...?"`, `"I-Is it...?"`) -> `"confused"`.
     * Quát mắng, nổi giận -> `"angry"`; thù địch, muốn giết/tấn công -> `"hostile"`; mỉa mai, châm chọc -> `"sarcastic"`.
     * Hoảng loạn, sợ hãi cực độ -> `"panic"`; lo lắng -> `"worried"`; van nài, cầu xin -> `"pleading"`; ăn năn, xin lỗi -> `"regret"`.
     * Buồn bã, bật khóc -> `"sad"`; đau đớn thể xác/bị thương -> `"suffer"`; mệt mỏi, thở dài (`Sigh...`, `tiring`) -> `"tired"`; khó chịu, bất an -> `"uncomfortable"`.
     * Hồi tưởng lại lời nói/ký ức quá khứ -> `"recall"`; tưởng tượng tình huống trong đầu -> `"imagine"`; ghi chép/nhật ký `「...」` -> `"write"`.
4. `reason`: trích 1 cụm ngắn (<= 15 từ) làm bằng chứng (ví dụ `"cô gái tóc xanh da trời xuất hiện trên tablet"`).

[NGỮ CẢNH TOÀN BỘ CHƯƠNG {ch_num}]
{chr(10).join(ctx_lines)}
"""


# ---------------------------------------------------------------- Cache + gọi Gemini
def load_gemini(timeout_ms=45000):
    from dotenv import load_dotenv
    from google import genai
    from google.genai import types

    env_path = Path(__file__).resolve().parents[2] / ".env"
    if env_path.exists():
        load_dotenv(env_path)
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise SystemExit(f"Thiếu GEMINI_API_KEY trong {env_path} hoặc biến môi trường.")
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=timeout_ms)), types


def call_cached_gemini(client, types_mod, model, prompt, cache_dir, meta_tag, retries=3, delay=0.0):
    os.makedirs(cache_dir, exist_ok=True)
    h = hashlib.sha256(f"{PROMPT_VERSION}|{model}|{prompt}".encode("utf-8")).hexdigest()[:20]
    cpath = os.path.join(cache_dir, f"{meta_tag}_{h}.json")
    M = get_models()
    if os.path.exists(cpath):
        raw = open(cpath, encoding="utf-8").read()
        return M["SceneLabels"].model_validate_json(raw), True

    if delay > 0:
        time.sleep(delay)

    for attempt in range(1, max(1, retries) + 1):
        try:
            resp = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types_mod.GenerateContentConfig(
                    temperature=0,
                    response_mime_type="application/json",
                    response_schema=M["SceneLabels"],
                ),
            )
            parsed = M["SceneLabels"].model_validate_json(resp.text)
            with open(cpath, "w", encoding="utf-8") as f:
                f.write(resp.text)
            return parsed, False
        except Exception as e:
            if attempt >= retries:
                raise
            wait = min(30, 3 * attempt)
            print(f"   lỗi API ({type(e).__name__}: {str(e)[:80]}), thử lại sau {wait}s...")
            time.sleep(wait)
    raise RuntimeError("Gọi Gemini thất bại")


# ---------------------------------------------------------------- Đối chiếu 2 lượt & tô màu theo hệ quả đại từ
def rule_sig(rule):
    if rule is None:
        return None
    return (
        (rule.get("self") or "").strip().lower(),
        (rule.get("address") or "").strip().lower(),
        (rule.get("refer") or "").strip().lower(),
    )


_SENSEI_WRONG_SELF_RX = re.compile(
    r"(?<![A-Za-zÀ-ỹ])(?:em xin lỗi|em không|em đã|em sẽ|em muốn|em nghĩ|cho dù em|cứ giận em|oán trách em|chúng em)(?![A-Za-zÀ-ỹ])",
    re.I,
)


def _detect_vocative(sen, valid_names, alias_map):
    """Nếu câu thoại gọi trực tiếp tên nhân vật ở đầu câu ('Sensei, ...') hoặc cuối câu ('..., Sensei?'), trả về tên chuẩn."""
    s = sen.strip().strip('"“”\'‘’').strip()
    if not s:
        return None
    if re.search(r"(?:\bI|\bme|\bno),\s*[^,]+[.!?]*$", s, re.I):
        return None
    # Bỏ qua dạng sở hữu ('s) hoặc đi sau giới từ/động từ ngôi 3
    for cand_low, canon in sorted((alias_map or {}).items(), key=lambda x: len(x[0]), reverse=True):
        if canon in ("Narrator", "Group", "People") or len(cand_low) < 3:
            continue
        esc = re.escape(cand_low)
        rx_start = re.compile(rf"^(?:[A-Za-z]-)?{esc}\s*[,!.?…~]", re.I)
        rx_end = re.compile(rf",\s*(?:[A-Za-z]-)?{esc}\s*[?.!…~]*$", re.I)
        if rx_start.search(s) or rx_end.search(s):
            return canon
    return None


def evaluate_dual_pass(r, p1, p2, rules, valid_names, focus_states, alias_map=None, hint=None):
    """Gộp kết quả 2 lượt và phân loại màu ('green' / 'orange') theo hệ quả đại từ."""
    ch, pa = int(r["chapter"]), int(r["para"])
    sen = str(r.get("source_en") or "").strip()
    tvi = str(r.get("target_vi") or "").strip()

    def norm_name(v):
        return resolve_char_name(v, valid_names, alias_map=alias_map)

    m1 = p1.mode if p1 else str(r.get("mode") or "narration")
    m2 = p2.mode if p2 else m1
    mode = m2 or m1

    s1 = norm_name(p1.speaker) if p1 else ""
    l1 = norm_name(p1.listener) if p1 else ""
    st1 = (p1.state if p1 and p1.state in STATES else "normal")

    s2 = norm_name(p2.speaker) if p2 else s1
    l2 = norm_name(p2.listener) if p2 else l1
    st2 = (p2.state if p2 and p2.state in STATES else "normal")

    # Chọn nhãn đề xuất: ưu tiên Lượt 2 cho speaker/listener, Lượt 1 (chỉ EN) cho state
    spk = s2 or s1
    lst = l2 if s2 else l1
    state = st1
    conf = (p2.conf if p2 else (p1.conf if p1 else "low"))
    reason = (p2.reason if p2 else (p1.reason if p1 else ""))

    if mode not in ("speech", "thought"):
        qa_flag = "ok" if m1 == m2 else f"khác mode ({m1} vs {m2})"
        color = "green" if (m1 == m2 and conf != "low") else "orange"
        return dict(mode=mode, speaker=("Narrator" if mode == "narration" else ""),
                    listener="", state=(state if state == "write" else "normal"),
                    conf=conf, reason=reason, qa_flag=qa_flag, color=color)

    r1 = resolve_csv_rule(rules, s1, l1, m1, st1, pos(ch, pa)) if s1 and s1 != UNKNOWN_LABEL else None
    r2 = resolve_csv_rule(rules, s2, l2, m2, st2, pos(ch, pa)) if s2 and s2 != UNKNOWN_LABEL else None
    sig1, sig2 = rule_sig(r1), rule_sig(r2)

    reasons = []
    if sig1 is not None or sig2 is not None:
        if sig1 != sig2:
            reasons.append(f"lệch rule 2 lượt ({s1}>{l1 or '-'} vs {s2}>{l2 or '-'})")
    else:
        # Ngoại lệ nhân vật mới chưa có rule: phải so nhãn thô
        if (s1, l1) != (s2, l2):
            reasons.append(f"chưa có rule, lệch nhãn ({s1}>{l1 or '-'} vs {s2}>{l2 or '-'})")

    # Kiểm tra dấu ngoặc vs mode (chống nhầm speech <-> thought)
    if sen:
        if sen[:1] in ('"', "“") and mode == "thought":
            reasons.append("lệch dấu ngoặc kép vs thought")
        elif sen[:1] in ("'", "‘") and sen[-1:] in ("'", "’") and mode == "speech":
            reasons.append("lệch dấu ngoặc đơn vs speech")

    # Kiểm tra vocative (gọi tên trực tiếp trong câu thoại) để nâng chất lượng listener
    if mode == "speech" and sen:
        hint = hint or {}
        if hint.get("ambiguous"):
            reasons.append("EN có nhiều vai khả dĩ")
        if hint.get("speaker") and hint["speaker"] != spk:
            reasons.append(f"EN gợi ý người nói {hint['speaker']}, dự đoán {spk}")
        voc = hint.get("listener")
        if not voc and not hint.get("ambiguous"):
            voc = _detect_vocative(sen, valid_names, alias_map)
        if voc and voc != spk:
            if not lst:
                lst = voc
            elif voc not in [x.strip() for x in lst.split(",")]:
                reasons.append(f"gọi trực tiếp '{voc}' nhưng listener='{lst}'")
        elif voc and voc == spk:
            reasons.append("Tên người nghe trùng người nói")

    # Kiểm tra ngược vai Sensei ngay cả khi cặp nhân vật mới chưa có rule trong pronoun_rules.csv
    if mode == "speech" and spk == "Sensei" and tvi and _SENSEI_WRONG_SELF_RX.search(tvi):
        reasons.append("nghi ngược vai Sensei (VI tự xưng em)")

    # Đối chiếu ngược chiều với đại từ trong bản dịch gold bằng rule của nhãn đề xuất
    r_sel = resolve_csv_rule(rules, spk, lst, mode, state, pos(ch, pa)) if spk and spk != UNKNOWN_LABEL else None
    if r_sel and tvi and not tvi.startswith("(gộp"):
        bad = QA.violations(tvi, r_sel.get("self"), r_sel.get("address"), r_sel.get("refer"), strict_roles=True)
        if bad:
            reasons.append(f"mâu thuẫn đại từ {bad}")

    if state in focus_states or st2 in focus_states:
        reasons.append(f"state nhạy cảm ({state}/{st2})")
    if spk in ("", UNKNOWN_LABEL) or lst == UNKNOWN_LABEL or conf == "low":
        reasons.append("thiếu/độ tin cậy thấp")

    color = "orange" if reasons else "green"
    qa_flag = "; ".join(reasons) if reasons else "ok"
    return dict(mode=mode, speaker=spk, listener=lst, state=state,
                conf=conf, reason=reason, qa_flag=qa_flag, color=color)


# ---------------------------------------------------------------- Ghi Excel an toàn & gộp cột duyệt
def _ensure_header_cols(ws, cols):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    header = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    col_idx = {h: i + 1 for i, h in enumerate(header) if h}
    added = []
    for col in cols:
        if col not in col_idx:
            c = len(header) + 1
            header.append(col)
            col_idx[col] = c
            cell = ws.cell(1, c, col)
            cell.font = Font(name="Arial", bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="3C3489")
            cell.alignment = Alignment(horizontal="center", vertical="center")
            ws.column_dimensions[get_column_letter(c)].width = 24 if col in ("llm_reason", "qa_flag") else 14
            added.append(col)
    return col_idx, added


def _restore_dropdowns(wb, ws, col_idx):
    """Khôi phục/thêm dropdown trên các cột chính + llm_* + confirmed_llm dựa vào sheet Lists (nếu thiếu)."""
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    if ws.max_row < 2:
        return
    last = ws.max_row
    existing = " ".join(str(dv.sqref) for dv in ws.data_validations.dataValidation)

    formulas = {}
    if "Lists" in wb.sheetnames:
        lws = wb["Lists"]
        l_hdr = {str(lws.cell(1, c).value).strip(): c
                 for c in range(1, lws.max_column + 1) if lws.cell(1, c).value is not None}
        if "state" in l_hdr:
            sc = l_hdr["state"]
            cur_states = [str(lws.cell(r, sc).value).strip() for r in range(2, lws.max_row + 1)
                          if lws.cell(r, sc).value is not None]
            next_row = 2 + len(cur_states)
            for st_val in STATES:
                if st_val not in cur_states:
                    lws.cell(next_row, sc, st_val)
                    cur_states.append(st_val)
                    next_row += 1
        for key in ("mode", "speaker", "listener", "state", "confirmed"):
            c = l_hdr.get(key)
            if not c:
                continue
            r_last = max((r for r in range(2, lws.max_row + 1) if lws.cell(r, c).value is not None), default=1)
            if r_last >= 2:
                col_let = get_column_letter(c)
                formulas[key] = f"Lists!${col_let}$2:${col_let}${r_last}"

    formulas.setdefault("mode", '"' + ",".join(MODES) + '"')
    formulas.setdefault("state", '"' + ",".join(STATES) + '"')
    formulas.setdefault("confirmed", '"Y"')

    col_to_key = {
        "mode": "mode", "llm_mode": "mode",
        "speaker": "speaker", "llm_speaker": "speaker",
        "listener": "listener", "llm_listener": "listener",
        "state": "state", "llm_state": "state",
        "confirmed": "confirmed", "confirmed_llm": "confirmed", "comfirmed_llm": "confirmed",
    }
    by_formula = defaultdict(list)
    for col_name, key in col_to_key.items():
        c = col_idx.get(col_name)
        f = formulas.get(key)
        if not c or not f:
            continue
        let = get_column_letter(c)
        if not re.search(rf"(?<![A-Z]){let}2\b", existing):
            by_formula[f].append(f"{let}2:{let}{last}")

    for f, refs in by_formula.items():
        dv = DataValidation(type="list", formula1=f, allow_blank=True)
        ws.add_data_validation(dv)
        for ref in refs:
            dv.add(ref)


def _safe_save(wb, xlsx_path, out_path, bak_suffix=".bak"):
    same = os.path.abspath(xlsx_path) == os.path.abspath(out_path)
    if same and os.path.exists(out_path):
        try:
            with open(out_path, "a+b"):
                pass
        except PermissionError:
            raise SystemExit(
                f"LỖI: Không ghi được {out_path} (file đang mở trong Excel?). "
                f"Hãy đóng file Excel rồi chạy lại, hoặc truyền --out <file_mới>."
            )
        bak_path = xlsx_path + bak_suffix
        if bak_suffix == ".before_merge.bak" and os.path.exists(bak_path):
            shutil.copyfile(xlsx_path, xlsx_path + ".last_merge.bak")
        else:
            shutil.copyfile(xlsx_path, bak_path)
    try:
        wb.save(out_path)
    except PermissionError:
        raise SystemExit(
            f"LỖI: Không ghi được {out_path} (file đang mở trong Excel?). "
            f"Hãy đóng file Excel rồi chạy lại, hoặc truyền --out <file_mới>."
        )


def write_llm_columns(xlsx_path, out_path, updates_by_key):
    from openpyxl import load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        wb = load_workbook(xlsx_path)
    ws = wb["Annotate"] if "Annotate" in wb.sheetnames else wb.worksheets[0]
    col_idx, _ = _ensure_header_cols(ws, LLM_COLS)
    _restore_dropdowns(wb, ws, col_idx)

    green_fill = PatternFill("solid", fgColor="E2EFDA")
    orange_fill = PatternFill("solid", fgColor="FCE4D6")

    ch_col, pa_col, conf_col = col_idx["chapter"], col_idx["para"], col_idx["confirmed"]
    cllm_col = col_idx.get("confirmed_llm") or col_idx.get("comfirmed_llm")
    written = 0
    for row_num in range(2, ws.max_row + 1):
        ch_v = ws.cell(row_num, ch_col).value
        pa_v = ws.cell(row_num, pa_col).value
        if ch_v is None or pa_v is None:
            continue
        if str(ws.cell(row_num, conf_col).value or "").strip().upper() == "Y":
            continue  # tuyệt đối không ghi đè dòng đã duyệt
        if cllm_col and str(ws.cell(row_num, cllm_col).value or "").strip().upper() == "Y":
            continue
        res = updates_by_key.get((int(ch_v), int(pa_v)))
        if not res:
            continue
        fill = green_fill if res["color"] == "green" else orange_fill
        mapping = {
            "llm_mode": res["mode"],
            "llm_speaker": res["speaker"],
            "llm_listener": res["listener"],
            "llm_state": res["state"],
            "llm_conf": res["conf"],
            "llm_reason": res["reason"],
            "qa_flag": res["qa_flag"],
        }
        for k, val in mapping.items():
            cell = ws.cell(row_num, col_idx[k])
            cell.value = val if val != "" else None
            cell.fill = fill
            cell.font = Font(name="Arial", size=10)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        written += 1

    _safe_save(wb, xlsx_path, out_path, bak_suffix=".bak")
    return written


def _normalize_merged_labels(lm, ls, ll, lst, sen, alias_map):
    """Chuẩn hóa mode/state theo Phương án A và ánh xạ alias/thứ tự nhóm trước khi gộp."""
    if lm == "write":
        lm, ls, ll, lst = "system", "", "", "write"
    elif lm in ("recall", "imagine"):
        if lst in ("", "normal"):
            lst = lm
        lm = "thought" if (sen[:1] in ("'", "‘") and sen[-1:] in ("'", "’")) else "speech"
    if lst == "tried":
        lst = "tired"
    return lm, _normalize_char_field(ls, alias_map), _normalize_char_field(ll, alias_map), lst
    if not val:
        return True
    if val in valid_names or (allow_narrator and val == "Narrator"):
        return True
    parts = [x.strip() for x in val.split(",") if x.strip()]
    return bool(parts) and all(p in valid_names for p in parts)


def merge_llm_to_main(xlsx_path, out_path, chapters=None, seed_dir=None, dry_run=False):
    """Gộp các dòng đã đánh confirmed_llm = Y sang mode/speaker/listener/state và đặt confirmed = Y."""
    from openpyxl import load_workbook
    from openpyxl.styles import Font, PatternFill

    valid_names = None
    alias_map = None
    if seed_dir:
        chars = read_csv(os.path.join(seed_dir, "characters.csv"))
        valid_names = {c["name"] for c in chars if (c.get("name") or "").strip()}
        alias_map = build_alias_map(chars)

    wanted = parse_chapters(chapters) if chapters else None

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        wb = load_workbook(xlsx_path)
    ws = wb["Annotate"] if "Annotate" in wb.sheetnames else wb.worksheets[0]

    header = [str(c.value).strip() if c.value is not None else "" for c in ws[1]]
    col_idx = {h: i + 1 for i, h in enumerate(header) if h}

    need_main = ["chapter", "para", "mode", "speaker", "listener", "state", "confirmed"]
    need_llm = ["llm_mode", "llm_speaker", "llm_listener", "llm_state"]
    missing = [c for c in need_main + need_llm if c not in col_idx]
    if missing:
        raise SystemExit(f"Excel thiếu cột bắt buộc để gộp: {missing}")

    cllm_col = col_idx.get("confirmed_llm") or col_idx.get("comfirmed_llm")
    if not cllm_col:
        col_idx, added = _ensure_header_cols(ws, ["confirmed_llm"])
        _restore_dropdowns(wb, ws, col_idx)
        if not dry_run:
            _safe_save(wb, xlsx_path, out_path, bak_suffix=".before_merge.bak")
        print(f"Đã thêm cột {added[0]} vào {out_path} (chỉ đọc ở chế độ --dry-run)." if dry_run
              else f"Đã thêm cột {added[0]} (và khôi phục dropdown) vào {out_path}.")
        print("Hãy mở Excel, gõ Y vào cột confirmed_llm ở các dòng bạn đồng ý, lưu và đóng Excel rồi chạy lại --merge-llm.")
        return {"merged": 0, "already_confirmed": 0, "not_approved": 0, "errors": [], "added_col": True}

    _restore_dropdowns(wb, ws, col_idx)

    merged = already_conf = not_approved = 0
    errors = []
    norm = lambda v: "" if v is None else str(v).strip()
    clear_fill = PatternFill(fill_type=None)
    cell_font = Font(name="Arial", size=10)

    for row_num in range(2, ws.max_row + 1):
        ch_v = ws.cell(row_num, col_idx["chapter"]).value
        pa_v = ws.cell(row_num, col_idx["para"]).value
        if ch_v is None or pa_v is None:
            continue
        ch, pa = int(ch_v), int(pa_v)
        if wanted is not None and ch not in wanted:
            continue
        is_conf = norm(ws.cell(row_num, col_idx["confirmed"]).value).upper() == "Y"
        is_cllm = norm(ws.cell(row_num, cllm_col).value).upper() == "Y"
        lm = norm(ws.cell(row_num, col_idx["llm_mode"]).value)
        ls = norm(ws.cell(row_num, col_idx["llm_speaker"]).value)
        ll = norm(ws.cell(row_num, col_idx["llm_listener"]).value)
        lst = norm(ws.cell(row_num, col_idx["llm_state"]).value) or ("normal" if lm else "")
        sen = norm(ws.cell(row_num, col_idx["source_en"]).value) if "source_en" in col_idx else ""

        if not is_cllm or not lm:
            if is_conf:
                already_conf += 1
            else:
                not_approved += 1
            continue

        lm, ls, ll, lst = _normalize_merged_labels(lm, ls, ll, lst, sen, alias_map)

        cur_m = norm(ws.cell(row_num, col_idx["mode"]).value)
        cur_s = norm(ws.cell(row_num, col_idx["speaker"]).value)
        cur_l = norm(ws.cell(row_num, col_idx["listener"]).value)
        cur_st = norm(ws.cell(row_num, col_idx["state"]).value)
        if is_conf and (cur_m, cur_s, cur_l, cur_st) == (lm, ls, ll, lst):
            already_conf += 1
            continue

        row_errs = []
        if lm not in MODES:
            row_errs.append(f"llm_mode '{lm}' không hợp lệ")
        if UNKNOWN_LABEL in ls.lower():
            row_errs.append(f"llm_speaker còn '{ls}'")
        if UNKNOWN_LABEL in ll.lower():
            row_errs.append(f"llm_listener còn '{ll}'")
        if lm in ("speech", "thought") and not ls:
            row_errs.append(f"{lm} mà thiếu llm_speaker")
        if lst not in STATES:
            row_errs.append(f"llm_state '{lst}' không hợp lệ")
        if valid_names is not None:
            if ls and not _valid_name_tokens(ls, valid_names, allow_narrator=(lm == "narration")):
                row_errs.append(f"llm_speaker '{ls}' chưa có trong characters.csv")
            if ll and not _valid_name_tokens(ll, valid_names, allow_narrator=False):
                row_errs.append(f"llm_listener '{ll}' chưa có trong characters.csv")

        if row_errs:
            errors.append((row_num, ch, pa, "; ".join(row_errs)))
            continue

        if not dry_run:
            updates = {
                "mode": lm,
                "speaker": ls if ls else None,
                "listener": ll if ll else None,
                "state": lst,
                "confirmed": "Y",
            }
            for k, val in updates.items():
                cell = ws.cell(row_num, col_idx[k])
                cell.value = val
                cell.fill = clear_fill
                cell.font = cell_font
            # Đồng bộ ngược lại cột llm_* nếu đã chuẩn hóa theo Phương án A / alias
            ws.cell(row_num, col_idx["llm_mode"]).value = lm
            ws.cell(row_num, col_idx["llm_speaker"]).value = ls if ls else None
            ws.cell(row_num, col_idx["llm_listener"]).value = ll if ll else None
            ws.cell(row_num, col_idx["llm_state"]).value = lst
        merged += 1

    if not dry_run and merged > 0:
        _safe_save(wb, xlsx_path, out_path, bak_suffix=".before_merge.bak")

    prefix = "[DRY-RUN] " if dry_run else ""
    print(f"{prefix}Kết quả gộp confirmed_llm -> cột chính:")
    print(f"  - Đã/sẽ gộp (+ confirmed=Y): {merged} dòng")
    print(f"  - Giữ nguyên (đã confirmed=Y trước): {already_conf} dòng")
    print(f"  - Chưa đánh dấu confirmed_llm=Y: {not_approved} dòng")
    print(f"  - Bỏ qua do lỗi dữ liệu llm_*: {len(errors)} dòng")
    for rnum, ch, pa, msg in errors[:30]:
        print(f"      * Dòng {rnum} [Ch.{ch}:{pa}]: {msg}")
    if len(errors) > 30:
        print(f"      ... còn {len(errors) - 30} lỗi nữa")
    if not dry_run and merged > 0:
        print(f"Đã lưu vào {out_path}.")

    return {
        "merged": merged,
        "already_confirmed": already_conf,
        "not_approved": not_approved,
        "errors": errors,
        "added_col": False,
    }


def eval_against_gold(rows, updates_by_key):
    """Đo độ chính xác vùng xanh vs vùng cam so với nhãn gold."""
    stats = {c: [0, 0, 0, 0] for c in ("green", "orange", "all")}  # [total, spk_ok, lst_ok, state_ok]
    norm = lambda v: "" if v is None else str(v).strip()
    for r in rows:
        key = (int(r["chapter"]), int(r["para"]))
        pred = updates_by_key.get(key)
        if not pred or norm(r.get("mode")) not in ("speech", "thought"):
            continue
        for bucket in (pred["color"], "all"):
            stats[bucket][0] += 1
            stats[bucket][1] += int(norm(r.get("speaker")) == norm(pred["speaker"]))
            stats[bucket][2] += int(norm(r.get("listener")) == norm(pred["listener"]))
            stats[bucket][3] += int(norm(r.get("state")) == norm(pred["state"]))
    print("\n=== ĐÁNH GIÁ LLM SO VỚI NHÃN GOLD (speech + thought) ===")
    for b in ("green", "orange", "all"):
        n, sp, ls, st = stats[b]
        if not n:
            print(f"  {b:<7}: 0 đoạn")
            continue
        print(f"  {b:<7} ({n:>3} đoạn): speaker={sp}/{n} ({sp/n:.1%}), "
              f"listener={ls}/{n} ({ls/n:.1%}), state={st}/{n} ({st/n:.1%})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xlsx", required=True)
    ap.add_argument("--seed", help="thư mục seed (bắt buộc khi gọi LLM; tuỳ chọn để kiểm tên khi --merge-llm)")
    ap.add_argument("--out", help="file Excel đầu ra (mặc định ghi đè --xlsx kèm file sao lưu)")
    ap.add_argument("--chapters", help="chỉ xử lý các chương này, vd 3 hoặc 3-4")
    # ap.add_argument("--model", default="gemini-2.5-flash")
    ap.add_argument("--model", default="gemini-3.1-flash-lite")
    ap.add_argument("--model-2", help="tuỳ chọn: model khác cho lượt 2 (mặc định dùng chung --model)")
    ap.add_argument("--few-shot-xlsx", help="Excel Ch.1-2 đã duyệt để rút ví dụ mẫu từ Chương 1")
    ap.add_argument("--cache-dir", help="thư mục lưu JSON thô + cache (mặc định <thư_mục_xlsx>/llm_cache)")
    ap.add_argument("--delay", type=float, default=0.0, help="nghỉ giữa các request (giây) để tránh vượt RPM")
    ap.add_argument("--retries", type=int, default=3, help="số lần thử lại khi lỗi mạng/503 (mặc định 3)")
    ap.add_argument("--eval-gold", help="Excel gold để chấm độ chính xác vùng xanh/cam (không ghi đè)")
    ap.add_argument("--merge-llm", action="store_true",
                    help="gộp các dòng confirmed_llm=Y sang mode/speaker/listener/state + confirmed=Y (không gọi API)")
    ap.add_argument("--dry-run", action="store_true", help="chạy thử không gọi Gemini / không ghi file")
    a = ap.parse_args()

    if a.merge_llm:
        out_path = a.out or a.xlsx
        merge_llm_to_main(a.xlsx, out_path, chapters=a.chapters, seed_dir=a.seed, dry_run=a.dry_run)
        return

    if not a.seed:
        ap.error("--seed là bắt buộc (trừ khi dùng --merge-llm).")

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        rows = read_rows(a.xlsx)
    wanted = parse_chapters(a.chapters) if a.chapters else None
    if wanted is not None:
        rows = [r for r in rows if int(r["chapter"]) in wanted]
    if not rows:
        raise SystemExit("Không có dòng nào để xử lý.")

    chars = read_csv(os.path.join(a.seed, "characters.csv"))
    rules = read_csv(os.path.join(a.seed, "pronoun_rules.csv"))
    valid_names = {c["name"] for c in chars}
    alias_map = build_alias_map(chars)
    focus_states = important_states(rules)
    few_shots = pick_few_shots(a.few_shot_xlsx)
    cache_dir = a.cache_dir or os.path.join(os.path.dirname(os.path.abspath(a.xlsx)), "llm_cache")

    by_ch = defaultdict(list)
    for r in rows:
        by_ch[int(r["chapter"])].append(r)

    def _is_done(row):
        return (
            str(row.get("confirmed") or "").strip().upper() == "Y"
            or str(row.get("confirmed_llm") or row.get("comfirmed_llm") or "").strip().upper() == "Y"
        )

    plan = []
    for ch, ch_rows in sorted(by_ch.items()):
        ch_rows.sort(key=lambda x: int(x["para"]))
        for batch in split_scenes_rows(ch_rows):
            need = [r for r in batch if (a.eval_gold or not _is_done(r))]
            if need:
                plan.append((ch, ch_rows, batch, need))

    print(f"Chuẩn bị xử lý {len(plan)} cảnh/lô ({sum(len(x[3]) for x in plan)} đoạn) "
          f"| state trọng tâm: {focus_states} | few-shot Ch.1: {len(few_shots)}")
    if a.dry_run:
        for ch, _, batch, need in plan:
            print(f"  - Ch.{ch} đoạn {batch[0]['para']}-{batch[-1]['para']}: {len(need)} đoạn (2 lượt = 2 requests)")
        print(f"[DRY-RUN] Tổng dự kiến: {len(plan) * 2} requests (cache: {cache_dir}).")
        return

    client, types_mod = load_gemini()
    m1 = a.model
    m2 = a.model_2 or a.model
    updates_by_key = {}
    hits_cache = calls_api = 0
    retries = max(1, a.retries)

    for ch, ch_rows, batch, need in plan:
        tag = f"ch{ch}_p{batch[0]['para']}-{batch[-1]['para']}"
        hints = source_hints(ch_rows, chars)
        p1_prompt = build_pass_prompt(ch, ch_rows, need, chars, rules, focus_states, few_shots, with_vi=False, hints=hints)
        p2_prompt = build_pass_prompt(ch, ch_rows, need, chars, rules, focus_states, few_shots, with_vi=True, hints=hints)

        res1, c1 = call_cached_gemini(client, types_mod, m1, p1_prompt, cache_dir, tag + "_en", retries=retries, delay=a.delay)
        res2, c2 = call_cached_gemini(client, types_mod, m2, p2_prompt, cache_dir, tag + "_envi", retries=retries, delay=a.delay)
        hits_cache += int(c1) + int(c2)
        calls_api += int(not c1) + int(not c2)

        map1 = {it.para: it for it in res1.items}
        map2 = {it.para: it for it in res2.items}
        for r in need:
            pa = int(r["para"])
            updates_by_key[(ch, pa)] = evaluate_dual_pass(
                r, map1.get(pa), map2.get(pa), rules, valid_names, focus_states, alias_map=alias_map, hint=hints[pa]
            )

    n_green = sum(1 for v in updates_by_key.values() if v["color"] == "green")
    n_orange = sum(1 for v in updates_by_key.values() if v["color"] == "orange")
    print(f"Hoàn tất: {len(updates_by_key)} đoạn (xanh={n_green}, cam={n_orange}) | "
          f"gọi API={calls_api}, dùng cache={hits_cache}")

    if a.eval_gold:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            gold_rows = read_rows(a.eval_gold)
        if wanted is not None:
            gold_rows = [r for r in gold_rows if int(r["chapter"]) in wanted]
        eval_against_gold(gold_rows, updates_by_key)
        return

    out_path = a.out or a.xlsx
    written = write_llm_columns(a.xlsx, out_path, updates_by_key)
    print(f"Đã ghi {written} dòng vào {out_path} (cột riêng llm_*; các dòng confirmed=Y được giữ nguyên).")


if __name__ == "__main__":
    main()
