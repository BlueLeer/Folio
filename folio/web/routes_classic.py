"""早期 /classic 买卖合同卖方追款演示流路由（向后兼容维护）。"""

from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from flask import Blueprint, abort, request, send_file

from folio.classic import pack as pack_mod
from folio.classic import skeleton
from folio.classic.writer import render_docx
from folio.core import store
from folio.reading import reading

bp = Blueprint("classic_routes", __name__)


@bp.post("/api/<cid>/review/<eid>")
def review(cid, eid):
    c = store.load(cid)
    store.check_version(c)
    p = store.get_pack(c)
    d = next((x for x in c["docs"] if x["id"] == eid), None)
    if not d:
        abort(404)
    body = request.json or {}
    changes = {
        k: store.clean(body.get(k, d[k]))
        for k in ["seller", "buyer", "order", "date", "amount", "kind", "note", "title"]
    }
    status = body.get("status", "confirmed")
    if status not in ("confirmed", "doubtful"):
        raise ValueError("状态仅支持 confirmed 或 doubtful")
    reason = store.clean(body.get("reason", ""))
    reviewed_page = body.get("page", d.get("page", 0))
    if changes["kind"] not in p["_kinds"] or not changes["title"]:
        raise ValueError("请核对标题和分类")
    m = store.validate_amount(changes["amount"])
    req_fields = [p["字段"][cn] for cn in p["材料类型"][changes["kind"]].get("必填", [])]
    if status == "confirmed" and "amount" in req_fields and not m:
        raise ValueError("请填写原件金额")
    if changes["date"]:
        date.fromisoformat(changes["date"])
    changes["amount"] = m
    skeleton.upsert_doc_review(
        c, d, changes, status, reason, reviewed_page, datetime.now().isoformat(timespec="seconds"), p
    )
    reading.sync_legacy(c, d)
    c["version"] += 1
    store.save(c)
    return store.view(c)


@bp.post("/api/<cid>/record/<rid>")
def edit_record(cid, rid):
    c = store.load(cid)
    store.check_version(c)
    rec = next((r for r in c["records"] if r["id"] == rid), None)
    if not rec:
        abort(404)
    body = request.json or {}
    status = body.get("status")
    if status and status not in ("pending", "confirmed", "doubtful", "retracted"):
        raise ValueError("不支持的记载状态")
    val = None
    if "value" in body:
        val = store.clean(body["value"])
        if rec["field"] == "amount":
            val = store.validate_amount(val)
        elif rec["field"] == "date" and val:
            date.fromisoformat(val)
    reason = store.clean(body.get("reason", ""))
    reviewed_page = body.get("page", rec.get("page", 0))
    skeleton.update_single_record(
        c, rid, val, status, reason, reviewed_page, datetime.now().isoformat(timespec="seconds")
    )
    reading.sync_legacy(c, reading.get(c["docs"], rec["doc_id"]))
    c["version"] += 1
    store.save(c)
    return store.view(c)


@bp.post("/api/<cid>/record/add/<eid>")
def create_record(cid, eid):
    c = store.load(cid)
    store.check_version(c)
    p = store.get_pack(c)
    d = next((x for x in c["docs"] if x["id"] == eid), None)
    if not d:
        abort(404)
    body = request.json or {}
    field = body.get("field", "")
    if field not in pack_mod.ENGINE_FIELDS:
        raise ValueError("不支持的字段名")
    val = store.clean(body.get("value", ""))
    if field == "amount":
        val = store.validate_amount(val)
        if not val:
            raise ValueError("请填写金额")
    elif field == "date" and val:
        date.fromisoformat(val)
    status = body.get("status", "confirmed")
    if status not in ("pending", "confirmed", "doubtful"):
        raise ValueError("不支持的记载状态")
    reason = store.clean(body.get("reason", ""))
    reviewed_page = body.get("page", d.get("page", 0))
    skeleton.add_record(
        c, eid, field, val, status, reason, reviewed_page, datetime.now().isoformat(timespec="seconds"), p
    )
    reading.sync_legacy(c, d)
    c["version"] += 1
    store.save(c)
    return store.view(c)


@bp.post("/api/<cid>/export/<kind>")
def export(cid, kind):
    c = store.load(cid)
    store.check_version(c)
    if kind not in ["evidence", "complaint"]:
        abort(404)
    p = store.get_pack(c)
    active_export_docs = [d for d in c["docs"] if not d.get("ignored")]
    active_doc_ids = {d["id"] for d in active_export_docs}
    active_case_view = dict(
        c,
        docs=active_export_docs,
        records=[r for r in (c.get("records") or []) if r.get("doc_id") in active_doc_ids],
    )
    graph = skeleton.summarize(active_case_view, p)
    facts_map = {f["id"]: f for f in graph["facts"]}
    reasons = skeleton.check_export_allowed(kind, facts_map, graph["sections"], graph["exceptions"])
    if kind == "complaint" and reasons:
        raise ValueError("、".join(reasons))

    data = dict(graph["calc"])
    data.update(
        version=c["version"],
        delivery="；".join(d["note"] for d in active_export_docs if d["kind"] == "送货单" and d["note"])
        or "签收情况待核实",
        docs=[{**d, "amount": f"{Decimal(d['amount']):,.2f}" if d["amount"] else ""} for d in active_export_docs],
        purposes={k: v["证明目的"] for k, v in p["材料类型"].items()},
        demo=c["demo"],
    )
    content = render_docx(kind, data)
    c["exports"][kind] = {
        "version": c["version"],
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "sections": {
            s["id"]: {
                "title": s["title"],
                "deps": s["deps"],
                "dep_fingerprints": s["dep_fingerprints"],
                "dep_snapshots": s["dep_snapshots"],
                "fingerprint": s["fingerprint"],
            }
            for s in graph["sections"][kind]
        },
    }
    store.save(c)
    return send_file(BytesIO(content), download_name=kind + ".docx", as_attachment=True)
