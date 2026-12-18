"""Load the original ctx runtime only when a legacy command needs it."""

import importlib.util
import os
import sys
from functools import lru_cache
from pathlib import Path


def legacy_home():
    configured = os.environ.get("CTX_LEGACY_HOME")
    if not configured:
        raise SystemExit("Đặt CTX_LEGACY_HOME tới thư mục chứa bộ runtime ctx lịch sử.")
    return str(Path(configured).resolve())


@lru_cache(maxsize=None)
def dependency(name):
    file = Path(legacy_home()) / f"{name}.py"
    if not file.is_file():
        raise SystemExit(
            f"ctx.py lịch sử cần {file.name}. Trỏ CTX_LEGACY_HOME tới bộ chạy ctx cũ "
            "hoặc dùng CLI hiện hành của Stage 1, 2, 3 và 4."
        )
    if str(file.parent) not in sys.path:
        sys.path.insert(0, str(file.parent))
    spec = importlib.util.spec_from_file_location(f"_legacy_ctx_{name}", file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class LegacyModule:
    def __init__(self, name):
        self.name = name

    def __getattr__(self, key):
        return getattr(dependency(self.name), key)


C = LegacyModule("config")
PT = LegacyModule("prompt_template")
QA = LegacyModule("pronoun_qa")
TQ = LegacyModule("translation_qa")
AC = LegacyModule("align_clean")


def open_database(sqlite_path):
    db = dependency("db").DB
    return db.sqlite(sqlite_path) if sqlite_path else db.sqlserver(C.SQLSERVER_CONN)


def utcnow():
    return dependency("db").utcnow()
