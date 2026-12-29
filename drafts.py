"""WP4 争点核验表与单案由可编辑 Word 初稿引擎（首个试点：买卖合同货款纠纷 · 卖方代理）。

核心设计（依据 ADR-01 v2 第 3.5 节与 BOUNDARIES.md）：
1. 6 列争点核验表（build_issue_table）：
   - 聚焦买卖合同货款纠纷（卖方代理）4 个高频核心争点：
     I-01 约定价款及付款条件 / I-02 实际交付与签收 / I-03 已付金额及对应订单 / I-04 退货、抵扣与剩余款项；
     其余实质事实归入 I-99（其他待核事实），保证零静默遗漏；
   - 每行输出：争点、待核命题、四态性质（agr/occ/stmt_only/est）、支持来源（含上下文句供 4 级渐进展开）、
     反证/限定（自动聚合 WP2 未吸收限定语/双引擎分歧 + WP3 疑似重复凭证对 + 跨材料冲突）、处理状态；
   - 纯本地离线（无 case_facts）与模式 A（有 case_facts）双档可用。
2. 单案由可编辑 A4 Word 初稿（export_sales_draft_docx）：
   - 严格通过 `snapshot.resolve_case_snapshot(case, audience="external")` 读取对外安全快照，
     绝不混入内部冲突策略备注、律师批注、未入目录池或覆盖异常内部处置理由；
   - 显式 A4（210×297mm）+ 确定性 ZIP 封装（字节级 SHA-256 可复现）；
   - 存在未确认疑似重复凭证时严禁输出确定余额，强制标明待核闸口；
   - 接入 `exports.json` 内容指纹（`draft_fingerprint`），任何 OCR/旋转/裁决/交易归并/款项分配改动均立即标旧稿过期。
"""

import hashlib
import io
import json
import re
from datetime import datetime

from docx import Document
from docx.shared import Mm, Pt

import deliverables
import facts_export
import ledger
import snapshot

SALES_ISSUES = (
    ("I-01", "约定价款及付款条件"),
    ("I-02", "实际交付与签收"),
    ("I-03", "已付金额及对应订单"),
    ("I-04", "退货、抵扣与剩余款项"),
    ("I-99", "其他待核事实"),
)

_DELIVERY_RE = re.compile(r"交货|交付|发货|签收|收货|物流|运单|验收|入库|送货")
_DEDUCT_RE = re.compile(r"退货|退款|退回|抵扣|扣减|折抵|冲抵|违约金|质量|尾款|尚欠|余额|欠款|结算|对账")
_PAYMENT_RE = re.compile(r"付款|收款|转入|入账|回单|流水|已付|支付|汇款|定金|预付款|货款")
_CONTRACT_RE = re.compile(r"合同|协议|价款|总价|单价|约定|付款条件|付款期限|订单")


def _clean_external_prose(text):
    """仅规范化空白，绝不静默删字（保留“违约金/违约责任条款”等合法名词）。"""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _resolve_issue_catalog(case):
    """方向 2 模型优先：若 case_facts 已给出 issues[]（或 fact.issue_id），按全案由动态建争点；否则退回买卖合同模板。"""
    cf = case.get("case_facts") if isinstance(case.get("case_facts"), dict) else {}
    raw_issues = cf.get("issues") if isinstance(cf.get("issues"), list) else []
    catalog = []
    seen = set()
    for it in raw_issues:
        if not isinstance(it, dict):
            continue
        iid = str(it.get("id") or it.get("issue_id") or "").strip()
        title = str(it.get("title") or iid).strip()
        if iid and iid not in seen:
            seen.add(iid)
            catalog.append((iid, title))
    # 若仅 facts[] 带 issue_id 而未写顶层 issues[]，同样收集为模型争点
    for f in cf.get("facts") or []:
        iid = str(f.get("issue_id") or "").strip()
        if iid and iid not in seen:
            seen.add(iid)
            catalog.append((iid, iid))
    if catalog:
        if "I-99" not in seen:
            catalog.append(("I-99", "其他待核事实"))
        return tuple(catalog), "model", str(cf.get("cause") or "通用案件")
    return SALES_ISSUES, "fallback_heuristic", "买卖合同货款纠纷（卖方代理）"


def _short_hash(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _classify_fact_issue(fact):
    state = fact.get("state") or "occ"
    ftype = fact.get("t") or "other"
    title = str(fact.get("title") or "")
    rec_texts = " ".join(
        f"{r.get('nature', '')} {r.get('q', '')}" for r in (fact.get("raw_records") or fact.get("recs") or [])
    )
    joined = f"{title} {rec_texts}"

    if state == "agr" or ftype == "agree":
        return "I-01"
    if state == "est":
        return "I-04"
    if _DEDUCT_RE.search(title) and ("退" in title or "扣" in title or "余" in title or "尚欠" in title):
        return "I-04"
    if ftype == "pay" or _PAYMENT_RE.search(title):
        return "I-03"
    if ftype == "perf" or _DELIVERY_RE.search(joined):
        return "I-02"
    if _DEDUCT_RE.search(joined):
        return "I-04"
    if _CONTRACT_RE.search(joined):
        return "I-01"
    return "I-99"


def _build_source_ref_with_context(docs_by_id, doc_id, page, sids, regions, quote=""):
    doc = docs_by_id.get(doc_id) or {}
    dtitle = doc.get("title") or doc_id
    pg = int(page or 0)
    pg_spans = [s for s in (doc.get("spans") or []) if int(s.get("page") or 0) == pg]
    sid_set = set(sids or [])
    matched_idx = [idx for idx, s in enumerate(pg_spans) if s.get("id") in sid_set]
    first_idx = matched_idx[0] if matched_idx else 0
    last_idx = matched_idx[-1] if matched_idx else first_idx

    ctx_before = [
        str(pg_spans[i].get("text") or "").strip()
        for i in range(max(0, first_idx - 2), first_idx)
        if pg_spans and str(pg_spans[i].get("text") or "").strip()
    ]
    ctx_after = [
        str(pg_spans[i].get("text") or "").strip()
        for i in range(last_idx + 1, min(len(pg_spans), last_idx + 3))
        if pg_spans and str(pg_spans[i].get("text") or "").strip()
    ]
    para_lines = [
        str(pg_spans[i].get("text") or "").strip()
        for i in range(max(0, first_idx - 3), min(len(pg_spans), last_idx + 4))
        if pg_spans and str(pg_spans[i].get("text") or "").strip()
    ]
    eff_regions = list(regions or [])
    if not eff_regions and matched_idx:
        eff_regions = [list(pg_spans[i]["box"]) for i in matched_idx if pg_spans[i].get("box")]

    eff_quote = str(quote or "").strip()
    if not eff_quote and matched_idx:
        eff_quote = " ".join(str(pg_spans[i].get("text") or "").strip() for i in matched_idx).strip()

    return dict(
        doc=doc_id,
        doc_title=dtitle,
        profile=doc.get("profile") or "",
        page=pg,
        total_pages=int(doc.get("pages") or len(doc.get("refs") or []) or 1),
        label=f"{dtitle} P{pg + 1}",
        sids=list(sids or []),
        regions=eff_regions,
        quote=eff_quote[:160],
        context_before=ctx_before,
        context_after=ctx_after,
        paragraph_lines=para_lines,
    )


def _kind_label(kind):
    return {
        "agr": "约定 agr",
        "occ": "客观记载 occ",
        "stmt_only": "单方陈述 stmt_only",
        "est": "试算推定 est",
    }.get(kind, kind)


def _status_label(st):
    return {
        "verified": "已核",
        "pending": "待核",
        "pending_dedup": "待归并",
        "pending_allocation": "待定归属",
        "stale": "已过期需复核",
        "stmt_only": "单方陈述待补证",
    }.get(st, st)


def build_issue_table(case, *, case_dir=None, _base=None):
    """构建 6 列争点核验表（方向 2 模型争点优先，任意案由通用；无模型争点时退回买卖合同启发式模板）。"""
    base = _base if _base is not None else snapshot.build_shared_base(case, case_dir=case_dir)
    snap_int = snapshot.resolve_case_snapshot(case, audience="internal", _base=base, case_dir=case_dir)
    docs_by_id = {d["id"]: d for d in (case.get("docs") or [])}
    cov = base["cov"]
    led = base["led"]
    active_issues, catalog_source, cause_label = _resolve_issue_catalog(case)
    issue_titles = dict(active_issues)
    default_pay_issue = "I-03" if "I-03" in issue_titles else active_issues[0][0]
    default_bal_issue = "I-04" if "I-04" in issue_titles else active_issues[0][0]

    # 按 fact_id / doc 索引 WP2 覆盖异常（用于反证/限定列）
    exc_by_fact = {}
    exc_by_doc = {}
    for ex in cov["exceptions"]:
        if ex.get("fact_id"):
            exc_by_fact.setdefault(ex["fact_id"], []).append(ex)
        exc_by_doc.setdefault(ex["doc"], []).append(ex)

    # 按 voucher_id 索引 WP3 重复候选对
    dup_by_vid = {}
    for cand in led["duplicate_candidates"]:
        for vid in cand["vouchers"]:
            dup_by_vid.setdefault(vid, []).append(cand)

    rows = []
    fact_ids_in_ledger = set()

    # 1) 来自 WP3 资金账本的已确认/待归并交易事件（挂载至 I-03 或 I-04 退款）
    refs_by_tx = {}
    for ref in led["transaction_refs"]:
        refs_by_tx.setdefault(ref["transaction_id"], []).append(ref)
    allocs_by_tx = {}
    for al in led["allocations"]:
        allocs_by_tx.setdefault(al["transaction_id"], []).append(al)

    for tx in led["transactions"]:
        fact_ids_in_ledger.update(tx["fact_ids"])
        tx_refs = refs_by_tx.get(tx["transaction_id"]) or []
        tx_allocs = allocs_by_tx.get(tx["transaction_id"]) or []
        support_refs = [
            _build_source_ref_with_context(docs_by_id, r["doc"], r["page"], r["sids"], r["regions"], r["quote"])
            for r in tx_refs
        ]
        counter_items = []
        linked_pair_keys = []
        for vid in tx["voucher_ids"]:
            for cand in dup_by_vid.get(vid, []):
                if cand["status"] == "pending" and cand["pair_key"] not in linked_pair_keys:
                    linked_pair_keys.append(cand["pair_key"])
                    counter_items.append(
                        dict(
                            kind="duplicate_candidate",
                            pair_key=cand["pair_key"],
                            strength=cand["match_strength"],
                            text=f"疑似同笔交易（{'强匹配·同流水号' if cand['match_strength'] == 'strong' else '弱匹配·同日同额'}，{cand['amount_yuan']} 元）",
                            detail=cand["reason"],
                            docs=cand["docs"],
                        )
                    )
        # 挂载关联文档上的限定语/OCR 分歧异常
        for did in tx["docs"]:
            for ex in exc_by_doc.get(did, []):
                if ex["kind"] in ("unabsorbed_qualifier", "ocr_divergence", "ocr_blind_region"):
                    counter_items.append(
                        dict(
                            kind=ex["kind"],
                            exception_key=ex["key"],
                            text=ex["title"],
                            detail=ex["detail"],
                            source_ref=_build_source_ref_with_context(
                                docs_by_id, ex["doc"], ex["page"], [ex["sid"]] if ex.get("sid") else [], [ex["box"]] if ex.get("box") else [], ex.get("qualifier_clause") or ex.get("detail") or ""
                            ),
                        )
                    )

        is_refund = tx["direction"] == "refund"
        issue_id = default_bal_issue if is_refund else default_pay_issue
        if is_refund:
            prop = f"退款/冲正 {tx['amount_yuan']} 元" + (f"（{tx['occurred_at']}）" if tx["occurred_at"] else "")
            row_st = "pending_dedup" if tx["status"] == "pending_dedup" else "verified"
        else:
            alloc_desc = (
                "；已分配：" + "、".join(f"{a['obligation_title']} {a['amount_yuan']}元" for a in tx_allocs)
                if tx_allocs
                else ""
            )
            prop = (
                f"入账 {tx['amount_yuan']} 元"
                + (f"（{tx['occurred_at']}）" if tx["occurred_at"] else "")
                + (f" · 已归并 {tx['voucher_count']} 份凭证" if tx["voucher_count"] > 1 else "")
                + alloc_desc
            )
            if tx["status"] == "pending_dedup":
                row_st = "pending_dedup"
            elif tx["unallocated_fen"] > 0 and led["obligations"]:
                row_st = "pending_allocation"
            else:
                row_st = "verified"

        rows.append(
            dict(
                row_id=f"ROW-TX-{tx['transaction_id']}",
                issue_id=issue_id,
                issue_title=issue_titles[issue_id],
                proposition=prop,
                fact_kind="occ",
                fact_kind_label=_kind_label("occ"),
                support_refs=support_refs,
                counter_items=counter_items,
                status=row_st,
                status_label=_status_label(row_st),
                transaction_id=tx["transaction_id"],
                pair_key=linked_pair_keys[0] if linked_pair_keys else "",
                amount_fen=tx["amount_fen"],
                unallocated_fen=tx["unallocated_fen"],
                direction=tx["direction"],
            )
        )

    # 2) 单方陈述付款凭证（stmt_only，强制单列于 I-03，绝不混入已确认交易）
    for sv in led["stmt_only_vouchers"]:
        if sv["fact_id"]:
            fact_ids_in_ledger.add(sv["fact_id"])
        sref = _build_source_ref_with_context(docs_by_id, sv["doc"], sv["page"], sv["sids"], sv["regions"], sv["quote"])
        rows.append(
            dict(
                row_id=f"ROW-STMT-{sv['voucher_id']}",
                issue_id=default_pay_issue,
                issue_title=issue_titles[default_pay_issue],
                proposition=f"单方自述付款 {sv['amount_yuan']} 元（{sv['title']}，未计入已确认实付总额）",
                fact_kind="stmt_only",
                fact_kind_label=_kind_label("stmt_only"),
                support_refs=[sref],
                counter_items=[
                    dict(
                        kind="stmt_only_guard",
                        text="仅有单方陈述，无银行流水/回单佐证，不得直接抵扣货款",
                        detail=sv["quote"],
                        source_ref=sref,
                    )
                ],
                status="stmt_only",
                status_label=_status_label("stmt_only"),
                voucher_id=sv["voucher_id"],
                amount_fen=sv["amount_fen"],
            )
        )

    # 3) 来自 case_facts 的非交易命题（合同价款/交付签收/其他事实）
    if snap_int["facts"]:
        for f in snap_int["facts"]:
            if f["id"] in fact_ids_in_ledger:
                continue
            model_iid = str(f.get("issue_id") or "").strip()
            if model_iid and model_iid in issue_titles:
                issue_id = model_iid
                cls_source = "model"
            elif catalog_source == "model":
                issue_id = "I-99"
                cls_source = "model"
            else:
                issue_id = _classify_fact_issue(f)
                cls_source = "fallback_heuristic"
            fkind = "stmt_only" if f["stmt_only"] else (f["state"] or "occ")
            support_refs = [
                _build_source_ref_with_context(
                    docs_by_id, r["d"], r["page"], r["sids"], r["regions"], r["q"]
                )
                for r in f["raw_records"]
            ]
            counter_items = []
            # 挂接 WP2 同段/邻行限定语异常
            for ex in exc_by_fact.get(f["id"], []):
                counter_items.append(
                    dict(
                        kind=ex["kind"],
                        exception_key=ex["key"],
                        text=ex.get("qualifier_clause") or ex["title"],
                        detail=ex["detail"],
                        source_ref=_build_source_ref_with_context(
                            docs_by_id,
                            ex["doc"],
                            ex["page"],
                            [ex["sid"]] if ex.get("sid") else [],
                            [ex["box"]] if ex.get("box") else [],
                            ex.get("qualifier_clause") or ex.get("span_text") or "",
                        ),
                    )
                )
            # 挂接裁决冲突
            for adj in f["adjudication"]:
                if adj["state"] != "active":
                    counter_items.append(
                        dict(
                            kind="decision_conflict",
                            target_key=adj.get("target_key") or "",
                            text=adj.get("topic") or "存在跨材料分歧待裁决",
                            detail=adj.get("stale_reason") or adj.get("text") or "",
                        )
                    )
            if f["has_stale"]:
                st = "stale"
            elif f["stmt_only"]:
                st = "stmt_only"
            elif f["has_unresolved"] or counter_items:
                st = "pending"
            else:
                st = "verified"

            rows.append(
                dict(
                    row_id=f"ROW-FACT-{f['id']}",
                    issue_id=issue_id,
                    issue_title=issue_titles[issue_id],
                    classification_source=cls_source,
                    fact_id=f["id"],
                    proposition=f["title"],
                    fact_kind=fkind,
                    fact_kind_label=_kind_label(fkind),
                    support_refs=support_refs,
                    counter_items=counter_items,
                    loaded_warnings=f.get("loaded_warnings") or [],
                    status=st,
                    status_label=_status_label(st),
                )
            )
    else:
        # 纯本地离线兜底（无 case_facts 时从关键 items 填充争点表）
        for d in case.get("docs") or []:
            did = d["id"]
            for it in d.get("items") or []:
                if not it.get("key") and it.get("status") == "pending":
                    continue
                if d.get("profile") == "bank" and (it.get("values") or {}).get("amount"):
                    continue  # 已由 ledger 交易行承载
                fake_f = dict(state="occ", t="other", title=it.get("title") or it.get("text") or "")
                issue_id = _classify_fact_issue(fake_f)
                is_stmt = d.get("profile") in ("chat", "sms")
                fkind = "stmt_only" if is_stmt else "occ"
                sids = list(it.get("sids") or ([it["sid"]] if it.get("sid") else []))
                regs = list(it.get("regions") or ([it["box"]] if it.get("box") else []))
                sref = _build_source_ref_with_context(docs_by_id, did, it.get("page", 0), sids, regs, it.get("text") or "")
                counters = []
                if it.get("verify"):
                    counters.append(dict(kind="verify", text=it["verify"], detail=it.get("text") or "", source_ref=sref))
                st = "verified" if (it.get("status") == "confirmed" and not counters and not is_stmt) else ("stmt_only" if is_stmt else "pending")
                rows.append(
                    dict(
                        row_id=f"ROW-ITEM-{did}-{it['id']}",
                        issue_id=issue_id,
                        issue_title=issue_titles[issue_id],
                        proposition=f"{it.get('title') or ''}：{str(it.get('text') or '')[:80]}".strip("："),
                        fact_kind=fkind,
                        fact_kind_label=_kind_label(fkind),
                        support_refs=[sref],
                        counter_items=counters,
                        status=st,
                        status_label=_status_label(st),
                    )
                )

    # 4) 每项合同义务的试算余额行（挂在 I-04，严格标 est 并受 pending_dedup 闸口约束）
    for ob in led["obligations"]:
        ob_refs = [
            _build_source_ref_with_context(docs_by_id, r["doc"], r["page"], r["sids"], r["regions"], ob["title"])
            for r in (ob.get("source_refs") or [])
        ]
        bal_st = ob["balance_status"]
        if bal_st == "pending_dedup":
            prop = f"《{ob['title']}》余额试算：待核（约定 {ob['agreed_yuan']} 元，存在未确认疑似重复凭证）"
            row_st = "pending_dedup"
            counters = [dict(kind="balance_gate", text=ob["balance_note"], detail=ob["balance_note"])]
        elif bal_st == "pending_allocation":
            prop = (
                f"《{ob['title']}》余额试算：{ob['estimated_balance_yuan']} 元"
                f"（约定 {ob['agreed_yuan']} − 已分配 {ob['allocated_yuan']}；尚有未归属到账款）"
            )
            row_st = "pending_allocation"
            counters = [dict(kind="balance_gate", text=ob["balance_note"], detail=ob["balance_note"])]
        else:
            prop = (
                f"《{ob['title']}》按已确认分配口径试算余额：{ob['estimated_balance_yuan']} 元"
                f"（约定 {ob['agreed_yuan']} − 已分配 {ob['allocated_yuan']}）"
            )
            row_st = "pending"
            counters = [dict(kind="est_notice", text="试算值（est），请结合交付验收与付款条件最终核定", detail=ob["balance_note"])]

        rows.append(
            dict(
                row_id=f"ROW-BAL-{ob['obligation_id']}",
                issue_id=default_bal_issue,
                issue_title=issue_titles[default_bal_issue],
                obligation_id=ob["obligation_id"],
                proposition=prop,
                fact_kind="est",
                fact_kind_label=_kind_label("est"),
                support_refs=ob_refs,
                counter_items=counters,
                status=row_st,
                status_label=_status_label(row_st),
                estimated_balance_fen=ob["estimated_balance_fen"],
            )
        )

    # 按生效争点目录顺序排序
    order_rank = {iid: idx for idx, (iid, _) in enumerate(active_issues)}
    rows.sort(key=lambda r: (order_rank.get(r["issue_id"], 99), r["row_id"]))

    # 双凭证并排对账卡片数据（供前端一键点开）
    v_by_id = {r["voucher_id"]: r for r in led["transaction_refs"]}
    # 补充每个凭证的详细信息
    all_vouchers, _ = ledger.extract_vouchers_and_obligations(case, state=ledger.load_ledger_state(case_dir))
    v_detail = {v["voucher_id"]: v for v in all_vouchers}
    dedup_pairs = []
    for cand in led["duplicate_candidates"]:
        pair_vouchers = []
        for vid in cand["vouchers"]:
            vd = v_detail.get(vid) or {}
            ref = v_by_id.get(vid) or {}
            pair_vouchers.append(
                dict(
                    voucher_id=vid,
                    doc=vd.get("doc") or ref.get("doc") or "",
                    doc_title=vd.get("doc_title") or ref.get("doc_title") or "",
                    page=int(vd.get("page") or ref.get("page") or 0),
                    occurred_at=vd.get("occurred_at") or "",
                    amount_yuan=vd.get("amount_yuan") or cand["amount_yuan"],
                    bank_reference=vd.get("bank_reference") or "（未见流水号）",
                    counterparty=vd.get("counterparty") or "（未见户名）",
                    direction=vd.get("direction") or "in",
                    quote=vd.get("quote") or ref.get("quote") or "",
                    source_ref=_build_source_ref_with_context(
                        docs_by_id,
                        vd.get("doc") or ref.get("doc") or "",
                        vd.get("page") or ref.get("page") or 0,
                        vd.get("sids") or ref.get("sids") or [],
                        vd.get("regions") or ref.get("regions") or [],
                        vd.get("quote") or ref.get("quote") or "",
                    ),
                )
            )
        dedup_pairs.append({**cand, "voucher_details": pair_vouchers})

    issue_groups = []
    for iid, ititle in active_issues:
        grp_rows = [r for r in rows if r["issue_id"] == iid]
        if grp_rows or iid != "I-99":
            issue_groups.append(
                dict(
                    issue_id=iid,
                    title=ititle,
                    row_count=len(grp_rows),
                    pending_count=sum(1 for r in grp_rows if r["status"] != "verified"),
                    rows=grp_rows,
                )
            )

    return dict(
        schema="issue-table/1",
        cause_template=cause_label,
        catalog_source=catalog_source,
        case_id=case["id"],
        case_name=snap_int["case_name"],
        case_version=snap_int["case_version"],
        snapshot_revision=base["revision"],
        summary=dict(
            total_rows=len(rows),
            verified_rows=sum(1 for r in rows if r["status"] == "verified"),
            pending_rows=sum(1 for r in rows if r["status"] != "verified"),
            pending_duplicates=led["summary"]["duplicate_candidates_pending"],
            coverage_exceptions=cov["queue_summary"]["active_total"],
            coverage_stale=cov["queue_summary"]["stale_total"],
        ),
        issues=issue_groups,
        rows=rows,
        dedup_pairs=dedup_pairs,
        ledger_summary=led["summary"],
        obligations=led["obligations"],
        transactions=led["transactions"],
        allocations=led["allocations"],
        coverage=cov,
    )


def draft_fingerprint(case, *, case_dir=None, _base=None):
    """计算单案由可编辑 Word 初稿的确定性 16 位内容指纹（基于 external 快照 + 资金账本）。"""
    base = _base if _base is not None else snapshot.build_shared_base(case, case_dir=case_dir)
    ext = snapshot.resolve_case_snapshot(case, audience="external", _base=base, case_dir=case_dir)
    led = base["led"]
    canonical = dict(
        case_name=ext["case_name"],
        included_doc_revs=ext["included_doc_revs"],
        included_decision_states=ext["included_decision_states"],
        ledger_fp=ext["ledger_fp"],
        evidence_rows=[dict(code=r["code"], title=r["title"], pages=r["pages"], form=r["form"], purpose=r["purpose"]) for r in ext["evidence"]["rows"]],
        facts=[dict(id=f["id"], title=f["title"], state=f["state"], stmt_only=f["stmt_only"]) for f in ext["facts"]],
        obligations=[
            dict(id=o["obligation_id"], agreed=o["agreed_fen"], alloc=o["allocated_fen"], bal=o["estimated_balance_fen"], st=o["balance_status"])
            for o in led["obligations"]
        ],
    )
    return _short_hash(canonical)


def export_sales_draft_docx(case, *, case_dir=None, _base=None):
    """导出单案由（买卖合同货款纠纷 · 卖方代理）可编辑 A4 Word 初稿（严格通过 external 快照，字节级可复现）。"""
    base = _base if _base is not None else snapshot.build_shared_base(case, case_dir=case_dir)
    ext = snapshot.resolve_case_snapshot(case, audience="external", _base=base, case_dir=case_dir)
    led = base["led"]
    fp = draft_fingerprint(case, case_dir=case_dir, _base=base)
    gate = ext["pending_gate"]
    lsum = led["summary"]

    doc = deliverables._new_a4_doc(f"{ext['case_name']} · 民事起诉状初稿（买卖合同货款纠纷）")
    doc.add_heading("民 事 起 诉 状（卖方货款纠纷初稿）", level=1)
    doc.add_paragraph(
        f"案卷名称：{ext['case_name']} ｜ 版本：v{ext['case_version']} ｜ 内容指纹：{fp[:8]} ｜ 快照修订：{ext['revision'][:8]}"
    )

    if gate["has_pending_blockers"]:
        doc.add_paragraph(
            f"【律师终审签核闸口提示】当前尚有 {gate['pending_groups']} 组证据待核、"
            f"{gate['unresolved_conflicts']} 项跨材料分歧待裁决、{gate['stale_decisions']} 项过期裁决、"
            f"{gate.get('pending_duplicates', 0)} 组疑似重复付款凭证待确认。正式对外提交前请逐项核定并删除本提示。"
        )

    # 一、当事人信息
    doc.add_heading("一、当事人信息", level=2)
    parties = (case.get("case_facts") or {}).get("parties") or []
    if parties:
        for p in parties:
            doc.add_paragraph(f"• {p.get('role') or '当事人'}：{_clean_external_prose(p.get('name') or '')}（住所地及统一社会信用代码待律师核填）")
    else:
        doc.add_paragraph("原告（卖方）：[待律师核填全称、统一社会信用代码、住所地、法定代表人及联系方式]")
        doc.add_paragraph("被告（买方）：[待律师核填全称、统一社会信用代码、住所地、法定代表人及联系方式]")

    # 二、诉讼请求（严格受 pending_dedup 与 est 口径约束，绝不输出虚假确定余额）
    doc.add_heading("二、诉讼请求（初稿占位，待律师核定）", level=2)
    primary_ob = led["obligations"][0] if led["obligations"] else None
    if lsum["has_pending_duplicates"]:
        doc.add_paragraph(
            f"1. 请求判令被告向原告支付尚欠货款人民币 [待律师核定：卷内存在 {lsum['duplicate_candidates_pending']} 组疑似重复收款凭证尚未裁决，请完成对账后再填入确定诉请金额] 元；"
        )
    elif primary_ob and primary_ob["estimated_balance_fen"] is not None:
        doc.add_paragraph(
            f"1. 请求判令被告向原告支付尚欠货款人民币 {primary_ob['estimated_balance_yuan']} 元"
            f"（按合同约定 {primary_ob['agreed_yuan']} 元扣减本合同已分配实付款 {primary_ob['allocated_yuan']} 元试算，属 est 试算口径，请律师结合交付与付款条件最终核定）；"
        )
    else:
        doc.add_paragraph("1. 请求判令被告向原告支付尚欠货款人民币 [待律师核填] 元；")
    doc.add_paragraph("2. 请求判令被告支付逾期付款利息/违约金 [待律师按合同约定或 LPR 标准核算填列]；")
    doc.add_paragraph("3. 本案案件受理费、保全费等诉讼费用由被告承担。")

    # 三、事实与理由（四态严格区分，零越权评价词）
    doc.add_heading("三、事实与理由（草稿）", level=2)

    agr_facts = [f for f in ext["facts"] if f["state"] == "agr"]
    occ_facts = [f for f in ext["facts"] if f["state"] == "occ" and not f["stmt_only"]]
    stmt_facts = [f for f in ext["facts"] if f["stmt_only"]]

    doc.add_heading("（一）合同约定情况（约定条款，不作已发生事实）", level=3)
    if agr_facts:
        for f in agr_facts:
            cites = "、".join(dict.fromkeys(f"{r['d']} 第{r['page'] + 1}页" for r in f["raw_records"]))
            doc.add_paragraph(f"• 据 {cites} 约定：{_clean_external_prose(f['title'])}。")
    else:
        doc.add_paragraph("• [待律师补充合同签订时间、标的、价款及付款条件约定。]")

    doc.add_heading("（二）履行与交付情况", level=3)
    perf_facts = [f for f in occ_facts if _classify_fact_issue(f) == "I-02"]
    if perf_facts:
        for f in perf_facts:
            cites = "、".join(dict.fromkeys(f"{r['d']} 第{r['page'] + 1}页" for r in f["raw_records"]))
            doc.add_paragraph(f"• {_clean_external_prose(f['title'])}（依据：{cites}）。")
    else:
        doc.add_paragraph("• [待律师核对并补充实际交货、签收及验收事实。]")

    doc.add_heading("（三）已确认收付款、退款及款项分配明细", level=3)
    if lsum["has_pending_duplicates"]:
        doc.add_paragraph(
            f"当前卷内存在 {lsum['duplicate_candidates_pending']} 组疑似重复凭证尚未裁决，暂不输出已确认实付总额。"
        )
    else:
        doc.add_paragraph(
            f"截至本版快照，已确认正向入账合计 {lsum['confirmed_in_yuan']} 元，"
            f"退款/冲正合计 {lsum['confirmed_refund_yuan']} 元，净实付合计 {lsum['confirmed_net_paid_yuan']} 元"
            f"（其中已分配至合同 {lsum['total_allocated_yuan']} 元，未确认归属 {lsum['total_unallocated_yuan']} 元）。"
        )

    if ext["transactions"]:
        tbl = doc.add_table(rows=1, cols=6)
        tbl.style = "Table Grid"
        for idx, h in enumerate(["交易编号", "日期", "方向", "金额（元）", "来源凭证及参考号", "已分配/未归属（元）"]):
            tbl.rows[0].cells[idx].text = h
        for tx in ext["transactions"]:
            row = tbl.add_row().cells
            row[0].text = tx["transaction_id"]
            row[1].text = tx["occurred_at"] or "未载明"
            row[2].text = "退款/冲正" if tx["direction"] == "refund" else ("支出" if tx["direction"] == "out" else "入账")
            row[3].text = tx["amount_yuan"]
            ref_txt = "、".join(tx["docs"]) + (f"（参考号：{tx['bank_reference']}）" if tx["bank_reference"] else "")
            row[4].text = ref_txt + (" [待归并]" if tx["status"] == "pending_dedup" else "")
            row[5].text = (
                "不适用"
                if tx["direction"] == "refund"
                else f"已分 {ledger.format_fen(tx['allocated_fen'])} / 未分 {ledger.format_fen(tx['unallocated_fen'])}"
            )
        deliverables._style_docx_table(tbl, [24, 22, 16, 22, 48, 34])

    if stmt_facts or led["stmt_only_vouchers"]:
        doc.add_paragraph(
            "【单方陈述标注】以下内容仅见于单方沟通记录，未计入上述已确认收款总额，是否援引须由承办律师自行判断："
        )
        for sf in stmt_facts:
            cites = "、".join(dict.fromkeys(f"{r['d']} 第{r['page'] + 1}页" for r in sf["raw_records"]))
            doc.add_paragraph(f"  - 单方陈述：{_clean_external_prose(sf['title'])}（{cites}）")

    doc.add_heading("（四）款项余额试算说明（est）", level=3)
    if led["obligations"]:
        for ob in led["obligations"]:
            doc.add_paragraph(
                f"• 《{_clean_external_prose(ob['title'])}》：约定 {ob['agreed_yuan']} 元，"
                f"本合同已分配实付 {ob['allocated_yuan']} 元，试算余额 {ob['estimated_balance_yuan']} 元"
                f"（口径说明：{ob['balance_note']}）。"
            )
    else:
        doc.add_paragraph("• 暂未提取到合同约定金额，余额试算待律师补充合同金额后生成。")

    # 四、同源证据清单摘要
    doc.add_heading("四、同源拟提交证据摘要", level=2)
    if ext["evidence"]["rows"]:
        for r in ext["evidence"]["rows"]:
            doc.add_paragraph(f"• {r['code']}《{r['title']}》（{r['form']}，共 {r['pages']} 页）— {r['purpose']}")
    else:
        doc.add_paragraph("• 暂无纳入对外目录的证据组。")

    doc.add_paragraph("")
    doc.add_paragraph("此致")
    doc.add_paragraph("________人民法院")
    doc.add_paragraph("具状人（签章）：________________        日期：______年____月____日")
    doc.add_paragraph(
        "（本初稿由「理卷 · Folio」基于当前案卷对外快照辅助生成，仅作承办律师起草参考，不构成法律结论；"
        "脱离工作台后不自动同步更新，最终提交内容由承办律师独立审定签核。）"
    )

    buf = io.BytesIO()
    doc.save(buf)
    return facts_export._normalize_docx_zip(buf.getvalue())
