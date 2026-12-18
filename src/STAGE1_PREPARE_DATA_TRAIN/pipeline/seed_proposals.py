"""Optional suggestions live only in a run. Never merge into the user's seed."""
from contextlib import redirect_stdout
from io import StringIO
import json

from . import run_history as history


def collect(cfg, cache):
    from extract_seed import main as extract
    if cfg["suggestions"] == "names":
        argv = ["--en", cfg["en"], "--vi", cfg["vi"], "--seed-dir", cfg["seed_dir"],
                "--chapters", cfg["chapters"], "--with-glossary"]
        if not cfg["gemini"]:
            argv.append("--offline")
        with redirect_stdout(StringIO()):
            return extract(argv, proposal_cache=cache)
    import suggest_pronoun_rules as rules
    chars, existing, _, _, groups = rules.collect_rule_gaps(
        cfg["xlsx"], cfg["seed_dir"], chapters=cfg["chapters"])
    if cfg["gemini"]:
        proposals, _, _ = rules.suggest_with_gemini(groups, chars, existing, "gemini-3.1-flash-lite", str(cache))
    else:
        proposals, _ = rules.suggest_offline(groups)
    return [("pronoun", r) for r in proposals]


def show(cfg, folder, result, previous):
    if previous:
        items = previous["proposals"]
    else:
        items = collect(cfg, folder / "details" / "llm_cache")
    result["proposals"] = items
    result["metrics"]["Đề xuất"] = len(items)
    for n, (kind, row) in enumerate(items, 1):
        key = f"{kind}-{n}"
        answer = result["answers"].get(key, {})
        pending = answer.get("decision", "pending") == "pending"
        history.issue(result, "Đề xuất xưng hô" if kind == "pronoun" else "Ứng viên từ văn bản",
                      "REVIEW" if pending else "INFO",
                      "Duyệt để tham khảo. Tự cập nhật seed nếu phù hợp.", kind=kind, id=key,
                      chapter=int(row.get("_ch") or row.get("start_chapter") or 0),
                      para=int(row.get("_para") or row.get("start_para") or 0),
                      source=row.get("name") or row.get("source") or row.get("speaker", ""),
                      target=json.dumps(row, ensure_ascii=False),
                      status="PENDING" if pending else "RESOLVED")
    pending = any(i["level"] == "REVIEW" for i in result["issues"])
    result["status"] = "REVIEW" if pending else "PASS"
    history.step(result, "suggest", f"{len(items)} đề xuất. Seed gốc được giữ nguyên.", result["status"])
    result["next_action"] = ("Lưu và đóng Excel rồi dùng resume với --review." if pending else
                             "Xem quyết định trong result.json. Chỉ bạn thay đổi seed gốc.")
