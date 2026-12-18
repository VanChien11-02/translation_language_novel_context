"""So sánh và đăng ký phiên bản adapter trong SQL."""

import json
from .runtime import PT, utcnow
from .common import blank


def _model_metrics(row):
    ev = json.loads(row["EvalResult"]) if row.get("EvalResult") else {}
    ev = ev or {}
    gen = ev.get("generation") or {}
    return {"val_loss": ev.get("val_loss"), "pron_exact": gen.get("pronoun_set_exact_rate"),
            "pron_jaccard": gen.get("pronoun_set_jaccard"), "para_ok": gen.get("para_ok_rate"),
            "val_chapters": ev.get("val_chapters")}


def compare_metrics(new, old, tol_pron=0.02, tol_para=0.05, tol_loss=1.10):
    """(True|False|None, lý do). None = không so sánh được (tập val khác nhau hoặc chưa ghi)."""
    if not new["val_chapters"] or new["val_chapters"] != old["val_chapters"]:
        return None, ["không so sánh được: tập val khác nhau hoặc chưa được ghi trong model_info"]
    reasons = []
    if new["pron_exact"] is not None and old["pron_exact"] is not None and new["pron_exact"] < old["pron_exact"] - tol_pron:
        reasons.append(f"độ khớp bộ đại từ giảm: {old['pron_exact']} → {new['pron_exact']}")
    if new["para_ok"] is not None and old["para_ok"] is not None and new["para_ok"] < old["para_ok"] - tol_para:
        reasons.append(f"tỷ lệ giữ đúng đoạn giảm: {old['para_ok']} → {new['para_ok']}")
    if new["val_loss"] is not None and old["val_loss"] is not None and new["val_loss"] > old["val_loss"] * tol_loss:
        reasons.append(f"val_loss tăng: {old['val_loss']:.4f} → {new['val_loss']:.4f}")
    if new["pron_exact"] is None and new["val_loss"] is None:
        return None, ["adapter mới không có số đo để so sánh"]
    return (not reasons), reasons


def _print_compare(new, old, nid, oid):
    print(f"  {'chỉ số':26s} {'cũ #' + str(oid):>12s} {'mới #' + str(nid):>12s}")
    for k, label in (("pron_exact", "pronoun_set_exact_rate"), ("pron_jaccard", "pronoun_set_jaccard"),
                     ("para_ok", "para_ok_rate"), ("val_loss", "val_loss")):
        f = lambda v: "-" if v is None else f"{v:.4f}"
        print(f"  {label:26s} {f(old[k]):>12s} {f(new[k]):>12s}")
    print(f"  tập val: cũ {old['val_chapters']} · mới {new['val_chapters']}")


def cmd_import_model(db, path, activate=False, force=False):
    """Ghi kết quả Stage 2 (model_info.json) vào ModelVersions. Khi --activate: so với adapter đang dùng trên CÙNG
    tập val; nếu tệ hơn đáng kể thì KHÔNG kích hoạt (trừ khi --force)."""
    info = json.load(open(path, encoding="utf-8-sig"))
    miss = [k for k in ("base_model", "adapter_path", "template_version") if blank(info.get(k))]
    if miss:
        raise SystemExit(f"model_info.json thiếu: {miss}")
    if info["template_version"] != PT.TEMPLATE_VERSION:
        print(f"  ! template_version của adapter ({info['template_version']}) khác prompt_template hiện tại "
              f"({PT.TEMPLATE_VERSION}): KHÔNG dùng adapter này với pending_chunks mới")
    ev = dict(info.get("eval_result") or {})
    ev["val_chapters"] = info.get("val_chapters")
    mid, how = db.upsert("ModelVersions",
                         {"AdapterPath": info["adapter_path"], "TrainSetHash": info.get("train_set_hash")},
                         {"BaseModel": info["base_model"], "TemplateVersion": info["template_version"],
                          "TrainExamples": info.get("train_examples"),
                          "Hyperparams": json.dumps(info.get("hyperparams"), ensure_ascii=False),
                          "EvalResult": json.dumps(ev, ensure_ascii=False)},
                         "ModelVersionId", insert_only={"IsActive": 0, "CreatedAt": utcnow()})
    activated = False
    if activate:
        old = db.q(f"SELECT ModelVersionId, EvalResult FROM {db.t('ModelVersions')} WHERE IsActive = 1 "
                   f"AND ModelVersionId <> ?", [mid])
        ok, reasons = True, []
        if old:
            ok, reasons = compare_metrics(_model_metrics({"EvalResult": json.dumps(ev)}), _model_metrics(old[0]))
            _print_compare(_model_metrics({"EvalResult": json.dumps(ev)}), _model_metrics(old[0]), mid,
                           old[0]["ModelVersionId"])
        if ok is False and not force:
            print("  ! KHÔNG kích hoạt adapter mới (tệ hơn adapter đang dùng):")
            for x in reasons:
                print("    -", x)
            print("    Dùng --force nếu vẫn muốn đổi. Adapter vẫn được ghi vào ModelVersions.")
        else:
            if ok is None:
                print("  !", "; ".join(reasons))
            db.x(f"UPDATE {db.t('ModelVersions')} SET IsActive = 0 WHERE ModelVersionId <> ?", [mid])
            db.x(f"UPDATE {db.t('ModelVersions')} SET IsActive = 1 WHERE ModelVersionId = ?", [mid])
            activated = True
    db.commit()
    print(f"ModelVersions #{mid} ({how}){' - đang kích hoạt' if activated else ''}: {info['adapter_path']}")


def cmd_compare_models(db, new_id=None, old_id=None):
    rows = db.q(f"SELECT ModelVersionId, AdapterPath, EvalResult, IsActive, CreatedAt FROM {db.t('ModelVersions')} "
                f"ORDER BY ModelVersionId")
    if len(rows) < 2 and not (new_id and old_id):
        raise SystemExit("Cần ít nhất hai adapter trong ModelVersions để so sánh.")
    by = {r["ModelVersionId"]: r for r in rows}
    nid = new_id or rows[-1]["ModelVersionId"]
    oid = old_id or next((r["ModelVersionId"] for r in rows if r["IsActive"] and r["ModelVersionId"] != nid),
                         rows[-2]["ModelVersionId"])
    new, old = _model_metrics(by[nid]), _model_metrics(by[oid])
    _print_compare(new, old, nid, oid)
    ok, reasons = compare_metrics(new, old)
    print("  =>", {True: "mới KHÔNG tệ hơn: có thể kích hoạt", False: "mới TỆ HƠN: " + "; ".join(reasons),
                   None: reasons[0] if reasons else ""}[ok])
