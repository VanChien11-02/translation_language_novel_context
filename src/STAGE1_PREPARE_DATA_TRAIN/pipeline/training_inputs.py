"""Read-only Stage 1 inputs and deterministic alignment, shared by preview and apply."""
import csv
from collections import Counter
from pathlib import Path

import step1_read_excel as excel
import step4_seed_lookup as lookup
import step5_pronoun_rules as rules
import step13_ingest as ingest
from .run_history import issue, step


def labels(cfg, result):
    rows = []
    selected = set(ingest.parse_chapters(cfg["chapters"])) if result["command"] == "prepare" and cfg["chapters"] else None
    for path in cfg["xlsx"]:
        part = excel.read_rows(path)
        if selected:
            part = [r for r in part if str(r["chapter"]).isdigit() and int(r["chapter"]) in selected]
        errors = excel.validate(part)
        if errors:
            raise ValueError(f"{Path(path).name} có {len(errors)} lỗi. {errors[0]}")
        rows.extend(part)
    if not rows:
        raise ValueError("Không tìm thấy nhãn trong workbook.")
    keys = Counter((int(r["chapter"]), int(r["para"])) for r in rows)
    for key, n in keys.items():
        if n > 1:
            raise ValueError(f"Trùng khóa nhãn chương {key[0]}, đoạn {key[1]}.")
    chapters = {k[0] for k in keys}
    if selected and chapters != selected:
        raise ValueError("Thiếu chương đã chọn trong workbook.")
    result["metrics"].update({"Workbook": len(cfg["xlsx"]), "Đoạn có nhãn": len(keys),
                              "Chương có nhãn": len(chapters)})
    step(result, "replay", f"{len(keys)} khóa duy nhất từ {len(chapters)} chương.")
    return rows


def seed_checks(folder, rows, result):
    data = {}
    problems = []
    for name, columns in (("characters", {"name"}), ("glossary", {"source", "target"}),
                          ("pronoun_rules", {"speaker", "listener", "confirmed"})):
        path = folder / f"{name}.csv"
        with path.open(encoding="utf-8-sig", newline="") as f:
            header = next(csv.reader(f), [])
        if columns.difference(header) or len(set(header)) != len(header):
            raise ValueError(f"Thiếu hoặc trùng tên cột trong {path.name}.")
        data[name] = lookup.read_csv(path)
        if any("" in row for row in data[name]):
            raise ValueError(f"Thừa cột trong {path.name}.")
    if not (folder / "style_guide.txt").read_text(encoding="utf-8-sig").strip():
        problems.append("style_guide.txt rỗng.")
    for name, key in (("characters", "name"), ("glossary", "source")):
        counts = Counter(r[key].casefold() for r in data[name])
        duplicates = sum(n > 1 for n in counts.values())
        if duplicates or "" in counts:
            problems.append(f"{name}.csv có {duplicates} khóa trùng và {counts['']} khóa trống.")
    names = {r["name"] for r in data["characters"]}
    missing = sorted({r[k] for r in rows for k in ("speaker", "listener") if r[k]} - names)
    if missing:
        problems.append(f"{len(missing)} tên từ nhãn chưa có trong seed. " + " · ".join(missing[:12]))
    try:
        problems.extend(rules.check_overlap(data["pronoun_rules"]))
    except (TypeError, ValueError):
        problems.append("Khoảng hiệu lực xưng hô không hợp lệ hoặc trùng điểm đầu.")
    problems.extend(rules.check_names(data["pronoun_rules"], names))
    for msg in problems:
        issue(result, msg.replace("bảng Characters", "characters.csv"),
              action="Đối chiếu seed thủ công trước khi nạp lại nhãn.")
    step(result, "check", f"4 file seed, {len(problems)} cảnh báo.", "WARNING" if problems else "PASS")
    return not problems


def review_row(row, result):
    if ingest.is_merged_follower(row):
        return
    reasons = []
    if not row["target_vi"].strip():
        reasons.append("Thiếu bản dịch VI")
    if row["conf"] == "low":
        reasons.append("Độ tin cậy thấp")
    if "unbalanced_quotes" in row["flags"]:
        reasons.append("Dấu ngoặc kép chưa cân bằng")
    if not reasons:
        return
    key = f"align-{row['chapter']}-{row['para']}"
    answer = result["answers"].get(key, {})
    decision = answer.get("decision", "pending")
    old = row["target_vi"]
    if decision == "edit":
        text = answer["value"].strip()
        if not text or text.startswith("(gộp") or "\x00" in text:
            raise ValueError(f"Bản sửa {key} không hợp lệ.")
        if text.count("“") != text.count("”") or text.count('"') % 2:
            raise ValueError(f"Bản sửa {key} chưa cân bằng dấu ngoặc kép.")
        row["target_vi"] = text
        row["flags"] = [x for x in row["flags"] if x not in ("target_missing", "unbalanced_quotes")]
    pending = decision == "pending"
    if not pending:
        if not row["target_vi"].strip():
            raise ValueError(f"{key} thiếu VI.")
        row["conf"] = "high"
        row["flags"].append("review_" + decision)
    issue(result, ". ".join(reasons), "REVIEW" if pending else "INFO",
          action="Kiểm tra bản VI trong Excel." if pending else (
              "Đã sửa thành " + row["target_vi"] if decision == "edit" else "Đã chấp nhận."),
          status="PENDING" if pending else "RESOLVED", step="align", id=key, kind="alignment",
          chapter=row["chapter"], para=row["para"], source=row["source_en"], target=old)


def review_dialogue(folder, rows, result, *, labeled=False):
    from steps import step6c_qa_pronouns as qa

    chars, rules, _ = qa.load_seed(folder)
    totals, findings = qa.dialogue_report(rows, chars, rules, labeled=labeled)
    result["metrics"].update({"Gợi ý EN · người nói": totals["speaker"],
                              "Gợi ý EN · người nghe": totals["listener"],
                              "Gợi ý EN · đủ hai vai": totals["pair"],
                              "Gợi ý EN · mơ hồ": totals["ambiguous"],
                              "Hội thoại cần xem": len(findings)})
    # Only the read-only audit workbook lists dialogue suggestions for review.
    # A soft alert must never block a normal alignment or authorize a label edit.
    for item in findings:
        issue(result, level="REVIEW" if labeled else "WARNING", kind="pronoun",
              action="Đọc lượt thoại lân cận. Giữ nguyên nhãn và bản dịch khi chưa xác nhận.", **item)


def daily(cfg, result, protected):
    wanted = ingest.parse_chapters(cfg["chapters"])
    if min(wanted) < 1:
        raise ValueError("Số chương phải dương.")
    chapters = sorted(set(wanted) - protected)
    skipped = sorted(set(wanted) & protected)
    if skipped:
        issue(result, f"Ưu tiên nhãn cũ cho chương {skipped}.", "INFO", action="Giữ nguyên nhãn.")
    if not chapters:
        return {}
    en, vi = ingest.load_chapters(cfg["en"], cfg["vi"])
    for lang, source in (("EN", en), ("VI", vi)):
        missing = [ch for ch in chapters if ch not in source or not source[ch]["paras"]]
        if missing:
            raise ValueError(f"Thiếu nội dung {lang} chương {missing}.")
    result["metrics"]["Chương EN–VI"] = len(chapters)
    step(result, "check", f"Đủ nguồn và bản dịch cho {len(chapters)} chương.")
    if result["command"] == "check":
        return {}
    ingest.AC._load_known_chars(Path(cfg["seed_dir"]) / "characters.csv", True)
    aligned, notes = ingest.align_chapters(en, vi, chapters)
    if notes:
        raise ValueError(" ".join(notes))
    plan = {}
    for ch, data in aligned.items():
        if data["unmatched_vi"]:
            issue(result, f"{data['unmatched_vi']} đoạn VI không có nguồn.", "ERROR",
                  "Kiểm tra lại cặp file, chạy lại từ đầu.", chapter=ch, step="align",
                  target="\n".join(data["report"][:5]))
        for row in data["rows"]:
            review_row(row, result)
        plan[ch] = ingest.to_db_rows(data["rows"], list(ingest.AC.KNOWN_CHARS))
    if result["command"] != "align":
        review_dialogue(Path(cfg["seed_dir"]), [r for data in aligned.values() for r in data["rows"]], result)
    pending = sum(i["level"] == "REVIEW" for i in result["issues"])
    blocked = any(i["level"] == "ERROR" for i in result["issues"])
    result["metrics"].update({"Đoạn EN": sum(map(len, plan.values())),
                              "Vượt ngưỡng ban đầu": sum(not r["accepted"] for r in aligned.values()),
                              "Cần duyệt": pending, "Đã duyệt": len(result["answers"]) - sum(
                                  v["decision"] == "pending" for v in result["answers"].values())})
    status = "ERROR" if blocked else "REVIEW" if pending else "PASS"
    step(result, "align", f"{pending} đoạn cần quyết định. Ngưỡng gốc {ingest.DEFAULT_MAX_RISK:.0%}.", status)
    if result["command"] != "align":
        step(result, "qa", "Đã đối chiếu nguồn, bản dịch, dấu ngoặc và quyết định trong Excel.", status)
    if blocked:
        raise ValueError("Còn bản dịch không có đoạn EN tương ứng.")
    return plan
