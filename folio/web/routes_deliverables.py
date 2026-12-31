"""WP4 统一交付与文书初稿导出路由。"""

from datetime import datetime
from flask import Blueprint, abort, request

from folio.core import config as core
from folio.core import store
from folio.deliverables import deliverables, drafts
from folio.trust import snapshot
from folio.web.helpers import send_tracked_export

bp = Blueprint("deliverables_routes", __name__)


@bp.get("/api/<cid>/draft/export/docx")
def export_sales_draft(cid):
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        drafts.assert_sales_draft_allowed(c)
        case_dir = store.ROOT / cid
        base = snapshot.build_shared_base(c, case_dir=case_dir)
        ext = snapshot.resolve_case_snapshot(c, audience="external", _base=base, case_dir=case_dir)
        data = drafts.export_sales_draft_docx(c, case_dir=case_dir, _base=base)
        fp = drafts.draft_fingerprint(c, case_dir=case_dir, _base=base)
        label = "起诉状初稿_待核草稿" if ext["pending_gate"]["has_pending_blockers"] else "起诉状初稿"
        return send_tracked_export(
            cid, c, data, kind="draft", fmt="docx", label=label, mimetype=core.DOCX_MIME, base=base, fp=fp
        )


@bp.post("/api/<cid>/deliverables")
def update_deliverables(cid):
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        store.check_version(c)
        body = request.get_json(silent=True) or {}
        deliverables.apply_deliverable_op(c, body)
        c["updated_at"] = datetime.now().strftime("%m-%d %H:%M")
        c["version"] += 1
        store.save(c)
        return store.view(c)


@bp.get("/api/<cid>/deliverables/export/<kind>")
def export_deliverable(cid, kind):
    spec = {
        "evidence": (deliverables.export_evidence_docx, "证据目录"),
        "internal": (deliverables.export_internal_docx, "内部核验底稿与补证清单"),
        "client_checklist": (deliverables.export_client_checklist_docx, "委托人补证核实清单"),
    }
    if kind not in spec:
        abort(404)
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        base = snapshot.build_shared_base(c, case_dir=store.ROOT / cid)
        fn, label = spec[kind]
        if kind == "evidence":
            ext = snapshot.resolve_case_snapshot(c, audience="external", _base=base, case_dir=store.ROOT / cid)
            if ext["pending_gate"]["has_pending_blockers"]:
                label = "证据目录_待核草稿"
        fp = deliverables.deliverable_fingerprint(c, kind, _base=base)
        return send_tracked_export(
            cid, c, fn(c, _base=base), kind=kind, fmt="docx", label=label, mimetype=core.DOCX_MIME, base=base, fp=fp
        )
