"""s3_review_sync.py - đưa các lựa chọn bạn điền trong file Excel (s3_review_sheet.py) vào file review TXT của Stage 4 và sinh lệnh `stage4.py save`.

Quy ước: sửa trên Excel = sửa trên TXT. Với mỗi đoạn có điền cột 'Quyết định' / 'Bản final' / 'Loại lỗi':
  giữ bản người      -> TXT lấy 'Bản người' làm bản dịch của đoạn
  giữ bản máy        -> TXT giữ (hoặc trả về) bản máy
  sửa tay            -> TXT lấy nội dung cột 'Bản final'  (bỏ trống 'Quyết định' mà có 'Bản final' cũng tính là sửa tay)
  cần rule/glossary  -> không đổi chữ, gắn cờ (--flag) để Stage 4 không coi là đã chấp nhận
  bỏ qua / để trống  -> không làm gì
  'Loại lỗi' (pronoun, terminology, missing, style, meaning, other) -> --error ID=mã

Mặc định CHỈ IN những gì sẽ làm. Thêm --apply để ghi TXT (có bản sao .bak), --run để chạy luôn `stage4.py save` sau đó.
Lệnh luôn được in và ghi ra file chuong_N_save_command.txt cạnh file review.

  python s3_review_sync.py --xlsx doc_104_105.xlsx --chapter 104 --workspace output/review/blue-archive
  python s3_review_sync.py --xlsx doc_104_105.xlsx --chapter 104 --workspace output/review/blue-archive --upto 61 --apply --run
  python s3_review_sync.py --xlsx doc_104_105.xlsx --chapter 104 --workspace ... --upto 126 --done --apply --run     # chốt chương

Điều kiện: đã chạy `stage4.py open` cho chương đó (có chuong_N_review.txt và chuong_N_baseline.json trong workspace),
và file Excel tạo từ CHÍNH run đó (lệch bản máy sẽ bị chặn, trừ khi --ignore-run-mismatch).
"""
import argparse
from contextlib import closing
import re
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SRC / "REVIEW_TRANSLATION"), str(SRC / "STAGE3_TRANSLATE")]

import review_text as RT  # noqa: E402

ERROR_TYPES = ["pronoun", "terminology", "missing", "style", "meaning", "other"]
EXCEL_SHEET = "Đọc"


# ------------------------------------------------------------------ đọc Excel
def _norm(s):
    return " ".join((s or "").split())


def read_excel(path, chapter):
    """Trả về {đoạn: dict(decision, final, error, note, gold, machine)} của một chương. Chỉ các dòng có mã 'chương-đoạn'."""
    from openpyxl import load_workbook
    # Close the file even when header validation interrupts the row iterator.
    with open(path, "rb") as source, closing(load_workbook(source, read_only=True, data_only=True)) as wb:
        return _read_chapter_rows(wb, chapter)


def _read_chapter_rows(wb, chapter):
    if EXCEL_SHEET not in wb.sheetnames:
        raise ValueError(f"Excel không có sheet '{EXCEL_SHEET}' (file do s3_review_sheet.py tạo).")
    rows = wb[EXCEL_SHEET].iter_rows(values_only=True)
    header = [str(h or "").strip() for h in next(rows)]
    col = {h: i for i, h in enumerate(header)}
    for need in ("Mã", "Quyết định", "Bản final", "Loại lỗi"):
        if need not in col:
            raise ValueError(f"Excel thiếu cột '{need}'.")
    mcol = next((i for i, h in enumerate(header) if h.startswith("Bản máy [")), None)

    def cell(r, name):
        i = col.get(name)
        v = r[i] if i is not None and i < len(r) else None
        return "" if v is None else str(v).strip()

    out = {}
    for r in rows:
        m = re.fullmatch(r"(\d+)-(\d+)", cell(r, "Mã"))
        if not m or int(m[1]) != chapter:
            continue
        out[int(m[2])] = dict(decision=cell(r, "Quyết định"), final=cell(r, "Bản final"), error=cell(r, "Loại lỗi").lower(),
                              note=cell(r, "Ghi chú"), gold=cell(r, "Bản người"),
                              machine=(str(r[mcol] or "").strip() if mcol is not None and mcol < len(r) else ""))
    return out


def decision_kind(row):
    d = row["decision"].lower()
    if d.startswith("giữ bản người"):
        return "gold"
    if d.startswith("giữ bản máy"):
        return "machine"
    if d.startswith("sửa tay"):
        return "edit"
    if d.startswith("cần rule"):
        return "rule"
    if d.startswith("bỏ qua"):
        return "skip"
    if not d and row["final"]:
        return "edit"                                    # có Bản final mà chưa chọn: coi là sửa tay
    if not d:
        return ""
    return "?"


# ------------------------------------------------------------------ kế hoạch thay đổi
def plan_changes(excel, machine, current, revision, force_overwrite=False, ignore_run_mismatch=False):
    """excel: {đoạn: row}; machine: {đoạn: bản máy trong baseline}; current: {đoạn: chữ hiện có trong TXT}.
    Trả về dict(edits, flags, unflags, errors, conflicts, problems, warnings, decided)."""
    edits, flags, unflags, errors = {}, [], [], {}
    conflicts, problems, warnings, decided = [], [], [], []
    unknown = sorted(set(excel) - set(machine))
    if unknown:
        problems.append(f"Excel có đoạn không thuộc chương trong baseline: {unknown[:10]}")
    mism = [p for p, r in excel.items() if p in machine and r["machine"] and _norm(r["machine"]) != _norm(machine[p])]
    if mism and not ignore_run_mismatch:
        problems.append(f"Bản máy trong Excel khác baseline của Stage 4 ở {len(mism)} đoạn (vd {mism[:5]}): Excel có thể từ run khác. "
                        "Tạo lại Excel từ đúng run đã `stage4.py open`, hoặc dùng --ignore-run-mismatch.")
    for para in sorted(excel):
        if para not in machine:
            continue
        r = excel[para]
        kind = decision_kind(r)
        code = r["error"]
        if code and code not in ERROR_TYPES:
            problems.append(f"[{para}] Loại lỗi '{r['error']}' không hợp lệ (dùng: {', '.join(ERROR_TYPES)}).")
            code = ""
        if kind == "?":
            problems.append(f"[{para}] Quyết định '{r['decision']}' không nhận ra.")
            continue
        if kind:
            decided.append(para)
        if code:
            errors[para] = code
        if kind in ("gold", "machine", "edit"):
            if kind == "gold":
                new = r["gold"]
                if not new:
                    problems.append(f"[{para}] chọn 'giữ bản người' nhưng ô 'Bản người' trống.")
                    continue
            elif kind == "edit":
                new = r["final"]
                if not new:
                    problems.append(f"[{para}] chọn 'sửa tay' nhưng 'Bản final' trống.")
                    continue
            else:
                new = machine[para]
            if kind != "edit" and r["final"]:
                warnings.append(f"[{para}] có 'Bản final' nhưng quyết định là '{r['decision']}': Bản final bị bỏ qua.")
            new = RT._normalize_newlines(new).strip()
            cur = current[para]
            if _norm(cur) == _norm(new):
                pass
            elif _norm(cur) != _norm(machine[para]) and not force_overwrite:
                conflicts.append(para)                     # TXT đã được sửa bằng tay khác với cả bản máy lẫn lựa chọn trong Excel
            else:
                edits[para] = new
            if revision > 0:
                unflags.append(para)
        elif kind == "rule":
            flags.append(para)
        elif kind == "skip" and revision > 0:
            unflags.append(para)
    return dict(edits=edits, flags=flags, unflags=unflags, errors=errors, conflicts=conflicts, problems=problems,
                warnings=warnings, decided=decided)


def decided_prefix(excel, order):
    """Số đoạn cuối của đoạn liên tục đầu tiên đều đã có quyết định (gợi ý cho --upto)."""
    last = None
    for p in order:
        if p in excel and decision_kind(excel[p]) not in ("", "?"):
            last = p
        else:
            break
    return last


# ------------------------------------------------------------------ ghi TXT
def apply_to_lines(lines, edits):
    """lines: nội dung file review tách theo '\\n'. Thay chữ của từng đoạn trong `edits`, giữ nguyên hai dòng đầu, nhãn [ch-đoạn]⚠, dòng *** và dòng trống."""
    starts = [(i, RT.REFERENCE.fullmatch(l)) for i, l in enumerate(lines) if i >= 2 and RT.REFERENCE.fullmatch(l)]
    out = list(lines[:starts[0][0]]) if starts else list(lines)
    for k, (i, m) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        block = lines[i:end]
        para = int(m.group(2))
        if para not in edits:
            out += block
            continue
        j = len(block)
        while j > 1 and (not block[j - 1].strip() or block[j - 1].strip() == "***"):
            j -= 1
        trailer = block[j:]
        first, *rest = RT._escape_continuations(edits[para]).split("\n")
        out += [block[0][:m.start(3)] + first, *rest, *trailer]
    return out


def write_review(path, edits, baseline):
    """Ghi TXT mới sau khi kiểm tra bằng chính bộ đọc của Stage 4. Trả về file backup."""
    raw = path.read_text(encoding="utf-8-sig")
    new_lines = apply_to_lines(raw.split("\n"), edits)
    new_text = "\n".join(new_lines)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(new_text, encoding="utf-8", newline="\n")
    try:
        parsed = RT.read_review(tmp, baseline)
        wrong = [p for p, t in edits.items() if _norm(parsed[p]) != _norm(t)]
        if wrong:
            raise ValueError(f"Ghi TXT không đúng ở đoạn {wrong[:5]}; huỷ, TXT gốc không đổi.")
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    backup = path.with_name(path.name + ".bak")
    backup.write_text(raw, encoding="utf-8", newline="\n")
    tmp.replace(path)
    return backup


# ------------------------------------------------------------------ lệnh stage4
def build_command(chapter, workspace, plan, upto=None, done=False, force=False):
    stage4 = Path(__file__).with_name("stage4.py")
    argv = ["python", str(stage4), "save", "--chapter", str(chapter), "--workspace", str(workspace)]
    if upto is not None:
        argv += ["--upto", str(upto)]
    if done:
        argv.append("--done")
    if force:
        argv.append("--force")
    for p in sorted(set(plan["flags"])):
        argv += ["--flag", str(p)]
    for p in sorted(set(plan["unflags"]) - set(plan["flags"])):
        argv += ["--unflag", str(p)]
    for p, code in sorted(plan["errors"].items()):
        argv += ["--error", f"{p}={code}"]
    return argv


def quote(argv):
    return subprocess.list2cmdline(argv)


# ------------------------------------------------------------------ chạy một chương
def sync_chapter(chapter, args):
    ws = Path(args.workspace)
    baseline = RT.load_baseline(ws, chapter)
    path = RT.review_path(ws, chapter)
    if not path.exists():
        raise ValueError(f"Chưa có {path.name}: hãy chạy `stage4.py open --chapter {chapter} ...` trước.")
    machine = dict(baseline["paragraphs"])
    current = RT.read_review(path, baseline)
    revision = RT.read_review_revision(path)
    excel = read_excel(args.xlsx, chapter)
    if not excel:
        raise ValueError(f"Excel không có dòng nào của chương {chapter}.")
    plan = plan_changes(excel, machine, current, revision, args.force_overwrite, args.ignore_run_mismatch)
    kinds = {}
    for p in plan["decided"]:
        kinds[decision_kind(excel[p])] = kinds.get(decision_kind(excel[p]), 0) + 1
    print(f"\n=== Chương {chapter} (revision {revision}) ===")
    print(f"Đã quyết định {len(plan['decided'])}/{len(excel)} đoạn: {kinds}")
    print(f"Sẽ đổi chữ {len(plan['edits'])} đoạn | gắn cờ {len(set(plan['flags']))} | gỡ cờ {len(set(plan['unflags']) - set(plan['flags']))} "
          f"| mã lỗi {len(plan['errors'])}")
    for w in plan["warnings"]:
        print("  Lưu ý:", w)
    if plan["conflicts"]:
        print(f"  XUNG ĐỘT {len(plan['conflicts'])} đoạn: TXT đã được sửa tay khác với bản máy và với lựa chọn trong Excel -> bỏ qua: {plan['conflicts'][:15]}")
        print("   (dùng --force-overwrite nếu muốn Excel ghi đè)")
    if plan["problems"]:
        print("  LỖI, không ghi gì:")
        for p in plan["problems"]:
            print("   -", p)
        return False
    suggest = decided_prefix(excel, list(machine))
    if args.upto is None and suggest:
        print(f"  Gợi ý: các đoạn đã quyết định liên tục từ đầu đến {suggest}; có thể thêm --upto {suggest}")
    argv = build_command(chapter, ws, plan, args.upto, args.done, args.force)
    cmd = quote(argv)
    cmd_path = ws / f"chuong_{chapter}_save_command.txt"
    if args.apply:
        if plan["edits"]:
            backup = write_review(path, plan["edits"], baseline)
            print(f"  Đã ghi {path.name} (bản sao {backup.name}).")
        cmd_path.write_text(cmd + "\n", encoding="utf-8")
        print(f"  Lệnh lưu ({cmd_path.name}):\n{cmd}")
        if args.run:
            print("  Đang chạy stage4 save ...")
            return subprocess.run(argv).returncode == 0
    else:
        print(f"[CHỈ XEM] chưa ghi gì. Lệnh sẽ là:\n{cmd}\nThêm --apply để ghi TXT (và --run để chạy lệnh).")
    return True


def parse_chapters(spec):
    out = []
    for part in spec.split(","):
        a, _, b = part.strip().partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xlsx", required=True)
    ap.add_argument("--chapter", required=True, help="ví dụ 104 hoặc 104-105")
    ap.add_argument("--workspace", required=True, help="cùng thư mục với stage4.py open/save, ví dụ output/review/blue-archive")
    ap.add_argument("--upto", type=int, help="mốc đã đọc (chỉ khi một chương)")
    ap.add_argument("--done", action="store_true", help="chốt chương (chỉ khi một chương)")
    ap.add_argument("--force", action="store_true", help="chuyển --force cho stage4 (chốt sớm)")
    ap.add_argument("--apply", action="store_true", help="ghi TXT; mặc định chỉ in")
    ap.add_argument("--run", action="store_true", help="sau --apply, chạy luôn stage4.py save")
    ap.add_argument("--force-overwrite", action="store_true", help="cho Excel ghi đè cả các đoạn TXT đã sửa tay khác")
    ap.add_argument("--ignore-run-mismatch", action="store_true")
    args = ap.parse_args(argv)
    try:
        chapters = parse_chapters(args.chapter)
        if len(chapters) > 1 and (args.upto is not None or args.done or args.force):
            ap.error("--upto/--done/--force chỉ dùng khi chọn một chương")
        if args.run and not args.apply:
            ap.error("--run cần --apply")
        ok = True
        for ch in chapters:
            ok = sync_chapter(ch, args) and ok
    except (ValueError, OSError) as exc:
        print(f"DỪNG: {exc}", file=sys.stderr)
        return 2
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
