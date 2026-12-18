"""Keep generated data outside the four source files, including on legacy CLIs."""
from pathlib import Path

PRIMARY = Path(__file__).resolve().parents[2] / "data/transfer_and_annotation/seed"


def auxiliary(seed):
    root = Path(seed).resolve()
    side = root.with_name(root.name + "_aux")
    if root == PRIMARY.resolve() or side.is_dir():
        return side
    return None


def proposal(seed, name):
    side = auxiliary(seed)
    if side is None:
        return str(Path(seed) / name)
    folder = side / "review"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / name)


def cache(seed):
    side = auxiliary(seed)
    old = Path(seed) / "llm_cache"
    if side is None or (old.is_dir() and not (side / "cache").exists()):
        return str(old)
    return str(side / "cache")


def backup(path):
    file = Path(path)
    if file.parent.name == "review" and file.parent.parent.name.endswith("_aux"):
        folder = file.parent.parent / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (file.name + ".bak")
        if path.exists():
            from uuid import uuid4
            path = folder / f"{file.name}.{uuid4().hex}.bak"
        return str(path)
    return str(file) + ".bak"
