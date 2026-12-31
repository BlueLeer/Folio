"""轻量级本机后台任务队列（stdlib-only，解决导入/OCR/本地AI重整理阻塞页面问题）。

设计原则：
1. 仅使用标准库 ThreadPoolExecutor(max_workers=2)，零外部依赖，适合本机单用户桌面 Web；
2. 每个任务通过 report(progress, stage) 更新实时进度，异常完整捕获绝不拖垮主服务；
3. 保留最近 50 条任务记录，前端轮询 GET /api/jobs/<id> 即可展示非阻塞浮动进度卡片。
"""

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="folio-job")
_LOCK = threading.RLock()
_JOBS = {}
_ORDER = []
_PURGED_CIDS = set()
_MAX_KEEP = 50


def _now():
    return datetime.now().strftime("%H:%M:%S")


def _snapshot(job):
    out = dict(job)
    if out["status"] in ("queued", "running"):
        out["elapsed_sec"] = round(max(0.0, time.time() - out["_t0"]), 1)
    else:
        out["elapsed_sec"] = out.get("elapsed_sec", 0.0)
    out.pop("_t0", None)
    return out


def submit(kind, title, fn, *, cid=""):
    """提交后台任务并立即返回任务快照。fn(report) -> dict(result_cid=..., errors=..., ...)。"""
    jid = uuid.uuid4().hex[:12]
    rec = dict(
        id=jid,
        kind=kind,
        cid=cid,
        title=title,
        status="queued",
        progress=0,
        stage="等待执行…",
        result=None,
        error="",
        created_at=_now(),
        updated_at=_now(),
        finished_at="",
        elapsed_sec=0.0,
        _t0=time.time(),
    )
    with _LOCK:
        _JOBS[jid] = rec
        _ORDER.insert(0, jid)
        while len(_ORDER) > _MAX_KEEP:
            old = _ORDER.pop()
            if _JOBS.get(old, {}).get("status") in ("done", "error"):
                _JOBS.pop(old, None)

    def report(progress=None, stage=None):
        with _LOCK:
            j = _JOBS.get(jid)
            if not j:
                return
            if progress is not None:
                j["progress"] = max(0, min(100, int(progress)))
            if stage is not None:
                j["stage"] = str(stage)[:120]
            j["updated_at"] = _now()

    def _run():
        with _LOCK:
            if cid and cid in _PURGED_CIDS:
                _JOBS.pop(jid, None)
                return
            rec["status"] = "running"
            rec["stage"] = "正在启动…"
            rec["updated_at"] = _now()
        try:
            res = fn(report)
            with _LOCK:
                if (cid and cid in _PURGED_CIDS) or jid not in _JOBS:
                    _JOBS.pop(jid, None)
                    return
                rec["status"] = "done"
                rec["progress"] = 100
                rec["stage"] = "已完成"
                rec["result"] = res if isinstance(res, dict) else {}
                rec["finished_at"] = _now()
                rec["updated_at"] = rec["finished_at"]
                rec["elapsed_sec"] = round(max(0.0, time.time() - rec["_t0"]), 1)
        except Exception as exc:
            with _LOCK:
                if (cid and cid in _PURGED_CIDS) or jid not in _JOBS:
                    _JOBS.pop(jid, None)
                    return
                rec["status"] = "error"
                rec["error"] = str(exc) or exc.__class__.__name__
                rec["stage"] = "执行失败"
                rec["finished_at"] = _now()
                rec["updated_at"] = rec["finished_at"]
                rec["elapsed_sec"] = round(max(0.0, time.time() - rec["_t0"]), 1)

    _EXECUTOR.submit(_run)
    with _LOCK:
        return _snapshot(rec)


def get_job(jid):
    with _LOCK:
        j = _JOBS.get(jid)
        return _snapshot(j) if j else None


def purge_case(cid):
    """删除案件时彻底清除其后台任务记录与内存结果，并阻止在途任务发布结果。"""
    if not cid:
        return
    with _LOCK:
        _PURGED_CIDS.add(cid)
        drop = [jid for jid, j in _JOBS.items() if j.get("cid") == cid]
        for jid in drop:
            _JOBS.pop(jid, None)
            if jid in _ORDER:
                _ORDER.remove(jid)


def is_case_purged(cid):
    with _LOCK:
        return bool(cid and cid in _PURGED_CIDS)


def list_jobs(limit=20):
    with _LOCK:
        return [_snapshot(_JOBS[jid]) for jid in _ORDER[:limit] if jid in _JOBS]
