"""Ghi một phiên bản adapter (từ <run-dir>/results.json) vào dbo.ModelVersions của SQL Server.

dbo.ModelVersions chỉ lưu SIÊU DỮ LIỆU và đường dẫn (không lưu trọng số): BaseModel, AdapterPath, TemplateVersion,
Hyperparams (JSON), EvalResult (JSON), IsActive. Trọng số adapter nằm ở Hugging Face / Drive; AdapterPath chỉ trỏ tới đó.

Mặc định chỉ IN câu lệnh (dry-run). Muốn ghi thật: thêm --execute và đặt biến môi trường CT_DB_CONN (chuỗi kết nối pyodbc;
KHÔNG đặt trong mã nguồn hay notebook). Đặt phiên bản làm mặc định để dịch: thêm --activate --yes (IsActive = 1, các bản khác về 0).

Ví dụ:
  python register_model_version.py --run-dir runs/qwen3-4b_ch31_50 --adapter-path hf://user/novel-adapters/qwen3-4b_ch31_50/adapter \
      --adapter-dir runs/qwen3-4b_ch31_50/adapter --expect-template v2
Lưu ý: script chỉ chèn 6 cột đã liệt kê trong DATABASE_SCHEMA_GUIDE.md; nếu bảng thật có thêm cột NOT NULL không có mặc định thì
INSERT sẽ lỗi: kiểm tra bằng  EXEC sp_help 'dbo.ModelVersions'.  Chưa chạy thử với SQL Server thật.
"""
import argparse
import hashlib
import json
import os
import sys

if not __package__:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from evaluation import quality_checks as Q
else:
    from ..evaluation import quality_checks as Q

LIMITS = dict(BaseModel=100, AdapterPath=400, TemplateVersion=20)
ARG_KEYS = ("lr", "epochs", "batch", "grad_accum", "max_seq", "seed", "packing", "styles", "train_chapters", "replay_frac",
            "init_adapter")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_samples(run_dir):
    p = os.path.join(run_dir, "samples.jsonl")
    return [json.loads(l) for l in open(p, encoding="utf-8")] if os.path.exists(p) else []


def build_row(results, adapter_path, adapter_sha=None, samples=None, activate=False, note=None):
    a = results.get("args") or {}
    hp = {k: a.get(k) for k in ARG_KEYS}
    hp.update(r=a.get("rank"), lora_alpha=a.get("rank"), family=results.get("family"), preset=results.get("model"),
              n_train=results.get("n_train"), optimizer_steps=results.get("optimizer_steps"), train_loss=results.get("train_loss"),
              train_seconds=results.get("train_seconds"), tokens=results.get("tokens"), bundle_sha256=results.get("bundle_sha256"),
              resumed_from=results.get("resumed_from"), libs=results.get("libs"), finished=results.get("finished"),
              adapter_sha256=adapter_sha, note=note)
    ev = {"summary": results.get("eval") or {},
          "sampling": {k: a.get(k) for k in ("temperature", "top_p", "top_k", "rep_penalty", "no_repeat_ngram",
                                             "greedy", "sample_seed", "batch_size", "batch_sort")}}
    if samples:
        sets = sorted({s["set"] for s in samples})
        ev["quality"] = {}
        for st in sets:
            ss = [s for s in samples if s["set"] == st]
            q = Q.aggregate(ss)
            if all("gold_pron_bad" in s for s in ss):
                q["pron_violations_net"] = sum(1 for s in ss for b in s["pron_bad"] if b["id"] not in s["gold_pron_bad"])
            q["chapters"] = sorted({s["chapter"] for s in ss})
            ev["quality"][st] = q
    row = dict(BaseModel=results.get("hf_name") or "", AdapterPath=adapter_path, TemplateVersion=results.get("template_version") or "",
               Hyperparams=json.dumps(hp, ensure_ascii=False, sort_keys=True),
               EvalResult=json.dumps(ev, ensure_ascii=False, sort_keys=True), IsActive=1 if activate else 0)
    for col, lim in LIMITS.items():
        if not row[col]:
            raise ValueError(f"{col} đang trống")
        if len(row[col]) > lim:
            raise ValueError(f"{col} dài {len(row[col])} ký tự, vượt giới hạn {lim} của cột")
    return row


def statements(row):
    """Danh sách (sql, tham số) chạy trong MỘT giao dịch."""
    out = []
    if row["IsActive"]:
        out.append(("UPDATE dbo.ModelVersions SET IsActive = 0 WHERE IsActive = 1", ()))
    out.append(("INSERT INTO dbo.ModelVersions (BaseModel, AdapterPath, TemplateVersion, Hyperparams, EvalResult, IsActive) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (row["BaseModel"], row["AdapterPath"], row["TemplateVersion"], row["Hyperparams"], row["EvalResult"], row["IsActive"])))
    out.append(("SELECT CAST(SCOPE_IDENTITY() AS INT)", ()))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True, help="thư mục lần chạy chứa results.json (và samples.jsonl)")
    ap.add_argument("--adapter-path", required=True, help="đường dẫn lưu vào cột AdapterPath, vd hf://user/repo/subdir/adapter hoặc đường dẫn Drive")
    ap.add_argument("--adapter-dir", help="thư mục adapter trên máy để tính SHA256 (lưu vào Hyperparams.adapter_sha256)")
    ap.add_argument("--expect-template", help="từ chối nếu TemplateVersion trong results.json khác giá trị này (vd v2)")
    ap.add_argument("--note", help="ghi chú tự do (lưu vào Hyperparams.note)")
    ap.add_argument("--activate", action="store_true", help="đặt làm phiên bản mặc định để dịch (cần --yes khi --execute)")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--execute", action="store_true", help="ghi thật vào DB (mặc định chỉ in)")
    args = ap.parse_args(argv)

    results = json.load(open(os.path.join(args.run_dir, "results.json"), encoding="utf-8"))
    if args.expect_template and results.get("template_version") != args.expect_template:
        sys.exit(f"TemplateVersion {results.get('template_version')!r} khác mong đợi {args.expect_template!r}; không ghi.")
    if not results.get("eval"):
        print("CẢNH BÁO: results.json chưa có kết quả đánh giá (eval rỗng); EvalResult sẽ gần như trống.")
    sha = None
    if args.adapter_dir:
        f = os.path.join(args.adapter_dir, "adapter_model.safetensors")
        sha = sha256_file(f) if os.path.exists(f) else sys.exit(f"không thấy {f}")
    row = build_row(results, args.adapter_path, sha, load_samples(args.run_dir), args.activate, args.note)
    stmts = statements(row)
    for sql, params in stmts:
        shown = tuple((p if not isinstance(p, str) or len(p) < 80 else p[:77] + "...") for p in params)
        print(sql, "\n   tham số:", shown)
    if not args.execute:
        print("\n(dry-run: chưa ghi gì. Thêm --execute để ghi thật.)")
        return 0
    if args.activate and not args.yes:
        sys.exit("--activate làm đổi model mặc định của Stage 3; thêm --yes để xác nhận.")
    CONN_STR = os.environ.get(
    "CTX_CONN",
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=ContextTranslate;"
    "Trusted_Connection=yes;TrustServerCertificate=yes",
    )
    if not CONN_STR:
        sys.exit("cần biến môi trường CTX_CONN (chuỗi kết nối pyodbc)")
    import pyodbc
    conn = pyodbc.connect(CONN_STR, autocommit=False)
    try:
        cur = conn.cursor()
        new_id = None
        for sql, params in stmts:
            cur.execute(sql, params)
            if sql.startswith("SELECT"):
                new_id = cur.fetchone()[0]
        conn.commit()
        print(f"Đã ghi ModelVersionId = {new_id}")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
