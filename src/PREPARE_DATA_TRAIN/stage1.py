"""stage1.py - chạy cả Stage 1 chỉ với 1-2 lệnh. Gọi lại các file step1..step12 (giữ nguyên, dùng như thư viện).

  python stage1.py prepare            # bước 1-6 + cảnh: kiểm tra Excel -> nạp DB -> seed -> rule xưng hô -> cảnh -> báo cáo rule thiếu
  python stage1.py export             # bước 7, 9-12: kiểm tra chunk/rò nhãn -> xuất train/val.jsonl + drive_bundle
  python stage1.py all                # prepare rồi export
  thêm --dry-run : chạy thử, không lưu DB / không ghi file
  --chapters 3-4,7 : (prepare/all) chỉ nạp các chương này từ Excel (để làm từng đợt, chương chưa gán nhãn xong không chặn)
  nhiều file Excel: "xlsx" trong cấu hình là danh sách; hoặc lặp --xlsx file1 --xlsx file2

Đường dẫn và tuỳ chọn đọc từ stage1_config.json (cùng thư mục); tham số dòng lệnh (--xlsx, --seed, --out, --val...) ghi đè.
prepare chạy trong MỘT giao dịch: lỗi ở bất kỳ bước nào thì hủy toàn bộ, DB không bị đổi dở dang."""
import argparse
import contextlib
import io
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
STEPS_DIR = os.path.join(HERE, "steps")
if STEPS_DIR not in sys.path:
    sys.path.insert(0, STEPS_DIR)
CONFIG_PATH = os.path.join(HERE, "stage1_config.json")
DEFAULTS = dict(xlsx=None, seed_dir=None, out_dir=None, val="2:78-", scope="chapter", styles="both", tokenizer=None,
                chapters=None, max_pron_lines=None, allow_unlabeled_val=False)


# ---------------------------------------------------------------- cấu hình + kết nối
def load_config(args):
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8-sig") as f:
            cfg.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    for key, arg in (("xlsx", "xlsx"), ("seed_dir", "seed"), ("out_dir", "out"), ("val", "val"),
                     ("scope", "scope"), ("styles", "styles"), ("tokenizer", "tokenizer"), ("chapters", "chapters")):
        v = getattr(args, arg, None)
        if v is not None:
            cfg[key] = v
    if getattr(args, "allow_unlabeled_val", False):
        cfg["allow_unlabeled_val"] = True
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


def check_schema(conn):
    from step2_check_db import REQUIRED
    cur = conn.cursor()
    problems = []
    for table, cols in REQUIRED.items():
        cur.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA='dbo' AND TABLE_NAME=?", (table,))
        have = {r[0] for r in cur.fetchall()}
        if not have:
            problems.append(f"thiếu bảng {table}")
        elif [c for c in cols if c not in have]:
            problems.append(f"bảng {table} thiếu cột {[c for c in cols if c not in have]}")
    return problems


# ---------------------------------------------------------------- PREPARE (bước 1-6 + cảnh)
def cmd_prepare(cfg, dry_run=False):
    import step1_read_excel as S1
    import step3_import_db as S3
    import step4_seed_lookup as S4
    import step5_pronoun_rules as S5
    import step6_resolve_rules as S6
    import step8_scenes as S8

    paths, seed = as_list(need(cfg, "xlsx")), need(cfg, "seed_dir")
    wanted = parse_chapters(cfg["chapters"]) if cfg.get("chapters") else None
    n = 7
    rows, errs, seen = [], [], {}
    for path in paths:
        part = S1.read_rows(path)
        if wanted is not None:
            part = [r for r in part if str(r.get("chapter", "")).strip().isdigit() and int(r["chapter"]) in wanted]
        name = os.path.basename(path)
        errs += [f"{name}: {e}" for e in S1.validate(part)]
        for r in part:
            try:
                key = (int(r["chapter"]), int(r["para"]))
            except (TypeError, ValueError):
                continue
            if key in seen and seen[key] != path:
                errs.append(f"{name}: dòng {r['_row']}: chương {key[0]} đoạn {key[1]} cũng có trong {os.path.basename(seen[key])}")
            seen.setdefault(key, path)
        rows += part
    if not rows:
        print(f"[1/{n}] Không có dòng nào để nạp" + (f" (đã lọc --chapters {cfg['chapters']})" if wanted else ""))
        return 1
    if errs:
        print(f"[1/{n}] Excel còn {len(errs)} lỗi, chưa ghi gì:")
        for e in errs[:30]:
            print("   -", e)
        return 1
    print(f"[1/{n}] Excel: {len(rows)} đoạn, {len({int(r['chapter']) for r in rows})} chương từ {len(paths)} file"
          + (f" (lọc --chapters {cfg['chapters']})" if wanted else "") + ", 0 lỗi nhãn")

    conn = connect()
    try:
        problems = check_schema(conn)
        if problems:
            print(f"[2/{n}] DB chưa đủ: " + "; ".join(problems))
            return 1
        print(f"[2/{n}] DB: các bảng cần thiết đều có")

        stat, n_chars = S3.import_rows(conn, rows)
        print(f"[3/{n}] Đoạn/chương/nhân vật: {dict(stat)} | {n_chars} nhân vật trong Excel")

        out, missing = S4.run(conn, seed)
        print(f"[4/{n}] Seed: nhân vật {dict(out['characters'])} | thuật ngữ {dict(out['glossary'])} | "
              f"style guide {out['style_guide'][0]} ({out['style_guide'][1]} ký tự)")
        if missing:
            print(f"      ! Có trong DB nhưng thiếu trong characters.csv: {missing}")

        rstat, cur, book_id = S5.run(conn, seed)
        print(f"[5/{n}] Rule xưng hô: {dict(rstat)}")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            S8.scaffold(cur, book_id, os.devnull)          # khung cảnh từ scene_break; thông tin cảnh để trống
        text = buf.getvalue()
        m = re.search(r"tạo mới (\d+), sửa biên (\d+)", text)
        print(f"[6/{n}] Cảnh: tạo mới {m.group(1) if m else '?'}, sửa biên {m.group(2) if m else '?'}")
        for line in text.splitlines():
            if line.lstrip().startswith("!"):
                print("     ", line.strip())

        idx, paras = S6.load_rules(cur, book_id), S6.load_paragraphs(cur, book_id)
        total, used, miss, ex = S6.analyze(paras, idx)
        n_miss = sum(miss.values())
        print(f"[7/{n}] Rule bao phủ: {total} đoạn thoại/suy nghĩ cần rule, {total - n_miss} có, {n_miss} chưa có "
              f"({len(miss)} tổ hợp; chỉ cảnh báo, đoạn không có đại từ thì không cần rule)")
        for (spk, lst, mode, state), k in miss.most_common(10):
            print(f"      - {spk} -> {lst or '(trống)'} | {mode} | {state}: {k} đoạn (vd {', '.join(ex[(spk, lst, mode, state)][:3])})")

        if dry_run:
            conn.rollback()
            print("=> [DRY-RUN] đã HỦY, DB không đổi.")
        else:
            conn.commit()
            print("=> Đã lưu vào DB.")
        return 0
    except SystemExit as e:
        conn.rollback()
        print("LỖI (đã hủy toàn bộ, DB không đổi):", e)
        return 1
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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


# ---------------------------------------------------------------- EXPORT (bước 7, 9-12)
def cmd_export(cfg, dry_run=False, skip_check=False):
    import step10_unlabeled as S10
    import step12_export as E
    from step3_import_db import BOOK_KEY, get_book_id
    from step9_context import load_world

    if cfg.get("max_pron_lines"):                       # stage1_config.json: "max_pron_lines": 32
        S10.set_default(max_lines=int(cfg["max_pron_lines"]))

    out_dir = need(cfg, "out_dir")
    for msg in check_versions():
        print("! PHIÊN BẢN:", msg)
    styles = ("labeled", "unlabeled") if cfg["styles"] == "both" else (cfg["styles"],)
    tok = None
    if cfg.get("tokenizer"):
        try:
            from transformers import AutoTokenizer
        except ImportError:
            print("Cần cài: pip install transformers")
            return 1
        tok = AutoTokenizer.from_pretrained(cfg["tokenizer"])

    conn = connect()
    try:
        cur = conn.cursor()
        w = load_world(cur, get_book_id(cur, BOOK_KEY))
    finally:
        conn.close()

    if not skip_check:
        n, errs, hidden, trunc = preflight(w, cfg["scope"])
        print(f"[Kiểm tra] {n} chunk | lỗi chunk/rò nhãn: {len(errs)} | prompt bị cắt dòng xưng hô: {trunc}"
              + (f" | nhân vật không nhận ra từ văn bản: {dict(hidden)}" if hidden else ""))
        if errs:
            for e in errs[:20]:
                print("   -", e)
            print("Dừng: sửa lỗi trên rồi chạy lại (hoặc dùng --skip-check nếu bạn chắc chắn).")
            return 1

    out, stats = E.build_all(w, E.parse_val(cfg["val"]), styles, cfg["scope"],
                             allow_unlabeled_val=bool(cfg.get("allow_unlabeled_val")))
    report = E.summarize(out, stats, tok, cfg["val"])
    print("\n" + report)
    if stats["overlap"] or stats["example_leak"]:
        print("\nDừng: phát hiện rò rỉ train/val, không ghi file.")
        return 1
    if dry_run:
        print("\n[DRY-RUN] chưa ghi file.")
        return 0
    E.write_files(out_dir, out, report, cfg["val"], styles, cfg["scope"])
    print(f"\nĐã ghi vào: {out_dir} (thư mục drive_bundle là gói upload lên Drive)")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("prepare", "export", "all"):
        p = sub.add_parser(name)
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--xlsx", action="append", help="file Excel gán nhãn (có thể lặp nhiều lần)")
        p.add_argument("--seed")
        if name != "export":
            p.add_argument("--chapters", help="chỉ nạp các chương này, vd 3-4,7")
        if name != "prepare":
            p.add_argument("--out")
            p.add_argument("--val")
            p.add_argument("--scope", choices=("chunk", "chapter"))
            p.add_argument("--styles", choices=("both", "labeled", "unlabeled"))
            p.add_argument("--tokenizer")
            p.add_argument("--allow-unlabeled-val", action="store_true",
                           help="cho phép chương chưa gán nhãn (step13) vào val.jsonl (không vào val_labeled.jsonl)")
            p.add_argument("--skip-check", action="store_true")
    args = ap.parse_args()
    cfg = load_config(args)
    if args.cmd == "prepare":
        code = cmd_prepare(cfg, args.dry_run)
    elif args.cmd == "export":
        code = cmd_export(cfg, args.dry_run, args.skip_check)
    else:
        code = cmd_prepare(cfg, args.dry_run)
        if code == 0 and not args.dry_run:
            print("\n" + "=" * 70 + "\n")
            code = cmd_export(cfg, False, args.skip_check)
        elif code == 0:
            print("\n(--dry-run: bỏ qua export vì DB chưa được lưu)")
    sys.exit(code)


if __name__ == "__main__":
    main()
