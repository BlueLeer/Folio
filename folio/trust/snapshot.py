"""WP1 统一只读快照层与字段最终解释权收口（resolve_case_snapshot）。

核心职责（依据 ADR-01 v2 与 BOUNDARIES.md）：
1. 单一只读快照入口：所有下游交付与视图（证据目录、内部核验底稿、委托人补证清单、全案事实交付、后续 Word 初稿与派生可视化）
   统一消费 `resolve_case_snapshot(case, audience=...)`，单次构建仅执行一次 `decisions.reconcile` 与 `evidence.audit`，
   消除同一请求/导出窗口期的重复计算与快照撕裂。
2. 明文固化字段最终解释权（AUTHORITY_MATRIX）：
   - 原件内容与身份归 `sources[].sha`（只读守恒）；
   - 原始页码、旋转与坐标映射归 `docs[].refs / rotation / page_records`；
   - 原始 OCR 记载归 `docs[].spans`（保留修订前 `original`）；
   - 跨材料事实命题与多来源并列归 `case_facts.facts[]`；
   - 律师裁决归 `decisions`——裁决只保存采信/排除/待核结论，绝不原地覆盖原始记载 `raw_records`；
   - 金额试算与分配归确定性计算层（预留 `transactions[]` / `allocations[]` 槽位供 WP3 接入）。
3. 受众白名单硬隔离（`audience`）：
   - `internal`：完整内部核验视角（含冲突、过期裁决、律师批注、未入目录池、原始记载与裁决对照）；
   - `external`：拟对外提交视角（仅纳入证据组、中性化文本、未决签核闸口计数；物理剥离内部冲突分析、律师内部批注与未入目录池）；
   - `client_checklist`：拟发委托人补证核实视角（仅中性核实问题与完成态；物理剥离律师内部备注 `note`、内部冲突诊断与排除策略）。
4. 细粒度内容修订号（`doc_revs`）：
   - 纳入原件 SHA-256、拆并页映射 `refs`、旋转角度 `rotation`、有效 OCR 文本行及待核标记，
     堵住“仅改 OCR、仅旋转页面或仅替换源文件时旧导出被误标有效”的指纹盲区。
"""

import copy
import hashlib
import json
import re

from folio.core import config as core
from folio.facts import decisions
from folio.reading import evidence
from folio.reading import reading

AUDIENCES = ("internal", "external", "client_checklist")

_LOADED_GUARD = core.LOADED_GUARD_RE

# 字段最终解释权矩阵（程序可检视、测试可断言）
AUTHORITY_MATRIX = {
    "source_identity": {
        "owner": "sources[].sha",
        "rule": "原件只读留存，哈希守恒，任何流程不得覆盖原件。",
    },
    "page_mapping": {
        "owner": "docs[].refs + docs[].rotation + docs[].page_records",
        "rule": "拆并旋转保留原页映射与渲染方向，变更即触发下游快照修订号更新。",
    },
    "ocr_text": {
        "owner": "docs[].spans[].text",
        "rule": "以当前有效 OCR 修订版本为准，永久保留修订前 original 原文。",
    },
    "single_doc_items": {
        "owner": "docs[].items[]",
        "rule": "仅作单材料候选记载，不直接等同于全案定论。",
    },
    "cross_doc_facts": {
        "owner": "case_facts.facts[]",
        "rule": "多来源记载并列挂接于 raw_records，矛盾并存不擅自消解。",
    },
    "fact_adjudication": {
        "owner": "decisions + changes",
        "rule": "律师裁决独立保存并留痕，绝不原地覆盖原始记载 raw_records；底层变化自动标 stale。",
    },
    "amounts_and_allocations": {
        "owner": "deterministic_ledger",
        "rule": "金额合计、交易去重与跨合同分配由确定性程序按整数分重算（WP3 接入）。",
    },
    "evidence_numbering": {
        "owner": "deliverables.groups",
        "rule": "证据组编号独立维护，仅纳入组参与对外连续编号。",
    },
    "deliverable_audience": {
        "owner": "snapshot.resolve_case_snapshot",
        "rule": "按 internal / external / client_checklist 白名单投影，严禁内部意见泄漏至对外或委托人稿。",
    },
}


def _short_hash(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def detect_loaded_terms(text):
    """非破坏性检测越权评价词（不删改原文，且放行“违约金/违约责任/违约条款”等合法复合名词）。"""
    return list(dict.fromkeys(_LOADED_GUARD.findall(str(text or ""))))


def _sanitize_external_text(text):
    """仅做空白规范化，绝不静默删字破坏合法法律名词（越权评价词改由 detect_loaded_terms 标黄告警）。"""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def compute_material_revisions(case):
    """计算每份材料及原件映射的确定性内容修订号（只读，不修改 case）。"""
    sources = case.get("sources") or []
    src_by_id = {s.get("id"): s for s in sources if isinstance(s, dict) and s.get("id")}
    materials = []
    doc_revs = {}

    for d in case.get("docs") or []:
        did = d["id"]
        refs = d.get("refs") or []
        ref_sources = []
        for ref in refs:
            if isinstance(ref, (list, tuple)) and len(ref) >= 2:
                sid, pg = ref[0], int(ref[1])
                smeta = src_by_id.get(sid) or {}
                ref_sources.append(
                    dict(
                        source_id=sid,
                        page=pg,
                        sha=smeta.get("sha") or "",
                        filename=smeta.get("filename") or "",
                    )
                )
        spans_sig = [
            dict(
                id=s.get("id") or "",
                page=int(s.get("page") or 0),
                text=s.get("text") or "",
                box=s.get("box") or [],
            )
            for s in (d.get("spans") or [])
        ]
        items_sig = [
            dict(
                id=it.get("id") or "",
                status=it.get("status") or "",
                verify=it.get("verify") or "",
                recheck=bool(it.get("recheck")),
            )
            for it in (d.get("items") or [])
        ]
        blinds_sig = [
            dict(
                id=b.get("id") or "",
                page=int(b.get("page") or 0),
                box=b.get("box") or [],
                raw_text=b.get("raw_text") or "",
            )
            for b in (d.get("blind_regions") or [])
        ]
        payload = dict(
            id=did,
            title=d.get("title") or "",
            category=d.get("category") or "其他材料",
            ignored=bool(d.get("ignored")),
            pages=int(d.get("pages") or len(refs) or 1),
            rotation=int(d.get("rotation") or 0),
            checked=bool(d.get("checked")),
            refs=ref_sources,
            spans=spans_sig,
            items=items_sig,
            blind_regions=blinds_sig,
        )
        rev = _short_hash(payload)
        doc_revs[did] = rev
        materials.append(
            dict(
                doc_id=did,
                title=d.get("title") or did,
                category=d.get("category") or "其他材料",
                pages=payload["pages"],
                rotation=payload["rotation"],
                source_refs=ref_sources,
                doc_rev=rev,
            )
        )
    return materials, doc_revs


def _build_fact_records_view(case, dv, *, include_internal_notes):
    """构建“原始记载 raw_records 与律师裁决 adjudication 分离并存”的事实清单。"""
    cf = case.get("case_facts")
    if not isinstance(cf, dict) or not cf.get("facts"):
        return []
    targets_by_fact = {}
    for t in dv["targets"]:
        if t.get("fact_id"):
            targets_by_fact.setdefault(t["fact_id"], []).append(t)

    ignored_ids = {d["id"] for d in (case.get("docs") or []) if d.get("ignored")}
    out = []
    for f in cf.get("facts") or []:
        # 深拷贝原始来源记载；对外视角（include_internal_notes=False）过滤目录已忽略材料，防外泄
        raw_records = [
            dict(
                d=r.get("d", ""),
                doc_title=r.get("doc_title", ""),
                page=int(r.get("page") or 0),
                item=r.get("item", ""),
                sids=list(r.get("sids") or []),
                regions=copy.deepcopy(r.get("regions") or []),
                q=r.get("q", ""),
                s=r.get("s", ""),
                p=r.get("p", "none"),
                raw_date=r.get("raw", ""),
                amt=r.get("amt"),
                nature=r.get("nature", ""),
                stmt=bool(r.get("stmt")),
            )
            for r in (f.get("recs") or [])
            if include_internal_notes or r.get("d") not in ignored_ids
        ]
        if not include_internal_notes and (f.get("recs") or []) and not raw_records:
            continue
        adj_items = []
        for t in targets_by_fact.get(f["id"]) or []:
            dec = t.get("decision") or {}
            entry = dict(
                kind=t.get("kind") or "",
                state=dec.get("state") or "pending",
                status=dec.get("status") or "",
                stale=bool(dec.get("stale")),
                chosen_label=dec.get("chosen_label") or "",
                chosen_option_sig=dec.get("chosen_option_sig") or "",
            )
            if include_internal_notes:
                entry["target_key"] = t.get("target_key") or ""
                entry["topic"] = t.get("topic") or ""
                entry["text"] = t.get("text") or ""
                entry["note"] = dec.get("note") or ""
                entry["stale_reason"] = dec.get("stale_reason") or ""
            adj_items.append(entry)

        has_unresolved = any(a["state"] != "active" for a in adj_items)
        has_stale = any(a["stale"] for a in adj_items)
        eff_stmt_only = (
            all(bool(r.get("stmt")) for r in raw_records)
            if raw_records
            else bool(f.get("stmt_only"))
        )
        out.append(
            dict(
                id=f["id"],
                t=f.get("t", "other"),
                issue_id=str(f.get("issue_id") or "").strip(),
                invalid_issue_id=str(f.get("invalid_issue_id") or "").strip(),
                ref_issue_ids=list(f.get("ref_issue_ids") or []),
                type_label=f.get("type_label") or f.get("t", "other"),
                title=f.get("title", ""),
                state=f.get("state") or "occ",
                state_label=f.get("state_label") or f.get("state") or "occ",
                stmt_only=eff_stmt_only,
                key=bool(f.get("key")),
                raw_records=raw_records,
                adjudication=adj_items,
                has_unresolved=has_unresolved,
                has_stale=has_stale,
                loaded_warnings=detect_loaded_terms(f.get("title", "")),
            )
        )
    return out


def _project_client_checklist(case, ib, revision):
    """严格面向委托人的补证清单白名单投影（物理剥离律师内部备注 note、内部出处 targets 与内部理由 why）。"""
    questions = []
    for q in ib["client_questions"]:
        st = q.get("status") or ("verified" if q.get("done") else "pending")
        questions.append(
            dict(
                key=q["key"],
                priority=q["priority"],
                category=q["category"],
                question=q["question"],
                status=st,
                done=bool(q["done"]),
                custom=bool(q.get("custom")),
            )
        )
    pending_cnt = sum(1 for q in questions if q["status"] == "pending")
    received_cnt = sum(1 for q in questions if q["status"] == "received")
    done_cnt = sum(1 for q in questions if q["status"] == "verified")
    high_cnt = sum(1 for q in questions if q["status"] == "pending" and q["priority"] == "high")
    return dict(
        audience="client_checklist",
        revision=revision,
        case_id=case["id"],
        case_name=reading.name(case),
        case_version=int(case.get("version") or 1),
        summary=dict(
            total=len(questions),
            done=done_cnt,
            received=received_cnt,
            pending=pending_cnt,
            high_priority=high_cnt,
        ),
        questions=questions,
    )


def _project_external_evidence(ev):
    """严格面向对外提交的证据目录白名单投影（仅纳入组，剥离排除池与内部诊断详情）。"""
    rows = []
    for r in ev["rows"]:
        if r["excluded"]:
            continue
        rows.append(
            dict(
                gid=r["gid"],
                seq=r["seq"],
                code=r["code"],
                docs=list(r["docs"]),
                doc_count=r["doc_count"],
                title=_sanitize_external_text(r["title"]) or r["title"],
                category=r["category"],
                pages=r["pages"],
                source_files=list(r["source_files"]),
                form=r["form"],
                purpose=_sanitize_external_text(r["purpose"]) or r["purpose"],
                note=_sanitize_external_text(r["note"]),
                loaded_warnings=detect_loaded_terms(f"{r['title']} {r['purpose']} {r['note']}"),
                needs_review=bool(r["needs_review"]),
            )
        )
    return dict(
        case_id=ev["case_id"],
        case_name=ev["case_name"],
        case_version=ev["case_version"],
        included_count=len(rows),
        included_docs_count=ev["included_docs_count"],
        included_pages=ev["included_pages"],
        pending_docs=ev["pending_docs"],
        rows=rows,
    )


def build_shared_base(case, *, case_dir=None):
    """单次构建共享基础态：整次请求/导出周期内只跑 1 次 reconcile 与 1 次 audit。"""
    from folio.trust import coverage
    from folio.deliverables import deliverables
    from folio.facts import exporter as facts_export
    from folio.trust import ledger

    dv = decisions.reconcile(case)
    audits = evidence.audit(case)
    materials, doc_revs = compute_material_revisions(case)
    ev = deliverables.build_evidence_list(case, _dv=dv, _audits=audits)
    ib = deliverables.build_internal_brief(case, _ev=ev, _dv=dv, _audits=audits)
    dm = facts_export.build_delivery_model(case, _dv=dv, _doc_revs=doc_revs)
    cov = coverage.build_coverage_ledger(case, case_dir=case_dir, _dv=dv, _ev=ev)
    led = ledger.build_ledger(case, case_dir=case_dir)
    cov_state = coverage.load_actions(case_dir)
    row_ver_sig = {
        k: dict(stage=v.get("stage", ""), rev=v.get("content_rev", ""))
        for k, v in (cov_state.get("row_verifications") or {}).items()
        if isinstance(v, dict)
    }
    issue_ov_sig = {
        k: dict(issue_id=v.get("issue_id", ""), refs=v.get("ref_issue_ids") or [], rev=v.get("source_rev", ""))
        for k, v in (cov_state.get("issue_overrides") or {}).items()
        if isinstance(v, dict)
    }
    slot_na_sig = {
        k: bool(v.get("na"))
        for k, v in (cov_state.get("issue_slot_na") or {}).items()
        if isinstance(v, dict)
    }
    counter_chk_sig = {
        k: dict(status=v.get("status", ""), note=v.get("note", ""), rev=v.get("content_rev", ""))
        for k, v in (cov_state.get("counter_checks") or {}).items()
        if isinstance(v, dict)
    }
    audit_disp_sig = [
        dict(
            id=x["id"],
            state=x["state"],
            stale=x["stale"],
            fp=x.get("fingerprint", ""),
            reason=x.get("reason", ""),
        )
        for x in (ib.get("audit_items") or [])
    ]
    pending_reorg_reviews = sum(
        1
        for r in (case.get("reorg_manual_review") or [])
        if isinstance(r, dict) and not r.get("resolved")
    )

    # 聚合统一快照修订号（涵盖案卷版本、原件/OCR/旋转修订、裁决状态、未匹配历史裁决与重整待核项）
    dec_sig = [
        dict(
            key=t["target_key"],
            fp=t["fingerprint"],
            state=(t.get("decision") or {}).get("state") or "pending",
            stale=bool((t.get("decision") or {}).get("stale")),
            sig=(t.get("decision") or {}).get("chosen_option_sig") or "",
        )
        for t in dv["targets"]
    ]
    cov_act_sig = {
        k: dict(action=v.get("action", ""), rev=v.get("reviewed_rev", ""))
        for k, v in (cov_state.get("actions") or {}).items()
        if isinstance(v, dict)
    }
    cov_link_sig = {
        k: str(v.get("issue_id") or "")
        for k, v in (cov_state.get("issue_links") or {}).items()
        if isinstance(v, dict)
    }
    revision = _short_hash(
        dict(
            case_version=int(case.get("version") or 1),
            doc_revs=doc_revs,
            decisions=dec_sig,
            unmatched=[u.get("decision_id") for u in dv["unmatched"]],
            ledger_fp=led["fingerprint"],
            pending_reorg_reviews=pending_reorg_reviews,
            row_verifications=row_ver_sig,
            issue_overrides=issue_ov_sig,
            issue_slot_na=slot_na_sig,
            counter_checks=counter_chk_sig,
            coverage_actions=cov_act_sig,
            coverage_links=cov_link_sig,
            audit_dispositions=audit_disp_sig,
        )
    )
    return dict(
        revision=revision,
        materials=materials,
        doc_revs=doc_revs,
        dv=dv,
        audits=audits,
        ev=ev,
        ib=ib,
        dm=dm,
        cov=cov,
        led=led,
        pending_reorg_reviews=pending_reorg_reviews,
    )


def resolve_case_snapshot(case, *, audience="internal", _base=None, case_dir=None):
    """统一只读快照读取入口。

    Parameters
    ----------
    case : dict
        内存中已加载的案卷对象（本函数严格只读，绝不修改 case）。
    audience : str
        受众白名单：`"internal"` | `"external"` | `"client_checklist"`。
    _base : dict | None
        可选内部共享基础态，供单次请求同时投影多受众时复用，避免重复计算。
    case_dir : Path | str | None
        可选案卷目录，用于读取侧车 coverage.json 中的人工异常处置状态。
    """
    if audience not in AUDIENCES:
        raise ValueError(f"不支持的快照受众: {audience}（允许值：{', '.join(AUDIENCES)}）")

    base = _base if _base is not None else build_shared_base(case, case_dir=case_dir)
    revision = base["revision"]
    dv = base["dv"]
    ev = base["ev"]
    ib = base["ib"]
    dm = base["dm"]
    doc_revs = base["doc_revs"]

    if audience == "client_checklist":
        return _project_client_checklist(case, ib, revision)

    if audience == "external":
        ext_ev = _project_external_evidence(ev)
        ext_facts = _build_fact_records_view(case, dv, include_internal_notes=False)
        unresolved_conflicts = sum(
            1 for t in dv["targets"] if not ((t.get("decision") or {}).get("state") == "active")
        )
        pending_reorg = int(base.get("pending_reorg_reviews") or 0)
        pending_gate = dict(
            pending_groups=ext_ev["pending_docs"],
            unresolved_conflicts=unresolved_conflicts,
            stale_decisions=dv["progress"]["stale"],
            pending_reorg_reviews=pending_reorg,
            has_pending_blockers=bool(
                ext_ev["pending_docs"] or unresolved_conflicts or dv["progress"]["stale"] or pending_reorg
                or any(ib["summary"].get(k) for k in (
                    "identity_anomaly_count", "conflicts_pending", "audit_kept_divergence", "audit_gap_pending"
                ))
            ),
        )
        # 仅保留纳入对外证据目录的文档修订号，防止无关未入目录材料干扰对外快照哈希
        included_doc_ids = [did for r in ext_ev["rows"] for did in r["docs"]]
        included_doc_revs = {did: doc_revs.get(did, "") for did in included_doc_ids}
        included_dec_states = [
            dict(
                target_key=t["target_key"],
                state=(t.get("decision") or {}).get("state") or "pending",
                stale=bool((t.get("decision") or {}).get("stale")),
                chosen_option_sig=(t.get("decision") or {}).get("chosen_option_sig") or "",
            )
            for t in dv["targets"]
            if any(
                (o.get("doc") in included_doc_revs)
                for o in (t.get("options") or [])
            )
            or any(
                (tg.get("doc") in included_doc_revs)
                for tg in (t.get("targets") or [])
            )
        ]
        led = base["led"]
        ext_txs = [
            dict(
                transaction_id=t["transaction_id"],
                docs=list(t["docs"]),
                amount_fen=t["amount_fen"],
                amount_yuan=t["amount_yuan"],
                currency=t["currency"],
                direction=t["direction"],
                occurred_at=t["occurred_at"],
                bank_reference=t["bank_reference"],
                voucher_count=t["voucher_count"],
                status=t["status"],
                allocated_fen=t["allocated_fen"],
                unallocated_fen=t["unallocated_fen"],
            )
            for t in led["transactions"]
        ]
        ext_allocs = [
            dict(
                allocation_id=a["allocation_id"],
                transaction_id=a["transaction_id"],
                obligation_id=a["obligation_id"],
                obligation_title=a["obligation_title"],
                amount_fen=a["amount_fen"],
                amount_yuan=a["amount_yuan"],
            )
            for a in led["allocations"]
        ]
        included_doc_set = set(included_doc_ids)
        cov_excs = (base.get("cov") or {}).get("exceptions") or []
        high_prio_cov = sum(
            1
            for ex in cov_excs
            if ex.get("source_layer") == "structural"
            and ex.get("kind") in ("ocr_divergence", "ocr_blind_region", "page_unreadable", "doc_truncated")
            and (not included_doc_set or ex.get("doc") in included_doc_set)
        )
        pending_gate["high_priority_coverage"] = high_prio_cov
        pending_gate["pending_duplicates"] = led["summary"]["duplicate_candidates_pending"]
        pending_gate["has_pending_blockers"] = bool(
            pending_gate["has_pending_blockers"] or led["summary"]["has_pending_duplicates"] or high_prio_cov
        )
        return dict(
            audience="external",
            revision=revision,
            case_id=case["id"],
            case_name=reading.name(case),
            case_version=int(case.get("version") or 1),
            authority_matrix=copy.deepcopy(AUTHORITY_MATRIX),
            evidence=ext_ev,
            facts=ext_facts,
            pending_gate=pending_gate,
            included_doc_revs=included_doc_revs,
            included_decision_states=included_dec_states,
            ledger_fp=led["fingerprint"],
            transactions=ext_txs,
            allocations=ext_allocs,
        )

    # audience == "internal"
    int_facts = _build_fact_records_view(case, dv, include_internal_notes=True)
    client_preview = _project_client_checklist(case, ib, revision)
    led = base["led"]
    return dict(
        audience="internal",
        revision=revision,
        case_id=case["id"],
        case_name=reading.name(case),
        case_version=int(case.get("version") or 1),
        authority_matrix=copy.deepcopy(AUTHORITY_MATRIX),
        materials=base["materials"],
        doc_revs=dict(doc_revs),
        facts=int_facts,
        decision_view=dv,
        audits=base["audits"],
        evidence_list=ev,
        internal_brief=ib,
        facts_delivery=dm,
        coverage=base["cov"],
        ledger=led,
        client_checklist=client_preview,
        unresolved=dict(
            conflicts_pending=ib["summary"]["conflicts_pending"],
            audit_verified=ib["summary"].get("audit_verified", 0),
            audit_to_gap=ib["summary"].get("audit_to_gap", 0),
            audit_kept_divergence=ib["summary"].get("audit_kept_divergence", 0),
            audit_stale=ib["summary"].get("audit_stale", 0),
            identity_anomaly_count=ib["summary"].get("identity_anomaly_count", 0),
            decisions_stale=dv["progress"]["stale"],
            unmatched_decisions=dv["progress"]["unmatched"],
            verify_items=ib["summary"]["verify_items"],
            doubtful_items=ib["summary"]["doubtful_items"],
            coverage_exceptions=base["cov"]["queue_summary"]["active_total"],
            coverage_stale=base["cov"]["queue_summary"]["stale_total"],
            duplicate_candidates_pending=led["summary"]["duplicate_candidates_pending"],
            pending_reorg_reviews=int(base.get("pending_reorg_reviews") or 0),
        ),
        transactions=led["transactions"],
        allocations=led["allocations"],
    )
