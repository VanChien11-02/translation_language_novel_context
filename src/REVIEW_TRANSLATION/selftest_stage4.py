#!/usr/bin/env python3
"""Test Stage 4 (review theo đoạn, học lại có kiểm soát) KHÔNG cần GPU:
    python selftest_stage4.py annotation_sheet_annotated.xlsx bản_gốc_1.txt"""
import json, os, sqlite3, subprocess, sys, tempfile
from pathlib import Path
from openpyxl import load_workbook

xlsx, srcfile = (str(Path(path).resolve()) for path in sys.argv[1:3])
root = Path(__file__).resolve().parents[2]
tmp = tempfile.mkdtemp()
dbf, out = os.path.join(tmp, "t.db"), os.path.join(tmp, "out")
run = lambda *a, ok=True: subprocess.run(
    [sys.executable, "-m", "src.STAGE2_FINE_TUNE_MODEL.legacy_ctx.cli", "--sqlite", dbf, *a],
    cwd=root, check=ok, capture_output=True, text=True)
sys.path.insert(0, str(root))
from src.STAGE2_FINE_TUNE_MODEL.legacy_ctx import review as ctx

# ---- hàm thuần ----
assert ctx.parse_refs("[3-57], 3-60:62 ; 4-1") == [(3, 57, 57), (3, 60, 62), (4, 1, 1)]
try:
    ctx.parse_refs("abc"); raise SystemExit("parse_refs phải từ chối đầu vào sai")
except SystemExit as e:
    assert "Không hiểu" in str(e)
vf = os.path.join(tmp, "val_chapters.txt"); open(vf, "w").write("# ghi chú\n10-12 # val\n15\n")
assert ctx.read_val_chapters(tmp) == [10, 11, 12, 15]

# ---- dựng chương 3 (nháp) như Stage 3 ----
run("init-db"); run("import-annotations", xlsx); run("sync-seeds")
ws = load_workbook(xlsx)["Annotate"]
hdr = [c.value for c in ws[1]]
truth = {int(r[hdr.index("para")]): dict(zip(hdr, r)) for r in ws.iter_rows(min_row=2, values_only=True)
         if r[hdr.index("chapter")] == 2}
gold = {k: v["target_vi"] for k, v in truth.items()}
txt = open(srcfile, encoding="utf-8-sig").read()
ch3 = os.path.join(tmp, "ch3_en.txt")
open(ch3, "w", encoding="utf-8").write(txt[txt.index("Chapter 2"):].replace("Chapter 2:", "Chapter 3:", 1))
run("ingest", "--source", ch3, "--out", out)
run("export-pending", "--chapter", "3", "--out", out)
bundle = os.path.join(out, "pending_bundle_ch3"); sys.path.insert(0, bundle)
import infer_utils as IU
man, recs = IU.load_pending_bundle(bundle)
BAD = {57, 58}
class Stub:
    def apply_chat_template(self, messages, tokenize=False, add_generation_prompt=False, enable_thinking=True):
        t = "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in messages)
        return t + ("<|im_start|>assistant\n" if add_generation_prompt else "")
def draftgen(prompt, params, rec):
    return "\n".join(f"[{p['id']}] " + (("SAI " + gold[p['para']]) if p['para'] in BAD else gold[p['para']])
                     for p in rec["paras"]), len(prompt), 100
outp = os.path.join(tmp, "translated.jsonl")
IU.run_all(draftgen, Stub(), recs, outp, model_meta={"base_model": "stub", "adapter_path": "/a/1"}, progress=lambda m: None)
run("import-translated", "--file", outp, "--out", out)
run("merge", "--chapters", "3", "--out", out)
assert "[3-57] SAI " in open(os.path.join(out, "reading", "ch003_vi_numbered.txt"), encoding="utf-8").read()

# ---- 1. review-export theo ĐOẠN ----
r = run("review-export", "--refs", "[3-57],3-58", "--out", out); print(r.stdout.strip())
sheets = sorted(os.listdir(os.path.join(out, "review"))); sheet = os.path.join(out, "review", sheets[-1])
wb = load_workbook(sheet); rv = wb["Review"]
h = [c.value for c in rv[1]]
rows = [dict(zip(h, x)) for x in rv.iter_rows(min_row=2, values_only=True)]
chunk_key = rows[0]["chunk"]
assert len({x["chunk"] for x in rows}) == 1 and len(rows) > 2, "phải xuất CẢ chunk chứa đoạn bị báo"
assert {x["para"] for x in rows if x["flagged"] == "Y"} == BAD
assert all(x["target_vi"] == x["draft_vi"] for x in rows), "target_vi phải điền sẵn bằng bản nháp"
assert any(x["speaker"] for x in rows if x["mode"] == "speech"), "phải có nhãn đoán sẵn"
a, b = [int(v) for v in chunk_key.split(":")[1].split("-")]       # b = đoạn cuối + 1
assert {x["para"] for x in rows} == set(range(a, b))

# ---- 2. người dùng sửa: bản dịch đúng + nhãn đúng + confirmed ----
for row in rv.iter_rows(min_row=2):
    d = {h[i]: c for i, c in enumerate(row)}
    p = d["para"].value; t = truth[p]
    d["mode"].value = t["mode"]; d["speaker"].value = t["speaker"]; d["listener"].value = t["listener"]
    d["state"].value = t["state"]; d["target_vi"].value = gold[p]; d["confirmed"].value = "Y"
    if d["flagged"].value == "Y": d["error_type"].value = "pronoun"
edited = os.path.join(tmp, "edited.xlsx"); wb.save(edited)
r = run("review-import", "--file", edited, "--out", out); print("\n".join(r.stdout.strip().splitlines()[:4]))
c = sqlite3.connect(dbf)
q = lambda sql, *p: c.execute(sql, p).fetchall()
assert q("select count(*) from ChapterParagraphs where ChapterNumber=3 and AlignConf='review'")[0][0] == b - a
for p in range(a, b):
    tv, lm, ic = q("select TargetVI, LabelMode, IsConfirmed from ChapterParagraphs where ChapterNumber=3 and ParaIndex=?", p)[0]
    assert tv == gold[p] and ic == 1 and (lm == "full"), (p, tv, lm, ic)
assert q("select count(*) from TranslationCorrections")[0][0] == len(BAD)
assert q("select count(*) from TranslationCorrections where ErrorType='pronoun'")[0][0] == len(BAD)
assert q("select IsReviewed from TranslationChunks where ParaStart=? and ParaEnd=?", a, b)[0][0] == 1
assert "SAI" not in q("select TargetVI from TranslationChunks where ParaStart=? and ParaEnd=?", a, b)[0][0]
r = run("review-import", "--file", edited, "--out", out)          # nhập lại: không nhân đôi
assert q("select count(*) from TranslationCorrections")[0][0] == len(BAD)
# import-translated không được ghi đè chunk đã review
run("import-translated", "--file", outp, "--out", out)
assert "SAI" not in q("select TargetVI from TranslationChunks where ParaStart=? and ParaEnd=?", a, b)[0][0]
# sheet bị sửa nguồn -> từ chối
bad = load_workbook(edited); bw = bad["Review"]; bw.cell(2, h.index("source_en") + 1).value = "đã bị đổi"
bpath = os.path.join(tmp, "bad.xlsx"); bad.save(bpath)
assert run("review-import", "--file", bpath, "--out", out, ok=False).returncode != 0

# ---- 3. dữ liệu train: chỉ chunk ĐÃ REVIEW của chương 3, cả hai dạng ----
r = run("train-status"); print(r.stdout.strip())
assert "CHƯA CÓ" in r.stdout and "Chưa có adapter" in r.stdout
run("export-train", "--out", out, "--val-chapters", "none")
tr = [json.loads(l) for l in open(os.path.join(out, "train.jsonl"), encoding="utf-8")]
c3 = [x for x in tr if x["chapter"] == 3]
assert c3 and all(a <= x["para_start"] and x["para_end"] <= b for x in c3), "chỉ chunk đã review được dùng"
assert {x["labeled"] for x in c3} == {True, False}, "chunk review đủ nhãn phải cho cả hai dạng"
assert not any("SAI" in t for x in c3 for t in x["target"])

# ---- 4. val cố định + so adapter ----
def info(path, exact, loss, val, thash):
    d = {"base_model": "m", "adapter_path": path, "template_version": "v2", "train_set_hash": thash,
         "train_examples": 50, "hyperparams": {}, "val_chapters": val,
         "eval_result": {"val_loss": loss, "generation": {"pronoun_set_exact_rate": exact, "para_ok_rate": 1.0}}}
    p = os.path.join(tmp, thash + ".json"); json.dump(d, open(p, "w")); return p
active = lambda: q("select AdapterPath from ModelVersions where IsActive=1")
run("import-model", "--file", info("/a/A", 0.60, 1.0, [10, 11, 12], "hA"), "--activate")
c = sqlite3.connect(dbf); assert active() == [("/a/A",)]
r = run("import-model", "--file", info("/a/B", 0.40, 1.0, [10, 11, 12], "hB"), "--activate"); print(r.stdout.strip().splitlines()[-3:])
c = sqlite3.connect(dbf); assert active() == [("/a/A",)] and "KHÔNG kích hoạt" in r.stdout, "adapter tệ hơn không được tự kích hoạt"
run("import-model", "--file", info("/a/B", 0.40, 1.0, [10, 11, 12], "hB"), "--activate", "--force")
c = sqlite3.connect(dbf); assert active() == [("/a/B",)]
run("import-model", "--file", info("/a/C", 0.70, 0.9, [10, 11, 12], "hC"), "--activate")
c = sqlite3.connect(dbf); assert active() == [("/a/C",)]
r = run("import-model", "--file", info("/a/D", 0.10, 2.0, [20], "hD"), "--activate")     # khác tập val: không so sánh được
c = sqlite3.connect(dbf); assert active() == [("/a/D",)] and "không so sánh được" in r.stdout
r = run("compare-models", "--new", "3", "--old", "1"); print(r.stdout.strip().splitlines()[-2:])
assert "mới KHÔNG tệ hơn" in r.stdout
r = run("train-status"); assert "Adapter đang dùng" in r.stdout
print("OK")
