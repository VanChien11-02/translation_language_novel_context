"""s3_validate.py - VALIDATOR DÙNG CHUNG cho resume, import và merge (S3-02): một dòng kết quả có đúng là bản dịch của CHÍNH bản ghi pending này không?

Dùng một nơi, không nhân bản logic. Trả về danh sách mã lý do (rỗng = hợp lệ):
  bad_status        status không thuộc ok / needs_review / failed
  chunk_mismatch    chunk_id, chương hoặc phạm vi đoạn khác pending
  source_mismatch   source_sha khác source_hash của pending (kết quả của nguồn khác)
  context_mismatch  context_hash khác pending (ngữ cảnh / rule / glossary / examples đã đổi)
  run_mismatch      run_fingerprint khác lần chạy mong đợi (adapter / cấu hình khác)
  bad_para_ids      para_ids / para_numbers không đúng CHÍNH XÁC danh sách có thứ tự của pending (thiếu, thừa, đảo, trùng)
  bad_output        đầu ra thô không đủ nhãn [P#], trùng, rỗng, sai thứ tự (kiểm bằng s3_checks, không qua parser gộp trùng)
  legacy_unverified thiếu source_sha / context_hash / run_id / run_fingerprint. Chỉ merge có thể cho phép dùng lại.
Không bao giờ tự sửa thứ tự hoặc tự gán băm cho dữ liệu cũ.
"""
import s3_common  # noqa: F401  (đưa các thư mục code vào sys.path)
import s3_checks as K
import s3_run as R

STATUSES = ("ok", "needs_review", "failed")
OK_STATUS = ("ok", "needs_review")


def _present(value):
    return isinstance(value, str) and bool(value.strip())


def is_legacy(row):
    return any(not _present(row.get(field)) for field in ("source_sha", "context_hash", "run_id", "run_fingerprint"))


def manifest_check_config(manifest):
    """Khôi phục ngưỡng QA của run, hoặc trả None nếu manifest cũ chưa lưu cấu hình."""
    try:
        identity = (manifest or {}).get("identity") or {}
        values = (identity.get("config") or {}).get("check")
        if values is None:
            return None
        if not isinstance(values, dict):
            raise TypeError("check phải là JSON object")
        values = dict(values)
        if "length_hard" in values:
            values["length_hard"] = tuple(values["length_hard"])
            lo, hi = values["length_hard"]
            if not (0 <= lo <= hi):
                raise ValueError("length_hard phải có hai ngưỡng tăng dần")
        if "leftover_allow" in values:
            values["leftover_allow"] = frozenset(values["leftover_allow"])
        return K.CheckConfig(**values)
    except (AttributeError, TypeError, ValueError) as e:
        raise R.RunMismatch(f"identity.config.check trong run_manifest.json không hợp lệ: {e}") from e


def validate_result(rec, row, expected_fp=None, trust_legacy=False, *, expected_run_id=None, check_cfg=None):
    return check_result(rec, row, expected_fp, trust_legacy, expected_run_id=expected_run_id, check_cfg=check_cfg)[0]


def check_result(rec, row, expected_fp=None, trust_legacy=False, *, expected_run_id=None, check_cfg=None):
    """Trả về (lý do từ chối, dòng có trạng thái QA hiệu lực). Giữ nguyên dòng gốc."""
    status = row.get("status")
    if status not in STATUSES:
        return ["bad_status"], row
    reasons = []
    if (row.get("chunk_id"), row.get("chapter"), row.get("para_start"), row.get("para_end")) != (rec["chunk_id"], rec["chapter"], rec["para_start"], rec["para_end"]):
        reasons.append("chunk_mismatch")
    for field, want, code in (("source_sha", rec.get("source_hash"), "source_mismatch"),
                              ("context_hash", rec.get("context_hash"), "context_mismatch"),
                              ("run_id", expected_run_id, "run_mismatch"),
                              ("run_fingerprint", expected_fp, "run_mismatch")):
        got = row.get(field)
        check_expected = want is not None or field in ("source_sha", "context_hash")
        malformed = got is not None and not isinstance(got, str)
        if (malformed or (_present(got) and check_expected and got != want)) and code not in reasons:
            reasons.append(code)
    if is_legacy(row) and not trust_legacy:
        reasons.append("legacy_unverified")
    if status in OK_STATUS:
        if row.get("para_ids") != [p["id"] for p in rec["paras"]] or row.get("para_numbers") != [p["para"] for p in rec["paras"]]:
            reasons.append("bad_para_ids")
        elif not isinstance(row.get("output"), str):
            reasons.append("bad_output")
        else:
            qa = K.check_output(rec, row["output"], check_cfg)
            if qa["structural"]:
                reasons.append("bad_output")
            elif not reasons and status == "ok" and qa["hard"]:
                row = dict(row, status="needs_review", original_status=status, qa_version=K.QA_VERSION,
                           rechecked_hard=qa["hard"], hard=qa["hard"], soft=qa["soft"], reasons=qa["flags"], details=qa["details"])
    return reasons, row
