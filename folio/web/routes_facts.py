"""模式 A 全案事实、OCR 数据包、律师裁决与三格式事实交付路由。"""

from flask import Blueprint, abort, request

from folio.ai import llm_bridge
from folio.cli import facts_cli
from folio.core import config as core
from folio.core import store
from folio.facts import case_facts, decisions
from folio.facts import exporter as facts_export
from folio.trust import scope_guard, snapshot
from folio.web.helpers import send_tracked_export

bp = Blueprint("facts_routes", __name__)


@bp.get("/api/<cid>/packet")
def export_packet(cid):
    c = store.load(cid, locate=False)
    if request.args.get("incremental") == "1" and c.get("case_facts"):
        return case_facts.export_incremental_packet(c, c["case_facts"])
    return case_facts.export_ocr_packet(c)


@bp.post("/api/<cid>/facts/preview")
def preview_outbound_facts(cid):
    c = store.load(cid, locate=False)
    body = request.get_json(silent=True) or {}
    return scope_guard.build_outbound_preview(
        c,
        service=str(body.get("base_url") or ""),
        model=str(body.get("model") or ""),
        incremental=bool(body.get("incremental")),
        desensitized=bool(body.get("desensitized")),
    )


@bp.post("/api/<cid>/facts")
def import_or_run_facts(cid):
    c = store.load(cid, locate=False)
    store.check_version(c)
    body = request.get_json(silent=True) or {}
    create_copy = bool(body.get("create_copy", True))
    label = store.clean(body.get("label", ""))[:20] or "模式A精读"
    mode = body.get("mode") or "import"
    if mode == "api":
        bundle, report = llm_bridge.run_external_facts(
            c,
            base_url=str(body.get("base_url") or ""),
            model=str(body.get("model") or ""),
            api_key=str(body.get("api_key") or ""),
            incremental=bool(body.get("incremental")),
        )
        out_case, bundle, report = facts_cli.apply_facts_to_case(
            store.ROOT,
            cid,
            bundle,
            engine=bundle["engine"],
            create_copy=create_copy,
            label=label,
            preverified=True,
            expected_version=None if create_copy else c["version"],
        )
    elif mode == "incremental":
        if not c.get("case_facts"):
            raise ValueError("当前案卷尚无已有全案事实表，请先执行全量精读")
        delta = body.get("delta") or body.get("facts")
        if isinstance(delta, str):
            delta = llm_bridge._extract_json_obj(delta)
        bundle, report = case_facts.merge_incremental(c, c["case_facts"], delta)
        out_case, bundle, report = facts_cli.apply_facts_to_case(
            store.ROOT,
            cid,
            bundle,
            engine=bundle.get("engine", "agent"),
            create_copy=create_copy,
            label=label or "增量精读",
            preverified=True,
            expected_version=None if create_copy else c["version"],
        )
    else:
        raw_facts = body.get("facts")
        if isinstance(raw_facts, str):
            raw_facts = llm_bridge._extract_json_obj(raw_facts)
        if not isinstance(raw_facts, dict):
            raise ValueError("请提供合法的通用事实 JSON 对象")
        engine = store.clean(body.get("engine", "agent"))[:32] or "agent"
        out_case, bundle, report = facts_cli.apply_facts_to_case(
            store.ROOT,
            cid,
            raw_facts,
            engine=engine,
            create_copy=create_copy,
            label=label,
            expected_version=None if create_copy else c["version"],
        )
    return {**store.view(out_case), "verify_report": report}


@bp.get("/api/<cid>/facts/export/<fmt>")
def export_case_facts(cid, fmt):
    if fmt not in ("docx", "html", "md"):
        abort(404)
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        base = snapshot.build_shared_base(c, case_dir=store.ROOT / cid)
        fp = facts_export.facts_fingerprint(
            c, _model=base["dm"], _doc_revs=base["doc_revs"], _ledger_fp=base["led"]["fingerprint"]
        )
        spec = {
            "docx": (facts_export.export_docx, "事实交付稿", core.DOCX_MIME),
            "html": (facts_export.export_html, "离线案件看板", core.HTML_MIME),
            "md": (facts_export.export_md, "事实经过", core.MD_MIME),
        }
        fn, label, mime = spec[fmt]
        return send_tracked_export(
            cid, c, fn(c, _base=base), kind="facts", fmt=fmt, label=label, mimetype=mime, base=base, fp=fp
        )


@bp.post("/api/<cid>/decision")
def save_decision(cid):
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        store.check_version(c)
        body = request.get_json(silent=True) or {}
        decisions.apply_decision(c, body)
        c["version"] += 1
        store.save(c)
        return store.view(c)
