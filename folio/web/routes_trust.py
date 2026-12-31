"""WP1–WP3 信任底盘路由：三受众只读快照、五层覆盖账本、防重台账与争点核验表。"""

from flask import Blueprint, request

from folio.core import store
from folio.deliverables import drafts
from folio.trust import coverage, ledger, snapshot

bp = Blueprint("trust_routes", __name__)


@bp.get("/api/<cid>/snapshot")
def get_case_snapshot(cid):
    audience = (request.args.get("audience") or "internal").strip()
    if audience not in snapshot.AUDIENCES:
        return {"error": f"不支持的受众参数: {audience}"}, 400
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        return snapshot.resolve_case_snapshot(c, audience=audience, case_dir=store.ROOT / cid)


@bp.get("/api/<cid>/coverage")
def get_case_coverage(cid):
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        return coverage.build_coverage_ledger(c, case_dir=store.ROOT / cid)


@bp.post("/api/<cid>/coverage")
def update_case_coverage(cid):
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        store.check_version(c)
        body = request.get_json(silent=True) or {}
        return coverage.apply_coverage_action(c, body, case_dir=store.ROOT / cid)


@bp.get("/api/<cid>/ledger")
def get_case_ledger(cid):
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        return ledger.build_ledger(c, case_dir=store.ROOT / cid)


@bp.post("/api/<cid>/ledger")
def update_case_ledger(cid):
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        store.check_version(c)
        body = request.get_json(silent=True) or {}
        return ledger.apply_ledger_op(c, body, case_dir=store.ROOT / cid)


@bp.get("/api/<cid>/issues")
def get_case_issues(cid):
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        return drafts.build_issue_table(c, case_dir=store.ROOT / cid)
