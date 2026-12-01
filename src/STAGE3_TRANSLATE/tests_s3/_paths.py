"""Đưa thư mục cha (chứa s3_*.py) vào sys.path để test chạy được từ thư mục tests_s3/ hoặc từ thư mục STAGE3_TRANSLATE/.
Mọi file test_s3_*.py phải `import _paths` TRƯỚC các import s3_*."""
import sys
from pathlib import Path

PKG_DIR = str(Path(__file__).resolve().parents[1])
if PKG_DIR not in sys.path:
    sys.path.insert(0, PKG_DIR)
