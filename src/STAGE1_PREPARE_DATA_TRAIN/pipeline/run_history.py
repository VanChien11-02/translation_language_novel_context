"""Local reports. Each attempt gets a fresh directory, even after an interrupted retry."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4

from . import dashboard
from . import review_excel


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def serialize(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def atomic(path, text):
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def fingerprint(cfg, cmd):
    paths = {}
    if cmd != "export":
        for name in ("characters.csv", "glossary.csv", "pronoun_rules.csv", "style_guide.txt"):
            paths[f"seed/{name}"] = Path(cfg["seed_dir"]) / name
        rules = cmd == "suggest" and cfg.get("suggestions") == "rules"
        if cmd in ("replay", "prepare", "audit-seed") or rules:
            paths.update({f"workbook/{i}": Path(p) for i, p in enumerate(cfg["xlsx"], 1)})
        if cmd != "audit-seed" and not rules and (cmd not in ("replay", "prepare") or (cmd == "replay" and cfg["chapters"])):
            from step13_ingest import REVIEWED_PARAGRAPHS

            paths.update(en=Path(cfg["en"]), vi=Path(cfg["vi"]))
            if REVIEWED_PARAGRAPHS.is_file():
                paths["reviewed_paragraphs"] = REVIEWED_PARAGRAPHS
    hashes = {}
    for name, path in paths.items():
        if not path.is_file():
            raise ValueError(f"Thiếu đầu vào {name} tại {path}")
        hashes[name] = sha256(path.read_bytes()).hexdigest()
    return hashes, sha256(serialize([cmd, cfg, hashes]).encode()).hexdigest()


def seed_digest(hashes):
    return sha256(serialize({k: v for k, v in hashes.items() if k.startswith("seed/")}).encode()).hexdigest()


def guard_paths(cfg, default_seed):
    for key in ("reports", "out_dir"):
        path = Path(cfg[key]).resolve()
        for seed in (default_seed, Path(cfg["seed_dir"]).resolve()):
            if path.is_relative_to(seed) or seed.is_relative_to(path):
                raise ValueError(f"{key} trùng hoặc chứa thư mục seed.")
    if (Path(cfg["reports"]) / "runs").is_symlink():
        raise ValueError("Thư mục runs phải ở trong thư mục báo cáo.")


def new_id():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]


def open_run(root, run_id):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", run_id):
        raise ValueError("Mã lần chạy không hợp lệ.")
    folder = root / "runs" / run_id
    if folder.resolve().parent != (root / "runs").resolve():
        raise ValueError("Sai đường dẫn lần chạy.")
    state = read(folder / "state.json")
    if state["run_id"] != run_id or Path(state["config"]["reports"]) != root:
        raise ValueError("Sai lần chạy hoặc thư mục báo cáo.")
    return folder, state


def new_result(folder, cmd, cfg):
    revisions = folder / "revisions"
    revisions.mkdir(parents=True, exist_ok=True)
    revision = max((int(p.name) for p in revisions.iterdir() if p.name.isdigit()), default=0) + 1
    snapshot = revisions / str(revision)
    snapshot.mkdir()
    result = dict(run_id=folder.name, revision=revision, command=cmd, chapters=cfg.get("chapters") or "Tất cả",
                  created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                  applied=False, status="PASS", steps=[], issues=[], metrics={}, workbook=None,
                  next_action="Đã kiểm tra xong.", source_hash="")
    return result, snapshot


def step(result, name, detail, status="PASS"):
    result["steps"].append(dict(name=name, detail=detail, status=status))


def issue(result, message, level="WARNING", action="Kiểm tra lại dữ liệu đầu vào.", **fields):
    item = dict(id=f"v{len(result['issues']) + 1}", level=level, kind="validation",
                message=message, action=action, source="", target="", chapter=0, para=0)
    result["issues"].append(dict(item, **fields))


def summary(result):
    return {k: result[k] for k in ("run_id", "revision", "created_at", "command", "chapters", "status")}


def save(folder, snapshot, result, state):
    root = folder.parents[1]
    if result["status"] == "REVIEW":
        n = result["revision"]
        name = "review.xlsx" if n == 1 else f"review-r{n}.xlsx"
        review_excel.write_review(folder / name, result)
        result["workbook"] = name
        (snapshot / "original.xlsx").write_bytes((folder / name).read_bytes())
    history = []
    for path in folder.parent.glob("*/summary.json"):
        if path.parent != folder:
            try:
                history.append(summary(read(path)))
            except (OSError, ValueError, KeyError, TypeError):
                continue
    history.sort(key=lambda x: str(x["created_at"]), reverse=True)
    history.insert(0, summary(result))
    log = serialize(dict(summary(result), applied=result["applied"], steps=result["steps"]))
    html = dashboard.render(result, history)
    latest = dashboard.render(result, history, latest=True)
    for path in (snapshot, folder):
        atomic(path / "result.json", serialize(result))
        atomic(path / "execution.log", log)
    if state is not None:
        atomic(snapshot / "state.json", serialize(state))
        atomic(folder / "state.json", serialize(state))
    atomic(folder / "summary.json", serialize(summary(result)))
    atomic(folder / "dashboard.html", html)
    atomic(root / "dashboard.html", latest)
