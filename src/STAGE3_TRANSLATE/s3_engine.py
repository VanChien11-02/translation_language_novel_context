"""s3_engine.py - lõi dịch của Stage 3: thử lại, chia đôi chunk, dịch tiếp sau khi bị ngắt (mục B, D, F của fix list).

Module này KHÔNG import torch/unsloth: nó nhận một hàm `generate(rec, decode) -> (text, stats)` từ bên ngoài (s3_model.py trên GPU,
hoặc model giả khi test). Nhờ vậy toàn bộ logic thử lại / ghi file / chạy tiếp test được trên máy thường.

Chuỗi thử lại cho MỘT chunk (đề xuất ở fix list mục 5; mỗi bước là một lần gọi generate, tổng tối đa EngineConfig.max_calls):
  1. greedy, repetition_penalty 1,10 (Qwen: bật cấm token Hán qua EngineConfig.ban_cjk)
  2. greedy, repetition_penalty khác: 1,15 nếu lỗi là lặp / chữ lạ, ngược lại 1,05
  3. lấy mẫu T = 0,3, seed 1          (có nguy cơ vòng lặp nên chỉ dùng sau khi greedy thất bại; luôn kiểm tra lại)
  4. chia chunk làm đôi, mỗi nửa: greedy 1,10 rồi (nếu còn lỗi) greedy khác; ghép lại và kiểm tra trên CẢ chunk
  5. model dự phòng (tuỳ chọn, hàm fallback truyền vào)
  6. hết cách: giữ lần thử ÍT LỖI NHẤT, status = needs_review (cấu trúc còn đúng) hoặc failed (cấu trúc hỏng)
Mỗi chunk được ghi ngay khi xong; chạy lại thì bỏ qua chunk đã xong.
"""
import os
import time
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone

import s3_common as C
import s3_checks as K
import s3_run as R
import s3_validate as V
import quality_checks as Q

STATUS_OK, STATUS_REVIEW, STATUS_FAILED = "ok", "needs_review", "failed"


@dataclass(frozen=True)
class Decode:
    """Một cấu hình giải mã. Ghi vào kết quả để biết bản dịch sinh ra bằng cấu hình nào."""
    name: str
    greedy: bool = True
    repetition_penalty: float = 1.10
    temperature: float = 0.3
    top_p: float = 0.9
    seed: int = None
    ban_cjk: bool = False

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class EngineConfig:
    max_calls: int = 7            # tổng số lần gọi generate tối đa cho một chunk (kể cả hai nửa khi chia đôi)
    whole_attempts: int = 3       # số lần thử trên cả chunk trước khi chia đôi
    allow_split: bool = True
    ban_cjk: bool = False         # đặt True cho Qwen
    stop_on_hard_free: bool = True


def tail_repeats(ids, max_n=32, base=24, floor=6):
    """Đuôi của dãy token có phải một cụm n token (n <= max_n) lặp liên tiếp không? Trả về (n, số lần lặp) hoặc None.
    Số lần lặp tối thiểu = max(floor, ceil(base / n)): cụm càng ngắn càng cần lặp nhiều. Dùng để dừng sinh sớm khi model rơi vào
    vòng lặp (xem s3_model.py). Ngưỡng là heuristic, CHƯA hiệu chỉnh trên GPU."""
    total = len(ids)
    for n in range(1, max_n + 1):
        need = max(floor, -(-base // n))
        if total < n * need:
            continue
        unit = list(ids[total - n:])
        if list(ids[total - n * need:]) == unit * need:
            return n, need
    return None


# ------------------------------------------------------------------ chia đôi chunk
def split_record(rec):
    """Chia chunk thành hai nửa gần bằng nhau về số ký tự; mỗi nửa đánh lại nhãn P1.. (model được train với P1..Pn).
    Ngữ cảnh (context, examples) giữ nguyên. Trả về [nửa 1, nửa 2] hoặc None nếu chunk chỉ có một đoạn."""
    paras = rec["paras"]
    if len(paras) < 2:
        return None
    total, acc, cut, best = sum(len(p["text"]) for p in paras), 0, 1, None
    for i in range(1, len(paras)):
        acc += len(paras[i - 1]["text"])
        gap = abs(total / 2 - acc)
        if best is None or gap < best:
            best, cut = gap, i
    halves = []
    for k, part in enumerate((paras[:cut], paras[cut:]), start=1):
        sub = dict(rec)
        sub["paras"] = [dict(p, id=f"P{i}") for i, p in enumerate(part, start=1)]
        sub["orig_ids"] = [p["id"] for p in part]
        sub["chunk_id"] = f"{rec['chunk_id']}.h{k}"
        sub["para_start"], sub["para_end"] = part[0]["para"], part[-1]["para"] + 1
        halves.append(sub)
    return halves


def _merge_halves(halves, texts):
    """Ghép đầu ra của hai nửa về nhãn gốc của chunk. Nửa nào thiếu đoạn thì các đoạn đó vắng mặt (kiểm tra sau sẽ báo)."""
    lines = []
    for sub, text in zip(halves, texts):
        got = Q.paragraphs(text or "")
        for new_id, orig_id in zip((p["id"] for p in sub["paras"]), sub["orig_ids"]):
            if new_id in got:
                lines.append(f"[{orig_id}] {got[new_id]}")
    return "\n".join(lines)


# ------------------------------------------------------------------ dịch một chunk
class _Run:
    """Trạng thái của một lần dịch một chunk: đếm lần gọi, ghi nhật ký, giữ các ứng viên."""

    def __init__(self, rec, generate, cfg, check_cfg):
        self.rec, self.generate, self.cfg, self.check_cfg = rec, generate, cfg, check_cfg
        self.calls, self.log, self.cands = 0, [], []

    def left(self):
        return self.cfg.max_calls - self.calls

    def decode(self, name, **kw):
        return Decode(name=name, ban_cjk=self.cfg.ban_cjk, **kw)

    def call(self, rec, decode, scope, gen=None):
        """Một lần gọi generate + kiểm tra. Lỗi trong generate (hết VRAM...) được ghi lại và coi như không có đầu ra."""
        self.calls += 1
        t0 = time.perf_counter()
        err, text, stats = None, "", {}
        try:
            text, stats = (gen or self.generate)(rec, decode)
            stats = stats or {}
        except Exception as e:                                         # noqa: BLE001 - chuỗi thử lại phải sống sót qua lỗi GPU
            err = f"{type(e).__name__}: {e}"[:300]
        res = K.check_output(rec, text, self.check_cfg)
        self.log.append({"n": self.calls, "scope": scope, "decode": decode.to_dict(), "seconds": round(time.perf_counter() - t0, 2),
                         "tokens_in": stats.get("tokens_in"), "tokens_out": stats.get("tokens_out"), "stopped": stats.get("stopped"),
                         "prompt_sha": stats.get("prompt_sha"), "flags": res["flags"], "hard": res["hard"], "error": err})
        return text, res

    def keep(self, text, res, scope, decode):
        self.cands.append({"text": text, "res": res, "scope": scope, "decode": decode})


def _alt_decode(run, last_res):
    bad = {"loop_hard", "char_run_hard", "cjk"}
    rep = 1.15 if (last_res and bad & set(last_res["hard"])) else 1.05
    return run.decode(f"greedy_r{round(rep * 100)}", greedy=True, repetition_penalty=rep)


def translate_chunk(rec, generate, cfg=None, check_cfg=None, fallback=None):
    """Dịch một chunk theo chuỗi thử lại (xem đầu file). Trả về dict kết quả (một dòng translated_chunks.jsonl, chưa gồm meta).
    fallback: hàm generate khác (model còn lại) hoặc None."""
    cfg = cfg or EngineConfig()
    run = _Run(rec, generate, cfg, check_cfg)
    last = None

    # ---- 1-3: cả chunk
    for i in range(cfg.whole_attempts):
        if run.left() <= 0:
            break
        if i == 0:
            d = run.decode("greedy_r110", greedy=True, repetition_penalty=1.10)
        elif i == 1:
            d = _alt_decode(run, last)
        else:
            d = run.decode("sample_t03_s1", greedy=False, repetition_penalty=1.05, temperature=0.3, top_p=0.9, seed=1)
        text, last = run.call(rec, d, "chunk")
        run.keep(text, last, "chunk", d)
        if not last["hard"]:
            return _finish(rec, run)

    # ---- 4: chia đôi
    halves = split_record(rec) if cfg.allow_split else None
    if halves and run.left() >= 2:
        texts, used = [], []
        for k, sub in enumerate(halves):
            budget = run.left() - (len(halves) - 1 - k)               # chừa ít nhất một lần cho nửa còn lại
            h_best, h_res = "", None
            for j in range(min(2, budget)):
                d = run.decode("greedy_r110", greedy=True, repetition_penalty=1.10) if j == 0 else _alt_decode(run, h_res)
                text, res = run.call(sub, d, f"half{k + 1}")
                if h_res is None or K.rank(res) < K.rank(h_res):
                    h_best, h_res = text, res
                if not res["hard"]:
                    break
            texts.append(h_best)
            used.append(h_res is not None)
        if all(used):
            merged = _merge_halves(halves, texts)
            res = K.check_output(rec, merged, check_cfg)
            run.log.append({"n": None, "scope": "merged", "flags": res["flags"], "hard": res["hard"]})
            run.keep(merged, res, "split", Decode("split_halves"))
            if not res["hard"]:
                return _finish(rec, run)

    # ---- 5: model dự phòng
    if fallback is not None and run.left() > 0:
        d = run.decode("fallback_greedy", greedy=True, repetition_penalty=1.10)
        text, res = run.call(rec, d, "fallback", gen=fallback)
        run.keep(text, res, "fallback", d)
    return _finish(rec, run)


def _finish(rec, run):
    best = min(run.cands, key=lambda c: K.rank(c["res"]), default=None)     # min giữ ứng viên đứng trước khi hoà
    if best is None:                                                         # không có lần gọi nào (max_calls = 0)
        res, text, decode, scope = K.check_output(rec, ""), "", None, None
    else:
        res, text, decode, scope = best["res"], best["text"], best["decode"], best["scope"]
    if not res["hard"]:
        status = STATUS_OK
    elif res["structural"]:
        status = STATUS_FAILED
    else:
        status = STATUS_REVIEW
    return {"chunk_id": rec["chunk_id"], "chapter": rec["chapter"], "chunk_index": rec.get("chunk_index"),
            "para_start": rec["para_start"], "para_end": rec["para_end"],
            "para_ids": [p["id"] for p in rec["paras"]], "para_numbers": [p["para"] for p in rec["paras"]],
            "source_sha": rec["source_hash"], "context_hash": rec.get("context_hash"), "template_version": rec.get("template_version"),
            "decode": decode.to_dict() if decode else None, "chosen_scope": scope, "status": status,
            "reasons": res["flags"], "hard": res["hard"], "soft": res["soft"], "details": res["details"],
            "output": (res["normalized"] or best["text"]) if best else "",
            "calls": run.calls, "split": any(a["scope"].startswith("half") for a in run.log),
            "fallback": any(a["scope"] == "fallback" for a in run.log), "attempts": run.log,
            "seconds": round(sum(a.get("seconds") or 0 for a in run.log), 2),
            "tokens_in": sum(a.get("tokens_in") or 0 for a in run.log),
            "tokens_out": sum(a.get("tokens_out") or 0 for a in run.log), **({"kind": rec["kind"]} if rec.get("kind") else {})}


# ------------------------------------------------------------------ dịch cả file, ghi từng chunk, chạy tiếp
def scan_resume(path, recs, redo=(STATUS_FAILED,), expected_fp=None, *, expected_run_id=None, check_cfg=None, expected_compat_mode=None):
    """Trả về (done, stale). Chọn dòng cuối của đúng run trước khi kiểm tra với pending."""
    done, stale = set(), {}
    if not os.path.exists(path):
        return done, stale
    records = R.read_rows([path])
    last = {row["chunk_id"]: row for _, row in records}
    if recs is None and expected_run_id is None and expected_fp is None:
        for cid, row in last.items():
            status = row.get("status")
            if status not in V.STATUSES:
                stale[cid] = "bad_status"
            elif status not in redo:
                done.add(cid)
        return done, stale

    key = R.run_key(dict(run_id=expected_run_id, run_fingerprint=expected_fp))
    selected = R.select_rows(records, key)
    for cid in last if recs is None else last.keys() & recs.keys():
        row = selected.rows.get(cid)
        if row is None:
            stale[cid] = selected.rejected.get(cid, "run_mismatch")
        elif expected_compat_mode is not None and row.get("compat_mode") != expected_compat_mode:
            stale[cid] = "compat_mode_mismatch"
        elif recs is None:
            status = row.get("status")
            if status not in V.STATUSES:
                stale[cid] = "bad_status"
            elif status not in redo:
                done.add(cid)
        else:
            reasons, effective = V.check_result(recs[cid], row, expected_fp, expected_run_id=expected_run_id, check_cfg=check_cfg)
            if reasons:
                stale[cid] = reasons[0]
            elif effective["status"] not in redo:
                done.add(cid)
    return done, stale


def load_done(path, redo=(STATUS_FAILED,), recs=None, expected_fp=None, *, expected_run_id=None):
    """Chỉ phần `done` của scan_resume (giữ cho tương thích)."""
    return scan_resume(path, recs, redo, expected_fp, expected_run_id=expected_run_id)[0]


def run_file(pending_path, out_path, generate, cfg=None, check_cfg=None, fallback=None, meta=None, redo=(STATUS_FAILED,),
             limit=None, progress=print, sync_fn=None, sync_every=10, expected_fp=None, *, expected_run_id=None, expected_compat_mode=None):
    """Dịch mọi chunk trong pending_path chưa có ở out_path. Ghi MỖI chunk ngay khi xong (nối tiếp, fsync).
    meta: dict gộp vào mọi dòng kết quả (model_version_id, adapter, family, hw...).
    sync_fn(out_path): gọi sau mỗi sync_every chunk mới và khi kết thúc (vd chép lên Drive); lỗi chỉ cảnh báo.
    expected_run_id và expected_fp định danh lần chạy. Kết quả legacy được dịch lại.
    stats['stale'] đếm các kết quả cũ không hợp lệ theo lý do."""
    recs = C.read_jsonl(pending_path)
    expected_run_id = expected_run_id or (meta or {}).get("run_id")
    done, stale = scan_resume(out_path, {r["chunk_id"]: r for r in recs}, redo, expected_fp,
                              expected_run_id=expected_run_id, check_cfg=check_cfg, expected_compat_mode=expected_compat_mode)
    todo = [r for r in recs if r["chunk_id"] not in done]
    if limit is not None:
        todo = todo[:limit]
    stats = {"total": len(recs), "skipped": sum(1 for r in recs if r["chunk_id"] in done), "translated": 0,
             "ok": 0, "needs_review": 0, "failed": 0, "calls": 0, "seconds": 0.0, "stale": dict(Counter(stale.values()))}
    if stale:
        progress(f"{len(stale)} chunk có kết quả CŨ không còn hợp lệ, sẽ dịch lại: " + ", ".join(f"{k}={v}" for k, v in Counter(stale.values()).items()))
    with C.JsonlWriter(out_path) as w:
        if w.repaired:
            progress("đã cắt dòng cuối bị dở của file kết quả (phiên trước bị ngắt)")
        for i, rec in enumerate(todo, start=1):
            out = translate_chunk(rec, generate, cfg, check_cfg, fallback)
            out.update(meta or {})
            out["written_at"] = datetime.now(timezone.utc).isoformat()
            if expected_run_id is not None:
                out["run_id"] = expected_run_id
            if expected_fp is not None:
                out["run_fingerprint"] = expected_fp                          # luôn khớp với điều kiện resume ở trên
            if expected_compat_mode is not None:
                out["compat_mode"] = expected_compat_mode
            w.write(out)
            stats["translated"] += 1
            stats[out["status"]] += 1
            stats["calls"] += out["calls"]
            stats["seconds"] += out["seconds"]
            where = "tiêu đề" if rec.get("kind") == "title" else f"chunk {rec.get('chunk_index')} đoạn {rec['para_start']}-{rec['para_end'] - 1}"
            progress(f"[{i}/{len(todo)}] {where}: "
                     f"{out['status']} ({out['calls']} lần, {out['seconds']}s)" + (f" cờ: {','.join(out['reasons'])}" if out["reasons"] else ""))
            if sync_fn and i % sync_every == 0:
                _safe_sync(sync_fn, out_path, progress)
    if sync_fn:
        _safe_sync(sync_fn, out_path, progress)
    stats["seconds"] = round(stats["seconds"], 1)
    return stats


def _safe_sync(sync_fn, path, progress):
    try:
        sync_fn(path)
        return True
    except Exception as e:                                                # noqa: BLE001 - mất kết nối Drive không được làm hỏng lượt dịch
        progress(f"CẢNH BÁO: đồng bộ thất bại ({type(e).__name__}: {e}); dữ liệu vẫn còn trên đĩa của phiên")
        return False
