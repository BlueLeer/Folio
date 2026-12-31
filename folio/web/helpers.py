"""Web 层跨路由共享辅函数：导出侧车封装与并发导入管线。"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from io import BytesIO
from pathlib import Path
import hashlib
import json
import os
import tempfile
import threading
import uuid
from flask import send_file

from folio.classic import skeleton
from folio.core import config as core
from folio.core import store
from folio.facts import exporter as facts_export
from folio.ingest.scanner import scan
from folio.reading import chat_summary, cross_audit, evidence, reading


def send_tracked_export(cid, c, payload, *, kind, fmt, label, mimetype, base, fp):
    """统一封装对外/内部导出：记录侧车 exports.json（绝不改 case.json）并附带版本、指纹与快照修订头。"""
    stem = core.safe_export_stem(reading.name(c), cid)
    ver_tag = f"v{c.get('version', 1)}"
    fname = f"{stem}_{label}_{ver_tag}.{fmt}"
    raw = payload if isinstance(payload, (bytes, bytearray)) else str(payload).encode("utf-8")
    rec = facts_export.record_export(store.ROOT / cid, c, fmt, fname, kind=kind, fp=fp)
    resp = send_file(BytesIO(raw), mimetype=mimetype, download_name=fname, as_attachment=True)
    resp.headers["X-Export-Version"] = ver_tag
    resp.headers["X-Export-Fingerprint"] = rec["facts_fp"]
    resp.headers["X-Snapshot-Revision"] = base["revision"]
    return resp


def import_workers():
    try:
        return max(1, min(8, int(os.getenv("FOLIO_IMPORT_WORKERS", "4"))))
    except ValueError:
        return 4


def run_ingest_pipeline(root, cid, base_case, files, keep, use_ai, expected_version, report=None, *, link_gap_key=""):
    def _rep(pct, stage):
        if report:
            report(pct, stage)

    p = store.get_pack(base_case)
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
    workers = min(import_workers(), max(1, len(work_items)))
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
                    filename=store.clean(name),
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

    with store.case_lock(cid):
        # 补充导入时重读最新案卷并核对版本，避免覆盖后台识别期间用户的人工修订
        if expected_version is not None:
            c = json.loads((root / cid / "case.json").read_text(encoding="utf-8"))
            c = reading.prepare(skeleton.migrate(c, store.get_pack(c)), root / cid)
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
        _rep(65, "正在提取重点…" if use_ai else "正在提取规则重点…")

        def _rank_prog(done_n, total_n):
            if not total_n:
                return
            pct = int(65 + 15 * done_n / total_n)
            if done_n == 0:
                _rep(pct, f"正在加载本地模型并提取重点 (0/{total_n} 份)…")
            else:
                _rep(pct, f"正在提取重点 ({done_n}/{total_n} 份)…")

        reading.rank(c, added, use_ai, on_progress=_rank_prog if use_ai else None)
        cues = cross_audit.build_structured_cues(c, use_ai=False)
        if any(chat_summary._doc_has_chat_page(d) for d in c["docs"]):
            _rep(80, "正在梳理对话记录…" if use_ai else "正在规则梳理对话记录…")

            def _chat_prog(done_n, total_n):
                if not total_n:
                    return
                pct = int(80 + 14 * done_n / total_n)
                _rep(pct, f"正在梳理对话记录 ({done_n}/{total_n} 组)…")

            c["chat_claims"] = chat_summary.summarize(
                c, use_ai=use_ai, cues=cues, on_progress=_chat_prog if use_ai else None
            )
            chat_summary.sync_chat_keys(c)
        if len(c["docs"]) == before:
            raise ValueError(" / ".join(errors) or "未成功导入任何材料")
        if link_gap_key:
            from folio.deliverables import deliverables
            for new_d in added:
                deliverables.apply_deliverable_op(c, dict(op="gap_check", key=link_gap_key, linked_doc=new_d["id"]))
        c["updated_at"] = datetime.now().strftime("%m-%d %H:%M")
        c["version"] += 1
        _rep(95, "正在保存案卷…")
        pth = root / c["id"] / "case.json"
        tmp = pth.with_suffix(".tmp")
        tmp.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        tmp.replace(pth)
        return c, errors, before
