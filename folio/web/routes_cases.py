"""案卷生命周期、文件导入、后台任务及原件/页图访问路由。"""

from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import time
import uuid
from flask import Blueprint, abort, current_app, request, send_file

from folio.classic import pack as pack_mod
from folio.core import jobs, store
from folio.core.config import PROJECT_ROOT
from folio.reading import reading
from folio.web.helpers import run_ingest_pipeline

bp = Blueprint("cases", __name__)


@bp.get("/")
def home():
    return current_app.send_static_file("index.html")


@bp.get("/classic")
def classic():
    return current_app.send_static_file("classic.html")


@bp.get("/api/jobs")
def list_jobs_endpoint():
    return jobs.list_jobs()


@bp.get("/api/jobs/<jid>")
def get_job_endpoint(jid):
    if not re.fullmatch("[0-9a-f]{12}", jid):
        abort(404)
    j = jobs.get_job(jid)
    if not j:
        abort(404)
    return j


@bp.get("/api/list")
def cases():
    out = []
    for p in sorted(store.ROOT.glob("*/case.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        c = store.load(p.parent.name, locate=False)
        active = [d for d in c["docs"] if not d.get("ignored")]
        updated = str(c.get("updated_at") or "").strip()
        created = str(c.get("created") or "").strip()

        def _doc_full_done(d):
            return bool(d.get("checked")) and all(i.get("status") == "confirmed" for i in (d.get("items") or []))

        next_doc = next((d for d in active if not _doc_full_done(d)), active[0] if active else None)
        pending_items = sum(
            sum(1 for i in (d.get("items") or []) if i.get("verify") or i.get("status") == "doubtful" or i.get("recheck"))
            for d in active
        )
        # 统计补证三态（待补 / 已收到 / 已核实）
        gap_checks = c.get("gap_checks") if isinstance(c.get("gap_checks"), dict) else {}
        custom_gaps = c.get("custom_gaps") if isinstance(c.get("custom_gaps"), list) else []
        supp_pending = 0
        supp_received = 0
        supp_verified = 0
        counted_keys = set()
        for cg in custom_gaps:
            if not isinstance(cg, dict) or not cg.get("key"):
                continue
            k = cg["key"]
            counted_keys.add(k)
            st_obj = gap_checks.get(k) if isinstance(gap_checks.get(k), dict) else {}
            st = st_obj.get("status") or ("verified" if st_obj.get("done") else "pending")
            if st == "verified":
                supp_verified += 1
            elif st == "received":
                supp_received += 1
            else:
                supp_pending += 1
        for k, st_obj in gap_checks.items():
            if k in counted_keys or not isinstance(st_obj, dict):
                continue
            st = st_obj.get("status") or ("verified" if st_obj.get("done") else "pending")
            if st == "verified":
                supp_verified += 1
            elif st == "received":
                supp_received += 1
            else:
                supp_pending += 1

        out.append(
            dict(
                id=c["id"],
                name=reading.name(c),
                count=len(active),
                total_count=len(c["docs"]),
                ignored=len(c["docs"]) - len(active),
                checked=sum(_doc_full_done(d) for d in active),
                pending_items=pending_items,
                supplements=dict(pending=supp_pending, received=supp_received, verified=supp_verified),
                next_doc_id=next_doc["id"] if next_doc else "",
                next_doc_title=(next_doc.get("title") or next_doc["id"]) if next_doc else "",
                version=c["version"],
                demo=c["demo"],
                time=updated or created,
                updated_at=updated,
                created=created,
            )
        )
    return out


@bp.get("/api/<cid>")
def get(cid):
    return store.view(store.load(cid))


@bp.post("/api/<cid>/delete")
def delete_case(cid):
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        store.check_version(c)
        target = (store.ROOT / cid).resolve()
        if target.parent != store.ROOT.resolve() or not target.is_dir():
            abort(404)
        jobs.purge_case(cid)
        shutil.rmtree(target)
        return {"deleted": cid}


def _staging_root():
    d = store.ROOT / "_staging"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cleanup_stale_staging(max_age_sec=7200):
    root = _staging_root()
    now = time.time()
    for p in root.iterdir():
        if not p.is_dir():
            continue
        try:
            if now - p.stat().st_mtime > max_age_sec:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


def _prepare_import_case(form):
    cid = form.get("id")
    mode = form.get("mode")
    expected_version = None
    if cid:
        c = store.load(cid)
        store.check_version(c)
        expected_version = c["version"]
        if c["demo"] != (mode == "extra"):
            raise ValueError("模拟案与自选材料请分开导入")
    else:
        cid = uuid.uuid4().hex
        is_demo = mode == "demo"
        req_cause = store.clean(form.get("cause", ""))[:80]
        req_role = store.clean(form.get("party_role", ""))[:40]
        req_confirmed = form.get("cause_confirmed")
        now_str = datetime.now().strftime("%m-%d %H:%M")
        c = dict(
            id=cid,
            pack=pack_mod.DEFAULT,
            demo=is_demo,
            cause=req_cause or ("买卖合同纠纷" if is_demo else ""),
            party_role=req_role or ("卖方代理" if is_demo else ""),
            cause_confirmed=True if (is_demo or req_confirmed == "1") else False,
            sources=[],
            docs=[],
            name=store.clean(form.get("name", "")),
            brief=reading.bounded(form.get("brief", ""), 5000, True),
            records=[],
            confirmations=[],
            custom_facts=[],
            version=0,
            created=now_str,
            updated_at=now_str,
            exports={},
            history=[],
        )
    return cid, c, mode, expected_version


@bp.post("/api/import/stage")
def stage_import_batch():
    """大案卷自动分批暂存接口：将单批文件写入临时暂存目录，供 commit 合并为一次统一识别与梳理任务。"""
    _cleanup_stale_staging()
    upload_id = str(request.form.get("upload_id") or "").strip()
    if upload_id:
        if not re.fullmatch("[0-9a-f]{32}", upload_id):
            abort(400)
    else:
        upload_id = uuid.uuid4().hex
    stage_dir = (_staging_root() / upload_id).resolve()
    if stage_dir.parent != _staging_root().resolve():
        abort(400)
    stage_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = stage_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = {"files": [], "keep": []}

    incoming = request.files.getlist("files")
    if not incoming:
        raise ValueError("本批未包含任何文件")
    for f in incoming:
        orig_name = Path(f.filename or "file").name
        idx = len(manifest["files"])
        saved_name = f"{idx:04d}_{uuid.uuid4().hex[:8]}"
        (stage_dir / saved_name).write_bytes(f.read())
        manifest["files"].append({"name": orig_name, "saved": saved_name})
    for k in request.form.getlist("keep"):
        if k and k not in manifest["keep"]:
            manifest["keep"].append(k)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return {"upload_id": upload_id, "batch_files": len(incoming), "total_files": len(manifest["files"])}


@bp.post("/api/import/commit")
def commit_staged_import():
    """提交分批暂存的全部文件，发起一次统一的后台 OCR 与本地梳理任务。"""
    upload_id = str(request.form.get("upload_id") or "").strip()
    if not re.fullmatch("[0-9a-f]{32}", upload_id):
        raise ValueError("无效的上传批次标识")
    stage_dir = (_staging_root() / upload_id).resolve()
    manifest_path = stage_dir / "manifest.json"
    if stage_dir.parent != _staging_root().resolve() or not manifest_path.exists():
        raise ValueError("上传暂存已过期，请重新选择材料")

    cid, c, mode, expected_version = _prepare_import_case(request.form)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = []
    for entry in manifest.get("files") or []:
        fp = stage_dir / entry["saved"]
        if fp.exists():
            files.append((entry["name"], fp.read_bytes()))
    shutil.rmtree(stage_dir, ignore_errors=True)
    if not files:
        raise ValueError("请选择材料")

    keep = set(manifest.get("keep") or []) | set(request.form.getlist("keep"))
    link_gap_key = store.clean(request.form.get("link_gap_key", ""))[:64]
    use_ai = request.form.get("smart") == "1"
    run_async = request.args.get("async") == "1" or request.form.get("async") == "1"
    root_snapshot = store.ROOT
    if run_async:
        title = f"{'补充材料' if expected_version is not None else '导入新建案卷'}（{len(files)} 个文件）"

        def _work(report):
            out_c, errs, old_len = run_ingest_pipeline(
                root_snapshot, cid, c, files, keep, use_ai, expected_version, report, link_gap_key=link_gap_key
            )
            return dict(cid=out_c["id"], doc_index=old_len, errors=errs, display_name=reading.name(out_c), link_gap_key=link_gap_key)

        return jobs.submit("import", title, _work, cid=cid), 202

    out_c, errors, _ = run_ingest_pipeline(
        root_snapshot, cid, c, files, keep, use_ai, expected_version, link_gap_key=link_gap_key
    )
    return {**store.view(out_c), "errors": errors}


@bp.post("/api/import")
def ingest():
    cid, c, mode, expected_version = _prepare_import_case(request.form)
    if mode in ("demo", "extra"):
        files = [
            (fp.name, fp.read_bytes())
            for fp in sorted((PROJECT_ROOT / "samples").glob("*.pdf"))
            if fp.name.startswith("05") == (mode == "extra")
        ]
    else:
        files = [(Path(f.filename).name, f.read()) for f in request.files.getlist("files")]
    if not files:
        raise ValueError("请选择材料")
    keep = set(request.form.getlist("keep"))
    link_gap_key = store.clean(request.form.get("link_gap_key", ""))[:64]
    use_ai = request.form.get("smart") == "1"
    run_async = request.args.get("async") == "1" or request.form.get("async") == "1"
    root_snapshot = store.ROOT
    if run_async:
        title = f"{'补充材料' if expected_version is not None else '导入新建案卷'}（{len(files)} 个文件）"

        def _work(report):
            out_c, errs, old_len = run_ingest_pipeline(
                root_snapshot, cid, c, files, keep, use_ai, expected_version, report, link_gap_key=link_gap_key
            )
            return dict(cid=out_c["id"], doc_index=old_len, errors=errs, display_name=reading.name(out_c), link_gap_key=link_gap_key)

        return jobs.submit("import", title, _work, cid=cid), 202

    out_c, errors, _ = run_ingest_pipeline(
        root_snapshot, cid, c, files, keep, use_ai, expected_version, link_gap_key=link_gap_key
    )
    return {**store.view(out_c), "errors": errors}


@bp.get("/api/<cid>/page/<eid>/<int:n>")
def page(cid, eid, n):
    if not re.fullmatch("E[0-9]+", eid):
        abort(404)
    c = store.load(cid)
    doc = reading.get(c["docs"], eid)
    if not 0 <= n < doc["pages"]:
        abort(404)
    sid, page_no = doc["refs"][n]
    path = store.ROOT / cid / sid / f"{page_no}.png"
    if not path.exists():
        abort(404)
    return send_file(path)


@bp.get("/api/<cid>/original/<sid>")
def original(cid, sid):
    src = reading.get(store.load(cid)["sources"], sid)
    path = next((store.ROOT / cid / sid).glob("source.*"), None)
    if not path:
        abort(404)
    return send_file(path, as_attachment=True, download_name=src["filename"])
