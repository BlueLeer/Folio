"""案卷持久化读写、分案卷锁、版本乐观锁与视图投影层。"""

import json
import os
import re
import threading
from pathlib import Path
from flask import abort, request

from folio.classic import pack as pack_mod
from folio.classic import skeleton
from folio.core.config import PROJECT_ROOT, user_data_root
from folio.deliverables import deliverables, drafts
from folio.facts import exporter as facts_export
from folio.reading import organizer, reading, reorganize
from folio.trust import scope_guard, snapshot

os.umask(0o077)
ROOT = Path(os.getenv("CASE_DATA") or (user_data_root() / "data"))
ROOT.mkdir(parents=True, exist_ok=True)
PORT = int(os.getenv("CASE_PORT", "5178"))

_LOCKS_GUARD = threading.Lock()
_CASE_LOCKS = {}


def case_lock(cid):
    with _LOCKS_GUARD:
        lk = _CASE_LOCKS.get(cid)
        if lk is None:
            lk = threading.RLock()
            _CASE_LOCKS[cid] = lk
        return lk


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


def check_version(c):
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
    active_docs = [d for d in (c.get("docs") or []) if not d.get("ignored")]
    active_ids = {d["id"] for d in active_docs}
    active_view_case = dict(
        c,
        docs=active_docs,
        records=[r for r in (c.get("records") or []) if r.get("doc_id") in active_ids],
    )
    graph = skeleton.summarize(active_view_case, p)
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
        cur_fp=facts_export.facts_fingerprint(
            c, _model=base["dm"], _doc_revs=base["doc_revs"], _ledger_fp=base["led"]["fingerprint"]
        ),
    )
    reproc = c.get("reprocessed_from")
    source_live_status = None
    if isinstance(reproc, dict) and reproc.get("id"):
        source_live_status = reorganize.inspect_source_live_status(
            ROOT,
            reproc.get("id"),
            reproc.get("version"),
            reproc.get("sidecar_hashes"),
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
        "source_live_status": source_live_status,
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
                "any_stale": bool(
                    ev_st["is_stale"] or int_st["is_stale"] or cli_st["is_stale"] or draft_st["is_stale"]
                ),
            },
        },
        "display_name": reading.name(c),
        "cause_profile": scope_guard.resolve_cause_profile(c),
        "groups": reading.case_groups(c),
        "custom_groups": list(c.get("custom_groups") or []),
        "organizer_engines": organizer.available_engines(),
    }
