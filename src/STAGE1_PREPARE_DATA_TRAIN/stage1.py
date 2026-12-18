"""Stage 1 · Mặc định xem trước và lưu báo cáo local. Chỉ ghi SQL hoặc bundle khi có --apply."""
import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
STEPS_DIR = os.path.join(HERE, "steps")
if STEPS_DIR not in sys.path:
    sys.path.insert(0, STEPS_DIR)
CONFIG_PATH = os.path.join(HERE, "stage1_config.json")
ROOT = Path(HERE).parents[1]
DEFAULTS = dict(model="gemma-4-e4b", max_seq=3072, en=None, vi=None, reports="output/stage1",
                xlsx=None, seed_dir=None, seed_sha256=None, out_dir=None, val="2:78-", scope="chapter", styles="both", tokenizer=None,
                chapters=None, replay_db=None, max_pron_lines=None, recent_paragraphs=0,
                confirmed_aliases=False, reorder_only_when_truncated=False, allow_unlabeled_val=False,
                example_selection="recent")


# ---------------------------------------------------------------- cấu hình + kết nối
def load_config(args):
    """Paths from JSON resolve at repo root. Explicit flags resolve at caller cwd."""
    cfg = dict(DEFAULTS)
    def resolve(key, value, base):
        if key == "xlsx":
            return [str((base / x).resolve()) for x in as_list(value)]
        if value and key in ("seed_dir", "out_dir", "en", "vi", "reports"):
            return str((base / value).resolve())
        return value

    files = [CONFIG_PATH]
    if getattr(args, "config", None):
        files.append(args.config)
    for path in files:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        unknown = data.keys() - DEFAULTS.keys()
        if unknown:
            raise ValueError(f"Cấu hình không hỗ trợ: {sorted(unknown)}")
        cfg.update({k: resolve(k, v, ROOT) for k, v in data.items()})
    for key in cfg:
        value = getattr(args, {"seed_dir": "seed", "out_dir": "out"}.get(key, key), None)
        if value is not None:
            cfg[key] = resolve(key, value, Path.cwd())
    if args.cmd in ("check", "align", "qa", "ingest", "run") and getattr(args, "styles", None) is None:
        if not getattr(args, "config", None) or "styles" not in data:
            cfg["styles"] = "unlabeled"
    return cfg


def need(cfg, key):
    if not cfg.get(key):
        raise SystemExit(f"Thiếu '{key}'. Điền vào {CONFIG_PATH} hoặc truyền bằng tham số dòng lệnh.")
    return cfg[key]


def as_list(v):
    return [v] if isinstance(v, str) else list(v or [])


def parse_chapters(spec):
    """'3-4,7' -> {3, 4, 7}"""
    out = set()
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(part))
    return out


def connect():
    import step2_check_db
    return step2_check_db.get_conn()


def check_schema(conn, *, replay=True):
    from step2_check_db import REQUIRED
    cur = conn.cursor()
    problems = []
    for table, cols in REQUIRED.items():
        if not replay and table not in ("Books", "Chapters", "ChapterParagraphs"):
            continue
        cur.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA='dbo' AND TABLE_NAME=?", (table,))
        have = {r[0] for r in cur.fetchall()}
        if not have:
            problems.append(f"thiếu bảng {table}")
        elif [c for c in cols if c not in have]:
            problems.append(f"bảng {table} thiếu cột {[c for c in cols if c not in have]}")
    return problems


# ---------------------------------------------------------------- kiểm tra file step đã vá đủ chưa
def check_versions():
    """Cảnh báo nếu các file step9/10/11 trên máy bạn còn thiếu bản vá (tránh lệch phiên bản)."""
    import inspect
    warns = []
    try:
        import step9_context as S9
        import step10_unlabeled as S10
        import step11_prev_examples as S11
    except ImportError as e:
        return [f"không nạp được module: {e}"]
    if not hasattr(S9, "NO_LISTENER"):
        warns.append("step9_context.py chưa có bản vá NO_LISTENER (dấu * mơ hồ trong dòng xưng hô)")
    if 'or "-"' not in inspect.getsource(S9.para_records):
        warns.append('step9_context.py: para_records chưa có `or "-"` (chữ None lọt vào prompt)')
    if "local = set(present_characters" not in inspect.getsource(S10.build_context_unlabeled):
        warns.append("step10_unlabeled.py chưa có bản vá sắp xếp dòng xưng hô theo mức liên quan")
    if not hasattr(S11, "MIN_EXAMPLE_CHARS"):
        warns.append("step11_prev_examples.py chưa có MIN_EXAMPLE_CHARS (ví dụ quá ngắn như 'Ehehe.')")
    return warns


# ---------------------------------------------------------------- kiểm tra trước khi xuất
def preflight(w, scope):
    from step7_chunking import MAX_CHARS, MAX_PARAS, check_chunks, chunk_paras
    from step10_unlabeled import invisible_labeled_people, render_unlabeled
    from step11_prev_examples import leaks_full
    import step12_export as E

    errs, hidden, n, trunc = [], Counter(), 0, 0
    for ch in sorted(w["paras"]):
        paras = w["paras"][ch]
        chunks = chunk_paras(paras)
        errs += [f"chương {ch}: {e}" for e in check_chunks(paras, chunks, MAX_PARAS, MAX_CHARS)]
        for c in chunks:
            n += 1
            st = E.chapter_scope_text(w, c, scope)
            if leaks_full(w, c, st):
                errs.append(f"chương {ch} chunk đoạn {c[0]['para']}: kiểu không nhãn bị rò nhãn")
            hidden.update(invisible_labeled_people(w, c, st))
            trunc += 1 if render_unlabeled(w, c, scope_text=st)[2] else 0
    return n, errs, hidden, trunc


def main():
    from pipeline import workflow

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    for cmd in ("check", "align", "qa", "ingest", "run", "replay", "export", "resume", "prepare", "all", "suggest", "audit-seed"):
        p = commands.add_parser(cmd)
        p.add_argument("--config", help="JSON bổ sung, đường dẫn bên trong tính từ gốc dự án")
        p.add_argument("--reports")
        p.add_argument("--no-db", action="store_true", help="Xem trước ngoại tuyến")
        mode = p.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true", help="Xem trước (mặc định)")
        mode.add_argument("--apply", action="store_true", help="Cho phép ghi sau khi kiểm tra")
        if cmd == "resume":
            p.add_argument("--run", required=True)
            p.add_argument("--review")
            continue
        p.add_argument("--seed")
        if cmd in ("audit-seed", "replay", "prepare", "all"):
            p.add_argument("--seed-sha256")
        if cmd == "audit-seed":
            p.add_argument("--xlsx", action="append")
            continue
        if cmd == "suggest":
            p.add_argument("--kind", choices=("names", "rules"), default="names")
            p.add_argument("--gemini", action="store_true", help="Gửi trích đoạn cho Gemini để gợi ý")
            p.add_argument("--xlsx", action="append")
        if cmd != "export":
            p.add_argument("--chapters", help="Ví dụ 3-4,7")
            if cmd != "prepare":
                p.add_argument("--en")
                p.add_argument("--vi")
        if cmd in ("prepare", "replay", "all"):
            p.add_argument("--xlsx", action="append")
            p.add_argument("--replay-db")
        if cmd in ("export", "run", "replay", "all"):
            p.add_argument("--out")
            p.add_argument("--val")
            p.add_argument("--scope", choices=("chunk", "chapter"))
            p.add_argument("--styles", choices=("both", "labeled", "unlabeled"))
            p.add_argument("--model")
            p.add_argument("--tokenizer")
            p.add_argument("--max-seq", type=int)
            p.add_argument("--example-selection", choices=("recent", "diverse"))
            p.add_argument("--max-pron-lines", type=int)
            p.add_argument("--recent-paragraphs", type=int)
            p.add_argument("--reorder-only-when-truncated", action=argparse.BooleanOptionalAction, default=None)
            p.add_argument("--confirmed-aliases", action=argparse.BooleanOptionalAction, default=None)
            p.add_argument("--include-reviewed", action="store_true")
            p.add_argument("--review-limit", type=int)
            p.add_argument("--allow-unlabeled-val", action="store_true", default=None)
            p.add_argument("--skip-check", action="store_true")
    try:
        return workflow.run(parser.parse_args())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(workflow.message(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.modules["stage1"] = sys.modules[__name__]
    sys.exit(main())
