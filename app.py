from flask import Flask, request, send_file, abort
from ingest import BASE, scan, extract_records
from decimal import Decimal
from pathlib import Path
from io import BytesIO
from datetime import date, datetime
import hashlib, os, uuid, json, re, tempfile
import pack as pack_mod
import skeleton
import reading
import evidence
import case_facts
import chat_summary
import cross_audit
import decisions
import facts_cli
import facts_export
import llm_bridge
import reorganize
import shutil

os.umask(0o077)
ROOT = Path(os.getenv("CASE_DATA", BASE / "data"))
ROOT.mkdir(exist_ok=True)
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 60 * 1024**2
PORT = int(os.getenv("CASE_PORT", "5178"))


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
    return {
        **c,
        **graph,
        "checks": evidence.audit(c),
        "decision_view": decisions.reconcile(c),
        "facts_delivery": facts_export.build_delivery_model(c),
        "display_name": reading.name(c),
        "groups": reading.GROUPS,
    }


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


@app.post("/api/import")
def ingest():
    cid = request.form.get("id")
    mode = request.form.get("mode")
    if cid:
        c = load(cid)
        check(c)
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
    p = get_pack(c)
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
    folder = ROOT / cid
    folder.mkdir(exist_ok=True)
    scanned = []
    keep = set(request.form.getlist("keep"))
    before = len(c["docs"])
    errors = []
    for name, content in files:
        sha = hashlib.sha256(content).hexdigest()
        if sha not in keep and any(d["sha"] == sha for d in c["sources"]):
            errors.append(name + " 已跳过重复文件")
            continue
        suffix = Path(name).suffix.lower()
        if suffix not in (".pdf", ".png", ".jpg", ".jpeg", ".docx"):
            errors.append(name + " 文件类型暂不支持")
            continue
        sid = "F" + uuid.uuid4().hex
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
                c["sources"].append(source)
                scanned.append((source, pages))
        except ValueError as e:
            errors.append(name + " " + str(e))
        except Exception:
            errors.append(name + " 无法读取，请检查是否加密、损坏或超过 80 页")
    for parts in reading.arrange(scanned):
        reading.build(c, parts, p)
    added = c["docs"][before:]
    evidence.prepare(c, added, folder)
    for d in added:
        if not d.get("profile"):
            cross_audit.enrich_multipage_doc(d)
    cross_audit.detect_photo_contract_groups(c)
    use_ai = request.form.get("smart") == "1"
    reading.rank(c, added, use_ai)
    cues = cross_audit.build_structured_cues(c, use_ai=False)
    if any(d.get("profile") == "chat" for d in c["docs"]):
        c["chat_claims"] = chat_summary.summarize(c, use_ai=use_ai, cues=cues)
        chat_summary.sync_chat_keys(c)
    if len(c["docs"]) == before:
        raise ValueError(" / ".join(errors))
    c["version"] += 1
    save(c)
    return {**view(c), "errors": errors}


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


@app.get("/api/<cid>/facts/export/<fmt>")
def export_case_facts(cid, fmt):
    if fmt not in ("docx", "html", "md"):
        abort(404)
    c = load(cid, locate=False)
    stem = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", reading.name(c))[:40] or cid[:8]
    if fmt == "docx":
        data = facts_export.export_docx(c)
        return send_file(
            BytesIO(data),
            mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            download_name=f"{stem}_事实交付稿.docx",
            as_attachment=True,
        )
    if fmt == "html":
        text = facts_export.export_html(c)
        return send_file(
            BytesIO(text.encode("utf-8")),
            mimetype="text/html; charset=utf-8",
            download_name=f"{stem}_离线案件看板.html",
            as_attachment=True,
        )
    text = facts_export.export_md(c)
    return send_file(
        BytesIO(text.encode("utf-8")),
        mimetype="text/markdown; charset=utf-8",
        download_name=f"{stem}_事实经过.md",
        as_attachment=True,
    )


@app.post("/api/<cid>/decision")
def save_decision(cid):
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
    new_case, _ = reorganize.reorganize_case(ROOT, cid, use_ai=use_ai, label=label)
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
    c = load(cid)
    check(c)
    reading.apply(c, request.json or {}, get_pack(c), validate_amount)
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
    app.run("127.0.0.1", port=PORT, threaded=False)
