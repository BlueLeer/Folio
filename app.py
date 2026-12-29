from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, request, send_file, abort
from ingest import BASE, scan
from decimal import Decimal
from pathlib import Path
from io import BytesIO
from datetime import date, datetime
import hashlib, os, uuid, json, re, tempfile, threading
import core
import pack as pack_mod
import skeleton
import reading
import evidence
import case_facts
import chat_summary
import coverage
import cross_audit
import decisions
import deliverables
import drafts
import facts_cli
import facts_export
import jobs
import ledger
import llm_bridge
import reorganize
import snapshot
import shutil

os.umask(0o077)
ROOT = Path(os.getenv("CASE_DATA", BASE / "data"))
ROOT.mkdir(exist_ok=True)
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 60 * 1024**2
PORT = int(os.getenv("CASE_PORT", "5178"))
_LOCKS_GUARD = threading.Lock()
_CASE_LOCKS = {}


def _case_lock(cid):
    with _LOCKS_GUARD:
        lk = _CASE_LOCKS.get(cid)
        if lk is None:
            lk = threading.RLock()
            _CASE_LOCKS[cid] = lk
        return lk


@app.before_request
def local():
    if request.host not in [f"127.0.0.1:{PORT}", f"localhost:{PORT}", "localhost"]:
        abort(403)
    if request.method == "POST" and (
        request.headers.get("X-Case") != "local"
        or request.headers.get("Origin", request.host_url.rstrip("/")) != request.host_url.rstrip("/")
    ):
        abort(403)


@app.after_request
def no_cache(r):
    r.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'",
        }
    )
    return r


@app.errorhandler(413)
def big(e):
    return {"error": "一次最多上传 60 MB"}, 413


@app.errorhandler(ValueError)
def bad(e):
    return {"error": str(e)}, 400


@app.get("/")
def home():
    return app.send_static_file("index.html")


@app.get("/classic")
def classic():
    return app.send_static_file("classic.html")


def get_pack(c=None):
    name = (c or {}).get("pack") or pack_mod.DEFAULT
    return pack_mod.load(name)


def load(cid, locate=True):
    if not re.fullmatch("[0-9a-f]{32}", cid) or not (ROOT / cid / "case.json").exists():
        abort(404)
    c = json.loads((ROOT / cid / "case.json").read_text(encoding="utf-8"))
    return reading.prepare(skeleton.migrate(c, get_pack(c)), ROOT / cid if locate else None)


def save(c):
    p = ROOT / c["id"] / "case.json"
    t = p.with_suffix(".tmp")
    t.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    t.replace(p)


def check(c):
    if request.headers.get("X-Version") != str(c["version"]):
        raise ValueError("案件有新版本，请刷新后重试")


def clean(x):
    return re.sub("[\x00-\x1f]", "", str(x)).strip()[:180]


def validate_amount(raw):
    m = raw.replace(",", "").replace("，", "")
    if not re.fullmatch(r"(\d{1,12}(\.\d{1,2})?)?", m):
        raise ValueError("请填写正确金额，最多两位小数")
    return m


def summary(c):
    """兼容旧调用：返回 calc 摘要字典。"""
    return skeleton.summarize(c, get_pack(c))["calc"]


def view(c):
    p = get_pack(c)
    graph = skeleton.summarize(c, p)
    case_dir = ROOT / c["id"]
    base = snapshot.build_shared_base(c, case_dir=case_dir)
    ev_list = base["ev"]
    int_brief = base["ib"]
    ev_st = facts_export.export_status(
        case_dir, c, kind="evidence", cur_fp=deliverables.deliverable_fingerprint(c, "evidence", _base=base)
    )
    int_st = facts_export.export_status(
        case_dir, c, kind="internal", cur_fp=deliverables.deliverable_fingerprint(c, "internal", _base=base)
    )
    cli_st = facts_export.export_status(
        case_dir, c, kind="client_checklist", cur_fp=deliverables.deliverable_fingerprint(c, "client_checklist", _base=base)
    )
    draft_st = facts_export.export_status(
        case_dir, c, kind="draft", cur_fp=drafts.draft_fingerprint(c, case_dir=case_dir, _base=base)
    )
    facts_st = facts_export.export_status(
        case_dir,
        c,
        kind="facts",
        cur_fp=facts_export.facts_fingerprint(c, _model=base["dm"], _doc_revs=base["doc_revs"], _ledger_fp=base["led"]["fingerprint"]),
    )
    return {
        **c,
        **graph,
        "checks": base["audits"],
        "decision_view": base["dv"],
        "facts_delivery": base["dm"],
        "coverage": base["cov"],
        "ledger": base["led"],
        "facts_export_status": facts_st,
        "snapshot_revision": base["revision"],
        "deliverables": {
            "evidence": ev_list,
            "internal": int_brief,
            "client_checklist": snapshot.resolve_case_snapshot(c, audience="client_checklist", _base=base),
            "export_status": {
                "evidence": ev_st,
                "internal": int_st,
                "client_checklist": cli_st,
                "draft": draft_st,
                "facts": facts_st,
                "any_stale": bool(ev_st["is_stale"] or int_st["is_stale"] or cli_st["is_stale"] or draft_st["is_stale"]),
            },
        },
        "display_name": reading.name(c),
        "groups": reading.GROUPS,
    }


@app.get("/api/jobs")
def list_jobs_endpoint():
    return jobs.list_jobs()


@app.get("/api/jobs/<jid>")
def get_job_endpoint(jid):
    if not re.fullmatch("[0-9a-f]{12}", jid):
        abort(404)
    j = jobs.get_job(jid)
    if not j:
        abort(404)
    return j


@app.get("/api/list")
def cases():
    out = []
    for p in sorted(ROOT.glob("*/case.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        c = load(p.parent.name, locate=False)
        out.append(
            dict(
                id=c["id"],
                name=reading.name(c),
                count=len(c["docs"]),
                checked=sum(
                    d["checked"] and all(i["status"] == "confirmed" for i in d["items"])
                    for d in c["docs"]
                ),
                version=c["version"],
                demo=c["demo"],
                time=c["created"],
            )
        )
    return out


@app.get("/api/<cid>")
def get(cid):
    return view(load(cid))


@app.post("/api/<cid>/delete")
def delete_case(cid):
    c = load(cid, locate=False)
    check(c)
    target = (ROOT / cid).resolve()
    if target.parent != ROOT.resolve() or not target.is_dir():
        abort(404)
    shutil.rmtree(target)
    return {"deleted": cid}


def _import_workers():
    try:
        return max(1, min(8, int(os.getenv("FOLIO_IMPORT_WORKERS", "4"))))
    except ValueError:
        return 4


def _run_ingest_pipeline(root, cid, base_case, files, keep, use_ai, expected_version, report=None):
    def _rep(pct, stage):
        if report:
            report(pct, stage)

    p = get_pack(base_case)
    folder = root / cid
    folder.mkdir(exist_ok=True)
    existing_shas = {s["sha"] for s in base_case["sources"]}

    # 1) 按上传原始顺序先做确定性去重与类型校验，保证同批次重复文件判定与串行完全一致
    err_by_idx = {}
    work_items = []
    for idx, (name, content) in enumerate(files):
        sha = hashlib.sha256(content).hexdigest()
        if sha not in keep and sha in existing_shas:
            err_by_idx[idx] = name + " 已跳过重复文件"
            continue
        suffix = Path(name).suffix.lower()
        if suffix not in (".pdf", ".png", ".jpg", ".jpeg", ".docx"):
            err_by_idx[idx] = name + " 文件类型暂不支持"
            continue
        existing_shas.add(sha)
        work_items.append((idx, name, content, sha, suffix, "F" + uuid.uuid4().hex))

    # 2) 多文件并发执行 PDF 渲染与 Apple Vision OCR（默认 4 并发），按原索引保序汇合
    scanned_by_idx = {}
    workers = min(_import_workers(), max(1, len(work_items)))
    done_cnt = 0
    prog_lock = threading.Lock()

    def _scan_one(item):
        idx, name, content, sha, suffix, sid = item
        try:
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                dest = Path(tmp)
                src = dest / ("source" + suffix)
                src.write_bytes(content)
                page_records, _, pages = scan(src, dest)
                source = dict(
                    id=sid,
                    filename=clean(name),
                    pages=len(pages),
                    sha=sha,
                    page_records=page_records,
                )
                dest.rename(folder / sid)
                return idx, (source, pages), None
        except ValueError as e:
            return idx, None, name + " " + str(e)
        except Exception:
            return idx, None, name + " 无法读取，请检查是否加密、损坏或超过 80 页"

    if work_items:
        _rep(5, f"正在并发识别材料 (0/{len(work_items)}，{workers} 线程)…")
        if workers <= 1 or len(work_items) <= 1:
            for it in work_items:
                idx, res, err = _scan_one(it)
                done_cnt += 1
                _rep(int(5 + 50 * done_cnt / len(work_items)), f"正在识别材料 ({done_cnt}/{len(work_items)})：{it[1][:24]}")
                if err:
                    err_by_idx[idx] = err
                else:
                    scanned_by_idx[idx] = res
        else:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="folio-ocr") as pool:
                futs = {pool.submit(_scan_one, it): it for it in work_items}
                for fut in as_completed(futs):
                    it = futs[fut]
                    idx, res, err = fut.result()
                    with prog_lock:
                        done_cnt += 1
                        cur_done = done_cnt
                    _rep(
                        int(5 + 50 * cur_done / len(work_items)),
                        f"正在并发识别材料 ({cur_done}/{len(work_items)}，{workers} 线程)：{it[1][:20]}",
                    )
                    if err:
                        err_by_idx[idx] = err
                    else:
                        scanned_by_idx[idx] = res

    scanned = [scanned_by_idx[i] for i in sorted(scanned_by_idx)]
    errors = [err_by_idx[i] for i in sorted(err_by_idx)]

    with _case_lock(cid):
        # 补充导入时重读最新案卷并核对版本，避免覆盖后台识别期间用户的人工修订
        if expected_version is not None:
            c = json.loads((root / cid / "case.json").read_text(encoding="utf-8"))
            c = reading.prepare(skeleton.migrate(c, get_pack(c)), root / cid)
            if str(c["version"]) != str(expected_version):
                raise ValueError("导入期间案卷已被修改，请刷新后重试")
        else:
            c = base_case

        before = len(c["docs"])
        for source, _ in scanned:
            c["sources"].append(source)
        _rep(60, "正在整理目录与版面识别…")
        for parts in reading.arrange(scanned):
            reading.build(c, parts, p)
        added = c["docs"][before:]
        evidence.prepare(c, added, folder)
        for d in added:
            if not d.get("profile"):
                cross_audit.enrich_multipage_doc(d)
        cross_audit.detect_photo_contract_groups(c)
        _rep(78, "正在提取重点与梳理对话…" if use_ai else "正在提取规则重点…")
        reading.rank(c, added, use_ai)
        cues = cross_audit.build_structured_cues(c, use_ai=False)
        if any(d.get("profile") == "chat" for d in c["docs"]):
            c["chat_claims"] = chat_summary.summarize(c, use_ai=use_ai, cues=cues)
            chat_summary.sync_chat_keys(c)
        if len(c["docs"]) == before:
            raise ValueError(" / ".join(errors) or "未成功导入任何材料")
        c["version"] += 1
        _rep(95, "正在保存案卷…")
        pth = root / c["id"] / "case.json"
        tmp = pth.with_suffix(".tmp")
        tmp.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        tmp.replace(pth)
        return c, errors, before


@app.post("/api/import")
def ingest():
    cid = request.form.get("id")
    mode = request.form.get("mode")
    expected_version = None
    if cid:
        c = load(cid)
        check(c)
        expected_version = c["version"]
        if c["demo"] != (mode == "extra"):
            raise ValueError("模拟案与自选材料请分开导入")
    else:
        cid = uuid.uuid4().hex
        c = dict(
            id=cid,
            pack=pack_mod.DEFAULT,
            demo=mode == "demo",
            sources=[],
            docs=[],
            name=clean(request.form.get("name", "")),
            brief=reading.bounded(request.form.get("brief", ""), 5000, True),
            records=[],
            confirmations=[],
            custom_facts=[],
            version=0,
            created=datetime.now().strftime("%m-%d %H:%M"),
            exports={},
            history=[],
        )
    if mode in ("demo", "extra"):
        files = [
            (fp.name, fp.read_bytes())
            for fp in sorted((BASE / "samples").glob("*.pdf"))
            if fp.name.startswith("05") == (mode == "extra")
        ]
    else:
        files = [(Path(f.filename).name, f.read()) for f in request.files.getlist("files")]
    if not files:
        raise ValueError("请选择材料")
    keep = set(request.form.getlist("keep"))
    use_ai = request.form.get("smart") == "1"
    run_async = request.args.get("async") == "1" or request.form.get("async") == "1"
    root_snapshot = ROOT
    if run_async:
        title = f"{'补充材料' if expected_version is not None else '导入新建案卷'}（{len(files)} 个文件）"

        def _work(report):
            out_c, errs, old_len = _run_ingest_pipeline(
                root_snapshot, cid, c, files, keep, use_ai, expected_version, report
            )
            return dict(cid=out_c["id"], doc_index=old_len, errors=errs, display_name=reading.name(out_c))

        return jobs.submit("import", title, _work, cid=cid), 202

    out_c, errors, _ = _run_ingest_pipeline(root_snapshot, cid, c, files, keep, use_ai, expected_version)
    return {**view(out_c), "errors": errors}


@app.get("/api/<cid>/packet")
def export_packet(cid):
    c = load(cid, locate=False)
    if request.args.get("incremental") == "1" and c.get("case_facts"):
        return case_facts.export_incremental_packet(c, c["case_facts"])
    return case_facts.export_ocr_packet(c)


@app.post("/api/<cid>/facts")
def import_or_run_facts(cid):
    c = load(cid, locate=False)
    check(c)
    body = request.get_json(silent=True) or {}
    create_copy = bool(body.get("create_copy", True))
    label = clean(body.get("label", ""))[:20] or "模式A精读"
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
            ROOT,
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
            ROOT,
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
        engine = clean(body.get("engine", "agent"))[:32] or "agent"
        out_case, bundle, report = facts_cli.apply_facts_to_case(
            ROOT,
            cid,
            raw_facts,
            engine=engine,
            create_copy=create_copy,
            label=label,
            expected_version=None if create_copy else c["version"],
        )
    return {**view(out_case), "verify_report": report}


@app.get("/api/<cid>/snapshot")
def get_case_snapshot(cid):
    audience = (request.args.get("audience") or "internal").strip()
    if audience not in snapshot.AUDIENCES:
        return {"error": f"不支持的受众参数: {audience}"}, 400
    with _case_lock(cid):
        c = load(cid, locate=False)
        return snapshot.resolve_case_snapshot(c, audience=audience, case_dir=ROOT / cid)


@app.get("/api/<cid>/coverage")
def get_case_coverage(cid):
    with _case_lock(cid):
        c = load(cid, locate=False)
        return coverage.build_coverage_ledger(c, case_dir=ROOT / cid)


@app.post("/api/<cid>/coverage")
def update_case_coverage(cid):
    with _case_lock(cid):
        c = load(cid, locate=False)
        check(c)
        body = request.get_json(silent=True) or {}
        return coverage.apply_coverage_action(c, body, case_dir=ROOT / cid)


@app.get("/api/<cid>/ledger")
def get_case_ledger(cid):
    with _case_lock(cid):
        c = load(cid, locate=False)
        return ledger.build_ledger(c, case_dir=ROOT / cid)


@app.post("/api/<cid>/ledger")
def update_case_ledger(cid):
    with _case_lock(cid):
        c = load(cid, locate=False)
        check(c)
        body = request.get_json(silent=True) or {}
        return ledger.apply_ledger_op(c, body, case_dir=ROOT / cid)


@app.get("/api/<cid>/issues")
def get_case_issues(cid):
    with _case_lock(cid):
        c = load(cid, locate=False)
        return drafts.build_issue_table(c, case_dir=ROOT / cid)


def _send_tracked_export(cid, c, payload, *, kind, fmt, label, mimetype, base, fp):
    """统一封装对外/内部导出：记录侧车 exports.json（绝不改 case.json）并附带版本、指纹与快照修订头。"""
    stem = core.safe_export_stem(reading.name(c), cid)
    ver_tag = f"v{c.get('version', 1)}"
    fname = f"{stem}_{label}_{ver_tag}.{fmt}"
    raw = payload if isinstance(payload, (bytes, bytearray)) else str(payload).encode("utf-8")
    rec = facts_export.record_export(ROOT / cid, c, fmt, fname, kind=kind, fp=fp)
    resp = send_file(BytesIO(raw), mimetype=mimetype, download_name=fname, as_attachment=True)
    resp.headers["X-Export-Version"] = ver_tag
    resp.headers["X-Export-Fingerprint"] = rec["facts_fp"]
    resp.headers["X-Snapshot-Revision"] = base["revision"]
    return resp


@app.get("/api/<cid>/draft/export/docx")
def export_sales_draft(cid):
    with _case_lock(cid):
        c = load(cid, locate=False)
        case_dir = ROOT / cid
        base = snapshot.build_shared_base(c, case_dir=case_dir)
        data = drafts.export_sales_draft_docx(c, case_dir=case_dir, _base=base)
        fp = drafts.draft_fingerprint(c, case_dir=case_dir, _base=base)
        return _send_tracked_export(
            cid, c, data, kind="draft", fmt="docx", label="起诉状初稿", mimetype=core.DOCX_MIME, base=base, fp=fp
        )


@app.get("/api/<cid>/facts/export/<fmt>")
def export_case_facts(cid, fmt):
    if fmt not in ("docx", "html", "md"):
        abort(404)
    with _case_lock(cid):
        c = load(cid, locate=False)
        base = snapshot.build_shared_base(c, case_dir=ROOT / cid)
        fp = facts_export.facts_fingerprint(
            c, _model=base["dm"], _doc_revs=base["doc_revs"], _ledger_fp=base["led"]["fingerprint"]
        )
        spec = {
            "docx": (facts_export.export_docx, "事实交付稿", core.DOCX_MIME),
            "html": (facts_export.export_html, "离线案件看板", core.HTML_MIME),
            "md": (facts_export.export_md, "事实经过", core.MD_MIME),
        }
        fn, label, mime = spec[fmt]
        return _send_tracked_export(
            cid, c, fn(c, _base=base), kind="facts", fmt=fmt, label=label, mimetype=mime, base=base, fp=fp
        )


@app.post("/api/<cid>/deliverables")
def update_deliverables(cid):
    with _case_lock(cid):
        c = load(cid, locate=False)
        check(c)
        body = request.get_json(silent=True) or {}
        deliverables.apply_deliverable_op(c, body)
        c["version"] += 1
        save(c)
        return view(c)


@app.get("/api/<cid>/deliverables/export/<kind>")
def export_deliverable(cid, kind):
    spec = {
        "evidence": (deliverables.export_evidence_docx, "证据目录"),
        "internal": (deliverables.export_internal_docx, "内部核验底稿与补证清单"),
        "client_checklist": (deliverables.export_client_checklist_docx, "委托人补证核实清单"),
    }
    if kind not in spec:
        abort(404)
    with _case_lock(cid):
        c = load(cid, locate=False)
        base = snapshot.build_shared_base(c, case_dir=ROOT / cid)
        fn, label = spec[kind]
        fp = deliverables.deliverable_fingerprint(c, kind, _base=base)
        return _send_tracked_export(
            cid, c, fn(c, _base=base), kind=kind, fmt="docx", label=label, mimetype=core.DOCX_MIME, base=base, fp=fp
        )


@app.post("/api/<cid>/decision")
def save_decision(cid):
    with _case_lock(cid):
        c = load(cid, locate=False)
        check(c)
        body = request.get_json(silent=True) or {}
        decisions.apply_decision(c, body)
        c["version"] += 1
        save(c)
        return view(c)


@app.post("/api/<cid>/reorganize")
def reorganize_endpoint(cid):
    c = load(cid, locate=False)
    check(c)
    body = request.get_json(silent=True) or {}
    use_ai = bool(body.get("use_ai", True))
    label = clean(body.get("label", ""))[:20]
    run_async = request.args.get("async") == "1" or bool(body.get("async"))
    root_snapshot = ROOT
    if run_async:
        title = f"重新整理「{reading.name(c)[:18]}」" + ("（含本地 AI）" if use_ai else "（规则模式）")

        def _work(report):
            report(5, "正在加载原案…")
            new_case, _ = reorganize.reorganize_case(
                root_snapshot, cid, use_ai=use_ai, label=label, progress_cb=report
            )
            report(98, "正在保存改前后对比…")
            return dict(cid=new_case["id"], route="diff", display_name=reading.name(new_case))

        return jobs.submit("reorganize", title, _work, cid=cid), 202
    new_case, _ = reorganize.reorganize_case(root_snapshot, cid, use_ai=use_ai, label=label)
    return view(new_case)


@app.post("/api/<cid>/reread")
def reread(cid):
    c = load(cid)
    check(c)
    if c.get("reprocessed_from"):
        raise ValueError("请从原案创建新的复核副本")
    c["reprocessed_from"] = dict(id=cid, version=c["version"])
    c.update(
        id=uuid.uuid4().hex,
        name=f"{reading.name(c)} · 复核副本 {datetime.now().strftime('%Y%m%d')}",
        created=datetime.now().strftime("%m-%d %H:%M"),
        version=1,
        exports={},
    )
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        stage = Path(tmp) / c["id"]
        stage.mkdir()
        for s in c["sources"]:
            sid = s["id"]
            if not re.fullmatch(r"(?:E[0-9]+|F[0-9a-f]{32})", sid):
                raise ValueError("原件索引不正确")
            shutil.copytree(ROOT / cid / sid, stage / sid)
        targets = evidence.prepare(c, c["docs"], stage)
        if not targets:
            raise ValueError("当前没有适用新版识别的旧材料")
        reading.rank(c, targets, True)
        cues = cross_audit.build_structured_cues(c, use_ai=False)
        if any(d.get("profile") == "chat" for d in c["docs"]):
            c["chat_claims"] = chat_summary.summarize(c, use_ai=True, cues=cues)
            chat_summary.sync_chat_keys(c)
        if isinstance(c.get("case_facts"), dict) and c["case_facts"].get("facts"):
            case_facts.rebind_case_facts(c)
        result = view(c)
        (stage / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        stage.rename(ROOT / c["id"])
    return result


@app.get("/api/<cid>/page/<eid>/<int:n>")
def page(cid, eid, n):
    if not re.fullmatch("E[0-9]+", eid):
        abort(404)
    c = load(cid)
    doc = reading.get(c["docs"], eid)
    if not 0 <= n < doc["pages"]:
        abort(404)
    sid, page_no = doc["refs"][n]
    path = ROOT / cid / sid / f"{page_no}.png"
    if not path.exists():
        abort(404)
    return send_file(path)


@app.get("/api/<cid>/original/<sid>")
def original(cid, sid):
    src = reading.get(load(cid)["sources"], sid)
    path = next((ROOT / cid / sid).glob("source.*"), None)
    if not path:
        abort(404)
    return send_file(path, as_attachment=True, download_name=src["filename"])


@app.post("/api/<cid>/reading")
def revise(cid):
    with _case_lock(cid):
        c = load(cid)
        check(c)
        body = request.json or {}
        reading.apply(c, body, get_pack(c), validate_amount)
        if (
            body.get("op") in ("split", "merge", "ocr", "meta")
            and isinstance(c.get("case_facts"), dict)
            and c["case_facts"].get("facts")
        ):
            case_facts.rebind_case_facts(c)
        c["version"] += 1
        result = view(c)
        save(c)
        return result


@app.post("/api/<cid>/review/<eid>")
def review(cid, eid):
    c = load(cid)
    check(c)
    p = get_pack(c)
    d = next((x for x in c["docs"] if x["id"] == eid), None)
    if not d:
        abort(404)
    body = request.json or {}
    changes = {
        k: clean(body.get(k, d[k]))
        for k in ["seller", "buyer", "order", "date", "amount", "kind", "note", "title"]
    }
    status = body.get("status", "confirmed")
    if status not in ("confirmed", "doubtful"):
        raise ValueError("状态仅支持 confirmed 或 doubtful")
    reason = clean(body.get("reason", ""))
    reviewed_page = body.get("page", d.get("page", 0))
    if changes["kind"] not in p["_kinds"] or not changes["title"]:
        raise ValueError("请核对标题和分类")
    m = validate_amount(changes["amount"])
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
    save(c)
    return view(c)


@app.post("/api/<cid>/record/<rid>")
def edit_record(cid, rid):
    c = load(cid)
    check(c)
    rec = next((r for r in c["records"] if r["id"] == rid), None)
    if not rec:
        abort(404)
    body = request.json or {}
    status = body.get("status")
    if status and status not in ("pending", "confirmed", "doubtful", "retracted"):
        raise ValueError("不支持的记载状态")
    val = None
    if "value" in body:
        val = clean(body["value"])
        if rec["field"] == "amount":
            val = validate_amount(val)
        elif rec["field"] == "date" and val:
            date.fromisoformat(val)
    reason = clean(body.get("reason", ""))
    reviewed_page = body.get("page", rec.get("page", 0))
    skeleton.update_single_record(
        c, rid, val, status, reason, reviewed_page, datetime.now().isoformat(timespec="seconds")
    )
    reading.sync_legacy(c, reading.get(c["docs"], rec["doc_id"]))
    c["version"] += 1
    save(c)
    return view(c)


@app.post("/api/<cid>/record/add/<eid>")
def create_record(cid, eid):
    c = load(cid)
    check(c)
    p = get_pack(c)
    d = next((x for x in c["docs"] if x["id"] == eid), None)
    if not d:
        abort(404)
    body = request.json or {}
    field = body.get("field", "")
    if field not in pack_mod.ENGINE_FIELDS:
        raise ValueError("不支持的字段名")
    val = clean(body.get("value", ""))
    if field == "amount":
        val = validate_amount(val)
        if not val:
            raise ValueError("请填写金额")
    elif field == "date" and val:
        date.fromisoformat(val)
    status = body.get("status", "confirmed")
    if status not in ("pending", "confirmed", "doubtful"):
        raise ValueError("不支持的记载状态")
    reason = clean(body.get("reason", ""))
    reviewed_page = body.get("page", d.get("page", 0))
    skeleton.add_record(
        c, eid, field, val, status, reason, reviewed_page, datetime.now().isoformat(timespec="seconds"), p
    )
    reading.sync_legacy(c, d)
    c["version"] += 1
    save(c)
    return view(c)


@app.post("/api/<cid>/export/<kind>")
def export(cid, kind):
    from word.writer import render_docx

    c = load(cid)
    check(c)
    if kind not in ["evidence", "complaint"]:
        abort(404)
    p = get_pack(c)
    graph = skeleton.summarize(c, p)
    facts_map = {f["id"]: f for f in graph["facts"]}
    reasons = skeleton.check_export_allowed(kind, facts_map, graph["sections"], graph["exceptions"])
    if kind == "complaint" and reasons:
        raise ValueError("、".join(reasons))

    data = dict(graph["calc"])
    data.update(
        version=c["version"],
        delivery="；".join(d["note"] for d in c["docs"] if d["kind"] == "送货单" and d["note"])
        or "签收情况待核实",
        docs=[{**d, "amount": f"{Decimal(d['amount']):,.2f}" if d["amount"] else ""} for d in c["docs"]],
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
    save(c)
    return send_file(BytesIO(content), download_name=kind + ".docx", as_attachment=True)


if __name__ == "__main__":
    app.run("127.0.0.1", port=PORT, threaded=True)
