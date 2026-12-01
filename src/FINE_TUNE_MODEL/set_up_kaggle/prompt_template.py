# prompt_template.py - MỘT template duy nhất cho TRAIN và INFERENCE (v2)
#
# Nguồn chuẩn nằm ở src/shared/. Các thư mục khác (Drive, Colab) chỉ là bản sao
# do tool sync/đóng gói tạo ra, không sửa tay.
#
# Khác v1:
#   1. SYSTEM có thêm hướng dẫn: nhãn có thể thiếu -> model tự suy ra người nói/người nghe.
#   2. Dòng đoạn nguồn cho phép KHÔNG NHÃN:  [P3 | speech] <text>
#      (v1 luôn in đủ 4 trường, thiếu thì in "?" hoặc "None").
#   3. Chuỗi train kết thúc bằng "<|im_end|>" (không thêm "\n"), tránh TRL thêm EOS thứ hai.
import re
from typing import Dict, List, Optional

TEMPLATE_VERSION = "v2"

SYSTEM = (
    "Bạn là dịch giả tiểu thuyết Anh→Việt. Dịch từng đoạn [P#] trong <source>, "
    "tuân thủ tuyệt đối <pronouns>, <glossary>, <scene> và <style_guide>. "
    "Giữ đúng cảm xúc, ngập ngừng, tiếng động. Chỉ xuất bản dịch: mỗi đoạn bắt đầu "
    "bằng đúng nhãn [P#] tương ứng; không giải thích, không thêm hay bỏ đoạn. "
    "Nhãn của mỗi đoạn có thể thiếu người nói/người nghe/trạng thái: khi thiếu, hãy tự suy ra "
    "ai đang nói với ai từ văn bản rồi chọn xưng hô trong <pronouns> cho phù hợp với ngữ cảnh và cảm xúc."
)

# Giá trị coi là "không có nhãn": None, chuỗi rỗng, hoặc "-" (dấu gạch của bản Stage 1 cũ)
_MISSING = (None, "", "-")


def _has(value) -> bool:
    return value not in _MISSING


def _block(tag: str, lines: List[str]) -> str:
    body = "\n".join(lines) if lines else "(không có)"
    return f"<{tag}>\n{body}\n</{tag}>"


def _pronoun_line(r: Dict) -> str:
    who = f"{r['speaker']} → {r.get('listener') or '*'}"
    parts = [who, r.get("mode", "speech"), r.get("state", "normal")]
    if r.get("self"):
        parts.append(f"tự xưng: {r['self']}")
    if r.get("address"):
        parts.append(f"gọi: {r['address']}")
    if r.get("refer"):
        parts.append(f"nhắc đến: {r['refer']}")
    return "- " + " | ".join(parts)


def _para_line(p: Dict) -> str:
    """
    Có nhãn:    [P3 | speech | Arona>Sensei | worried] <text EN>
    Không nhãn: [P3 | speech] <text EN>      (model tự suy ra người nói/người nghe)
    Chỉ có state (hiếm): [P3 | speech | - | worried] <text EN>
    """
    parts = [p["id"], p.get("mode") or "narration"]
    spk, lst, st = p.get("speaker"), p.get("listener"), p.get("state")
    if _has(spk):
        parts.append(f"{spk}>{lst}" if _has(lst) else spk)
        parts.append(st if _has(st) else "-")
    elif _has(st):
        parts += ["-", st]
    return f"[{' | '.join(parts)}] {p['text']}"


def render_user(
    ctx: Dict,
    paras: List[Dict],
    prev: Optional[Dict] = None,
    examples: Optional[List[Dict]] = None,
) -> str:
    sc = ctx.get("scene", {})
    scene = [
        f"bối cảnh: {sc.get('location', '-')} | "
        f"thời gian: {sc.get('time', '-')} | "
        f"cảm xúc chủ đạo: {sc.get('mood', '-')}"
    ]
    if sc.get("summary"):
        scene.append(f"tóm tắt: {sc['summary']}")

    chars = []
    for c in ctx.get("characters", []):
        line = f"- {c['name']} ({c.get('gender', '?')})"
        if c.get("note"):
            line += f": {c['note']}"
        chars.append(line)

    gloss = []
    for g in ctx.get("glossary", []):
        line = f"- {g['src']} = {g['vi']}"
        if g.get("note"):
            line += f" ({g['note']})"
        gloss.append(line)

    out = [
        _block("style_guide", [ctx.get("style_guide", "")]),
        _block("scene", scene),
        _block("characters", chars),
        _block("pronouns", [_pronoun_line(r) for r in ctx.get("pronouns", [])]),
        _block("glossary", gloss),
        _block("facts", [f"- {f}" for f in ctx.get("facts", [])]),
    ]

    if prev:  # chỉ để tham khảo mạch văn, KHÔNG dịch lại
        pl = [f"EN: {s}" for s in prev["source"]] + [f"VI: {t}" for t in prev["target"]]
        out.append(_block("prev", pl))

    if examples:  # tối đa 2 ví dụ đã duyệt, cùng định dạng [P#]
        el = []
        for e in examples:
            el += [f"EN: {e['source']}", f"VI: {e['target']}"]
        out.append(_block("examples", el))

    out.append(_block("source", [_para_line(p) for p in paras]))
    return "\n".join(out)


def render_target(paras: List[Dict], target: List[str]) -> str:
    assert len(paras) == len(target), "số đoạn dịch phải bằng số đoạn nguồn"
    return "\n".join(f"[{p['id']}] {t}" for p, t in zip(paras, target))


def build_messages(ctx, paras, prev=None, examples=None, target=None):
    msgs = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": render_user(ctx, paras, prev, examples)},
    ]
    if target is not None:
        msgs.append({"role": "assistant", "content": render_target(paras, target)})
    return msgs


# ---- TRAIN: ghép chuỗi thủ công để tiền tố GIỐNG HỆT lúc inference ----
def build_prompt_text(tokenizer, ctx, paras, prev=None, examples=None):
    msgs = build_messages(ctx, paras, prev, examples)
    return tokenizer.apply_chat_template(
        msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False
    )


def build_train_text(tokenizer, ctx, paras, target, prev=None, examples=None):
    prompt = build_prompt_text(tokenizer, ctx, paras, prev, examples)
    full = prompt + render_target(paras, target) + "<|im_end|>"
    assert full.startswith(prompt)  # train == inference prefix
    return full


# ---- QA sau khi dịch (chạy trên Colab trước khi ghi translated_chunks.json) ----
def parse_output(text: str, paras: List[Dict]):
    got = dict(re.findall(r"^\[(P\d+)\]\s*(.*?)(?=^\[P\d+\]|\Z)", text, re.S | re.M))
    got = {k: v.strip() for k, v in got.items()}
    flags = []
    want = [p["id"] for p in paras]
    if list(got) != want:
        flags.append("para_mismatch")
    if "<think>" in text:
        flags.append("think_tag")
    if any(not v for v in got.values()):
        flags.append("empty_para")
    return got, flags
