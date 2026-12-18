"""s3_common.py - tiện ích dùng chung cho package Stage 3 (dịch chương mới).

Nguyên tắc:
  - KHÔNG chép lại logic của Stage 1/2: chunk, ngữ cảnh, prompt đều gọi thẳng code Stage 1 (steps/) và src/shared.
  - Module này không import torch / unsloth / pyodbc, nên test được trên máy không có GPU và không có SQL Server.
"""
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

PKG_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.abspath(os.path.join(PKG_DIR, ".."))


def setup_paths(extra=()):
    """Thêm các thư mục code vào sys.path (đứng TRƯỚC các thư mục khác, theo đúng thứ tự ưu tiên bên dưới).
    Trên Colab, nếu mọi file nằm chung một thư mục phẳng thì các thư mục không tồn tại sẽ bị bỏ qua."""
    cands = [os.path.join(SRC_DIR, "shared"),                          # bản chuẩn prompt_template, para_mode, translation_qa...
             os.path.join(SRC_DIR, "STAGE2_FINE_TUNE_MODEL", "training"),
             os.path.join(SRC_DIR, "STAGE2_FINE_TUNE_MODEL", "evaluation"),
             os.path.join(SRC_DIR, "STAGE1_PREPARE_DATA_TRAIN"),
             os.path.join(SRC_DIR, "STAGE1_PREPARE_DATA_TRAIN", "steps"),
             os.path.join(SRC_DIR, "/content/drive/MyDrive/Colab_Notebooks/AI_translation"),
             os.path.join(SRC_DIR, "/content/drive/MyDrive/Colab_Notebooks/AI_translation/set_up", "file_py"),
             os.path.join(SRC_DIR, "/content/drive/MyDrive/Colab_Notebooks/AI_translation/set_up", "shared"),
             os.path.join(SRC_DIR, "/content/drive/MyDrive/Colab_Notebooks/AI_translation/set_up", "steps"),
             PKG_DIR, *extra]
    for p in reversed(cands):
        if os.path.isdir(p) and p not in sys.path:
            sys.path.insert(0, p)


setup_paths()


# ------------------------------------------------------------------ băm và định danh
def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def make_chunk_id(chapter, para_start, para_end, source_hash):
    """Định danh ổn định giữa các lần chạy: băm của (chương, đoạn đầu, đoạn cuối, nội dung nguồn). 16 ký tự hex."""
    return sha256_text(f"{chapter}|{para_start}|{para_end}|{source_hash}")[:16]


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ------------------------------------------------------------------ jsonl
def read_jsonl(path, tolerant=False):
    """Đọc jsonl. tolerant=True: bỏ qua dòng hỏng (thường là dòng cuối bị cắt khi phiên Colab/Kaggle bị ngắt)
    và trả về thêm số dòng bị bỏ: (rows, n_bad). tolerant=False: trả về danh sách và báo lỗi nếu có dòng hỏng."""
    rows, bad = [], 0
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                if not tolerant:
                    raise ValueError(f"{path}: dòng {n} không phải JSON hợp lệ")
                bad += 1
    return (rows, bad) if tolerant else rows


def repair_jsonl_tail(data):
    """Giữ dòng cuối hợp lệ và bỏ riêng phần JSON dở chưa xuống dòng."""
    if not data or data.endswith(b"\n"):
        return data
    cut = data.rfind(b"\n") + 1
    try:
        json.loads(data[cut:].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return data[:cut]
    return data + b"\n"


class JsonlWriter:
    """Ghi NỐI TIẾP từng dòng và đẩy xuống đĩa ngay (flush + fsync), để phiên bị ngắt giữa chừng chỉ mất tối đa một dòng.
    Khi mở lại file có dòng cuối bị cắt dở thì cắt bỏ dòng đó (dòng hợp lệ nhưng thiếu xuống dòng thì được bổ sung)."""

    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.repaired = self._repair_tail(path)
        self._f = open(path, "a", encoding="utf-8")

    @staticmethod
    def _repair_tail(path):
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            return False
        with open(path, "rb") as f:
            data = f.read()
        keep = repair_jsonl_tail(data)
        if keep == data:
            return False
        with open(path, "wb") as f:
            f.write(keep)
        return True

    def write(self, obj):
        self._f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self._f.flush()
        os.fsync(self._f.fileno())

    def close(self):
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# ------------------------------------------------------------------ khớp phiên bản (mục A của fix list)
class CompatError(RuntimeError):
    """Template / para_mode / adapter không khớp với dữ liệu đã dùng để train: dịch sẽ giảm chất lượng mà không báo lỗi."""


def verify_compat(bundle_manifest, pt_path, pm_path, adapter_results=None, expect_template=None, *, allow_missing_version=False):
    """So bản prompt_template.py, para_mode.py ĐANG DÙNG với manifest.json của bundle train (bản export dùng để train adapter).
    Khác phiên bản hoặc khác băm file -> CompatError (từ chối chạy). Trả về danh sách cảnh báo (không chặn).

    bundle_manifest : dict đọc từ manifest.json của drive_bundle (có template_version, template_sha256, para_mode_sha256)
    adapter_results : dict đọc từ results.json của lần train (có template_version, family, bundle_sha256), hoặc None
    """
    errors, warnings = [], []
    import prompt_template as PT                                     # bản đang dùng (đã nằm trên sys.path)
    version = bundle_manifest.get("template_version")
    if version != PT.TEMPLATE_VERSION and not (allow_missing_version and version in (None, "")):
        errors.append(f"template_version: bundle {bundle_manifest.get('template_version')} != prompt_template {PT.TEMPLATE_VERSION}")
    if expect_template and expect_template != PT.TEMPLATE_VERSION:
        errors.append(f"template_version mong đợi {expect_template} != prompt_template {PT.TEMPLATE_VERSION}")
    want = bundle_manifest.get("template_sha256")
    if want and sha256_file(pt_path) != want:
        errors.append("prompt_template.py khác bản nằm trong bundle train (băm SHA-256 lệch)")
    want = bundle_manifest.get("para_mode_sha256")
    if want and sha256_file(pm_path) != want:
        errors.append("para_mode.py khác bản nằm trong bundle train (băm SHA-256 lệch): mode đoán ra sẽ lệch lúc train")
    if not bundle_manifest.get("pronoun_config"):
        warnings.append("manifest không có pronoun_config: dòng <pronouns> có thể khác lúc train")
    if bundle_manifest.get("scope") not in (None, "chapter"):
        warnings.append(f"manifest scope = {bundle_manifest.get('scope')!r}, Stage 3 dựng prompt với scope = 'chapter'")
    if adapter_results:
        if adapter_results.get("template_version") != PT.TEMPLATE_VERSION:
            errors.append(f"adapter train bằng template {adapter_results.get('template_version')}, đang dùng {PT.TEMPLATE_VERSION}")
        if adapter_results.get("bundle_sha256") != bundle_manifest.get("sha256"):
            warnings.append("adapter được train trên bundle khác bundle này (băm train/val lệch): template phải cùng, "
                            "còn dữ liệu có thể khác; xác nhận đúng bundle trước khi so số đo")
    if errors:
        raise CompatError("; ".join(errors))
    return warnings
