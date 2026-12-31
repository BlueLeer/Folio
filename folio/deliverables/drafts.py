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
import json
import re

from folio.core import config as core
from folio.core import doc_refs
from folio.deliverables import issue_templates
from folio.reading import chat_summary
from folio.trust import coverage
from folio.trust import ledger
from folio.trust import scope_guard
from folio.trust import snapshot

SALES_ISSUES = issue_templates.SALES_ISSUES
GENERIC_ISSUES = issue_templates.GENERIC_ISSUES
LABOR_TERMINATION_ISSUES = issue_templates.LABOR_TERMINATION_ISSUES


def resolve_case_cause_profile(case):
    return scope_guard.resolve_cause_profile(case)


def assert_sales_draft_allowed(case):
    return scope_guard.assert_sales_draft_allowed(case)


def _clean_external_prose(text):
    """仅规范化空白，绝不静默删字（保留“违约金/违约责任条款”等合法名词）。"""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _resolve_issue_catalog(case):
    """按严格优先级解析生效争点目录：
    1) 律师显式选定的专项模板（如劳动争议·解除争议）优先作为主骨架，模型额外争点与律师自建争点追加保留；
    2) 未选专项模板时，模型在 case_facts 中给出的动态 issues[] 优先（含律师自建 custom_issues）；
    3) 确认适用「买卖合同（卖方代理）」时使用买卖合同争点模板；
    4) 未知案由及未选解除争议的劳动争议一律使用通用争点目录，绝不误套专用模板。
    """
    prof = resolve_case_cause_profile(case)
    cf = case.get("case_facts") if isinstance(case.get("case_facts"), dict) else {}
    raw_issues = cf.get("issues") if isinstance(cf.get("issues"), list) else []
    custom_issues = case.get("custom_issues") if isinstance(case.get("custom_issues"), list) else []
    catalog = []
    seen = set()

    def _append(iid, title):
        iid = str(iid or "").strip()
        title = str(title or iid).strip()
        if iid and iid not in seen:
            seen.add(iid)
            catalog.append((iid, title))

    # 1) 显式选定劳动合同解除争议专项模板 → 模板优先于模型建议与规则，且追加保留模型额外争点
    if prof.get("labor_termination_enabled"):
        for iid, title in LABOR_TERMINATION_ISSUES:
            if iid != "L-99":
                _append(iid, title)
        for it in raw_issues:
            if isinstance(it, dict):
                _append(it.get("id") or it.get("issue_id"), it.get("title"))
        for ci in custom_issues:
            if isinstance(ci, dict):
                _append(ci.get("id"), ci.get("title"))
        _append("L-99", "其他待核事实")
        return tuple(catalog), "labor_termination", prof["display_label"], prof

    # 2) 模型动态 issues[]（任意案由通用）
    for it in raw_issues:
        if isinstance(it, dict):
            _append(it.get("id") or it.get("issue_id"), it.get("title"))
    for f in cf.get("facts") or []:
        if isinstance(f, dict) and f.get("issue_id"):
            _append(f.get("issue_id"), f.get("issue_id"))

    if catalog:
        for ci in custom_issues:
            if isinstance(ci, dict):
                _append(ci.get("id"), ci.get("title"))
        _append("I-99", "其他待核事实")
        return tuple(catalog), "model", prof["display_label"], prof

    # 3) 已确认买卖合同（卖方代理）模板
    if prof["sales_draft_allowed"]:
        for iid, title in SALES_ISSUES:
            if iid != "I-99":
                _append(iid, title)
        for ci in custom_issues:
            if isinstance(ci, dict):
                _append(ci.get("id"), ci.get("title"))
        _append("I-99", "其他待核事实")
        return tuple(catalog), "sales_template", prof["display_label"], prof

    # 4) 通用目录（未知案由及未选解除争议的劳动争议）
    for iid, title in GENERIC_ISSUES:
        if iid != "G-99":
            _append(iid, title)
    for ci in custom_issues:
        if isinstance(ci, dict):
            _append(ci.get("id"), ci.get("title"))
    _append("G-99", "其他待核事实")
    return tuple(catalog), "generic", prof["display_label"], prof


def _short_hash(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


_BOILERPLATE_ISSUE_TITLE_RE = re.compile(
    r"^(合同签订注意|合同依据|合同附则|合同生效与废止|合同续订条件|合同终止条款|解除通知内容|附件|保证|主体信息|签字盖章要求)$"
)
_PURE_SECTION_HEADING_RE = re.compile(r"^第[一二三四五六七八九十百千万\d]+[条章节款]\s*[\u4e00-\u9fff（）()、：:]{0,16}$")
_BOILERPLATE_BODY_RE = re.compile(
    r"(劳动合同签订注意事项|依照《中华人民共和国.*规定.*共同遵守|本合同生效后，?以前的劳动合同一律作废|甲乙双方应保证向对方提供.*真实、?有效|签订劳动合同书时，?甲方应加)"
)
def _is_boilerplate_issue_item(title, text):
    """过滤纯格式条款标题、注意事项与极短碎片，避免无实质争议的模板句淹没争点表。"""
    t = str(title or "").strip()
    body = re.sub(r"\s+", "", str(text or "").strip())
    if len(body) < 8:
        return True
    if _PURE_SECTION_HEADING_RE.fullmatch(body):
        return True
    if _BOILERPLATE_BODY_RE.search(body):
        return True
    if _BOILERPLATE_ISSUE_TITLE_RE.fullmatch(t) and len(body) < 42:
        return True
    return False


def _classify_fact_issue(fact, issue_titles=None, template_id=None):
    return issue_templates.classify_fact_for_template(fact, template_id or "", issue_titles=issue_titles)


def _row_source_anchor_and_rev(docs_by_id, support_refs, fallback_id=""):
    """计算争点行的稳定来源锚点键与底层原文版本（仅依赖原件页+span+原文，绝不与模型/律师改归后的争点编号耦合）。"""
    anchor_items = []
    text_items = []
    for sr in support_refs or []:
        did = sr.get("doc") or ""
        pg = int(sr.get("page") or 0)
        doc = docs_by_id.get(did) or {}
        refs = doc.get("refs") or []
        if 0 <= pg < len(refs) and isinstance(refs[pg], (list, tuple)) and len(refs[pg]) >= 2:
            src_inst, src_pg = str(refs[pg][0]), int(refs[pg][1])
        else:
            src_inst, src_pg = did, pg
        sids = sorted(set(str(s) for s in (sr.get("sids") or []) if s))
        anchor_items.append((src_inst, src_pg, tuple(sids)))
        by_sid = {s.get("id"): str(s.get("text") or "") for s in (doc.get("spans") or []) if int(s.get("page") or 0) == pg}
        live_texts = [re.sub(r"\s+", "", by_sid.get(sid, "")) for sid in sids] if sids else [re.sub(r"\s+", "", sr.get("quote") or "")]
        text_items.append(dict(src_inst=src_inst, src_pg=src_pg, sids=sids, texts=live_texts))
    anchor_items.sort()
    text_items.sort(key=lambda x: (x["src_inst"], x["src_pg"], tuple(x["sids"])))
    anchor_key = (
        "ANC-" + _short_hash(anchor_items)
        if anchor_items
        else f"ROW-{fallback_id}"
    )
    text_rev = _short_hash(text_items) if text_items else ""
    return anchor_key, text_rev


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
        "agr": "约定",
        "occ": "客观记载",
        "stmt_only": "单方陈述",
        "est": "试算推定",
    }.get(kind, kind)


def _status_label(st):
    return {
        "located": "已定位，未人工核对",
        "source_verified": "已核对原文",
        "adopted": "律师采信",
        "verified": "已核对原文",
        "pending": "待核",
        "pending_dedup": "待归并",
        "pending_allocation": "待定归属",
        "stale": "已过期需复核",
        "stmt_only": "单方陈述待补证",
    }.get(st, st)


def _confirmed_item_pairs(case):
    """提取 confirmations 审计流水中可核验的律师确认 (doc_id, item_id) 集合。"""
    pairs = set()
    for cf in case.get("confirmations") or []:
        if not isinstance(cf, dict):
            continue
        ttype = cf.get("target_type")
        if ttype == "item" and cf.get("target_id"):
            pairs.add((str(cf.get("doc") or ""), str(cf["target_id"])))
        elif ttype == "doc" and cf.get("target_id"):
            did = str(cf["target_id"])
            for iid in cf.get("items") or []:
                pairs.add((did, str(iid)))
    return pairs


def _item_human_verified(case, doc, it, confirmed_pairs):
    """校验单条摘录是否具有可核验且未过期的人工核对记录（绝不把机器默认状态误当人工已核）。"""
    if not it or it.get("status") != "confirmed" or it.get("recheck") or it.get("verify"):
        return False
    hv = it.get("human_verified")
    if isinstance(hv, dict) and hv.get("status"):
        from folio.reading import reading

        cur_anc = reading.build_item_source_anchor(case, doc, it)
        if hv.get("content_fp") and hv["content_fp"] != cur_anc["content_fp"]:
            return False
        return True
    if it.get("verified"):
        return True
    did = str(doc.get("id") or "")
    iid = str(it.get("id") or "")
    return (did, iid) in confirmed_pairs or ("", iid) in confirmed_pairs


def _row_verification_rev(case, docs_by_id, support_refs, proposition=""):
    """计算争点行的细粒度来源内容版本指纹（底层 OCR/页映射变动即自动失效）。"""
    src_entries = []
    for sr in support_refs or []:
        did = sr.get("doc") or ""
        pg = int(sr.get("page") or 0)
        doc = docs_by_id.get(did) or {}
        refs = doc.get("refs") or []
        if 0 <= pg < len(refs) and isinstance(refs[pg], (list, tuple)) and len(refs[pg]) >= 2:
            src_inst, src_pg = str(refs[pg][0]), int(refs[pg][1])
        else:
            src_inst, src_pg = did, pg
        sids = sorted(set(str(s) for s in (sr.get("sids") or []) if s))
        by_sid = {s.get("id"): str(s.get("text") or "") for s in (doc.get("spans") or []) if int(s.get("page") or 0) == pg}
        live_texts = [re.sub(r"\s+", "", by_sid.get(sid, "")) for sid in sids] if sids else [re.sub(r"\s+", "", sr.get("quote") or "")]
        src_entries.append(dict(src_inst=src_inst, src_pg=src_pg, sids=sids, texts=live_texts))
    src_entries.sort(key=lambda x: (x["src_inst"], x["src_pg"], tuple(x["sids"])))
    return _short_hash(dict(sources=src_entries, prop=re.sub(r"\s+", "", str(proposition or ""))))


def _refs_underlying_human_verified(case, docs_by_id, confirmed_pairs, support_refs):
    """检查争点行关联的所有来源摘录是否均已由律师在阅卷层可核验地确认过原文。"""
    if not support_refs:
        return False
    for sr in support_refs:
        doc = docs_by_id.get(sr.get("doc") or "")
        if not doc:
            return False
        pg = int(sr.get("page") or 0)
        sids = set(str(s) for s in (sr.get("sids") or []) if s)
        page_items = [it for it in (doc.get("items") or []) if int(it.get("page") or 0) == pg]
        if sids:
            matching = [
                it for it in page_items
                if set(str(s) for s in (it.get("sids") or ([it["sid"]] if it.get("sid") else [])) if s) & sids
            ]
        else:
            matching = page_items
        if not matching or not any(_item_human_verified(case, doc, it, confirmed_pairs) for it in matching):
            return False
    return True


def _resolve_row_verification(
    case,
    docs_by_id,
    confirmed_pairs,
    row_verifications,
    *,
    row_id,
    support_refs,
    proposition,
    fact_kind,
    base_blocker="",
    has_active_adopt=False,
    item_verified_override=None,
):
    """统一计算单行三态核验结果：严格分离「已定位 / 已核对原文 / 律师采信」，绝不自动标已核。"""
    is_stmt = fact_kind == "stmt_only"
    ver_rev = _row_verification_rev(case, docs_by_id, support_refs, proposition)
    saved_rv = row_verifications.get(row_id) if isinstance(row_verifications, dict) else None
    rv_active = bool(isinstance(saved_rv, dict) and saved_rv.get("content_rev") == ver_rev and saved_rv.get("stage") in ("source_verified", "adopted"))
    rv_stale = bool(isinstance(saved_rv, dict) and saved_rv.get("stage") in ("source_verified", "adopted") and saved_rv.get("content_rev") != ver_rev)

    if item_verified_override is not None:
        underlying_sv = bool(item_verified_override)
    else:
        underlying_sv = _refs_underlying_human_verified(case, docs_by_id, confirmed_pairs, support_refs)

    source_verified = bool((rv_active and saved_rv["stage"] in ("source_verified", "adopted")) or underlying_sv)
    # 单方陈述（stmt_only）与试算推定值（est）均绝不允许升级为客观「律师采信」
    lawyer_adopted = False if (is_stmt or fact_kind == "est") else bool((rv_active and saved_rv["stage"] == "adopted") or has_active_adopt)

    if rv_stale or base_blocker == "stale":
        stage = "stale"
        vlabel = "原核对因证据变动已失效"
        status = "stale"
        slabel = _status_label("stale")
    elif base_blocker == "pending_dedup":
        stage = "adopted" if lawyer_adopted else ("source_verified" if source_verified else "located")
        vlabel = "律师采信" if lawyer_adopted else ("已核对原文" if source_verified else "已定位，未人工核对")
        status = "pending_dedup"
        slabel = _status_label("pending_dedup")
    elif base_blocker == "pending_allocation":
        stage = "adopted" if lawyer_adopted else ("source_verified" if source_verified else "located")
        vlabel = "律师采信" if lawyer_adopted else ("已核对原文" if source_verified else "已定位，未人工核对")
        status = "pending_allocation"
        slabel = _status_label("pending_allocation")
    elif is_stmt:
        # 单方陈述即使核对过原图，也绝不升级为客观已证实事实或律师采信，始终保留单方陈述性质
        stage = "source_verified" if source_verified else "located"
        if source_verified:
            vlabel = "已核对原文（单方陈述，未升级采信）"
            slabel = "单方陈述（已核对原文）"
        else:
            vlabel = "已定位，未人工核对（单方陈述）"
            slabel = "单方陈述待补证"
        status = "stmt_only"
    elif base_blocker == "pending":
        stage = "adopted" if lawyer_adopted else ("source_verified" if source_verified else "located")
        vlabel = "律师采信" if lawyer_adopted else ("已核对原文" if source_verified else "已定位，未人工核对")
        status = "pending"
        slabel = _status_label("pending")
    elif lawyer_adopted:
        stage = "adopted"
        vlabel = "律师采信"
        status = "adopted"
        slabel = _status_label("adopted")
    elif source_verified:
        stage = "source_verified"
        vlabel = "已核对原文"
        status = "source_verified"
        slabel = _status_label("source_verified")
    else:
        stage = "located"
        vlabel = "已定位，未人工核对"
        status = "located"
        slabel = _status_label("located")

    return dict(
        status=status,
        status_label=slabel,
        located=bool(support_refs),
        source_verified=source_verified,
        lawyer_adopted=lawyer_adopted,
        verification_stale=rv_stale,
        verification_stage=stage,
        verification_label=vlabel,
        verification_rev=ver_rev,
    )


_GLOBAL_ONLY_AUDIT_RULES = {"id_ocr_anomaly", "patient_name_check", "photo_contract_group"}
_REAL_COUNTER_KINDS = {"decision_conflict", "unabsorbed_qualifier", "verify", "recheck"}


def _build_pending_pool_and_bind(case, base, rows, active_issues, issue_titles, ref_idx):
    """基于 build_shared_base 单次结果构造全案唯一待核事项池，并按物理锚点生成争点归属引用（跨争点只计 1 次）。"""
    valid_issue_ids = {iid for iid, _ in active_issues}
    order_rank = {iid: idx for idx, (iid, _) in enumerate(active_issues)}
    catch_alls = {"G-99", "I-99", "L-99"}

    fact_to_issues = {}
    sid_to_issues = {}
    doc_page_to_issues = {}
    for r in rows:
        iid = r.get("issue_id") or ""
        if iid not in valid_issue_ids:
            continue
        fid = str(r.get("fact_id") or "").strip()
        if fid:
            fact_to_issues.setdefault(fid, set()).add(iid)
        for sr in r.get("support_refs") or []:
            did = str(sr.get("doc") or "").strip()
            pg = int(sr.get("page") or 0)
            if did:
                doc_page_to_issues.setdefault((did, pg), set()).add(iid)
            for sid in sr.get("sids") or []:
                if sid:
                    sid_to_issues.setdefault(str(sid), set()).add(iid)

    def _sort_issues(iid_set):
        clean = [x for x in iid_set if x in valid_issue_ids]
        substantive = [x for x in clean if x not in catch_alls]
        picked = substantive or clean
        return sorted(set(picked), key=lambda x: order_rank.get(x, 999))

    def _bind_issue_scope(*, linked_issue_id="", fact_id="", rule_id="", kind="", targets=()):
        if linked_issue_id and linked_issue_id in valid_issue_ids:
            return "issue", linked_issue_id, [linked_issue_id], "manual_link"
        if rule_id in _GLOBAL_ONLY_AUDIT_RULES or kind in ("doc_truncated", "reorg_review", "unmatched_decision"):
            return "global", "", [], "global_rule"
        if fact_id and fact_to_issues.get(fact_id):
            iids = _sort_issues(fact_to_issues[fact_id])
            if len(iids) == 1:
                return "issue", iids[0], iids, "fact"
            if len(iids) >= 2:
                return "cross_issue", "", iids, "fact"
        hit_issues = set()
        for tg in targets or ():
            res = doc_refs.resolve_target(ref_idx, tg)
            if not res or res.get("status") not in ("active", "ignored"):
                continue
            tg_hits = set()
            for sid in res.get("sids") or []:
                tg_hits.update(sid_to_issues.get(str(sid), ()))
            if not tg_hits:
                tg_hits.update(doc_page_to_issues.get((res["doc"], int(res.get("page") or 0)), ()))
            hit_issues.update(tg_hits)
        iids = _sort_issues(hit_issues)
        if len(iids) == 1:
            return "issue", iids[0], iids, "target_anchor"
        if len(iids) >= 2:
            return "cross_issue", "", iids, "target_anchor"
        return "global", "", [], "unmatched"

    pool = []
    seen_ids = set()
    seen_high_read = set()

    def _push(entry):
        bid = entry["blocker_id"]
        if bid in seen_ids:
            return
        seen_ids.add(bid)
        scope, primary_iid, rel_iids, bsrc = _bind_issue_scope(
            linked_issue_id=entry.get("linked_issue_id") or "",
            fact_id=entry.get("fact_id") or "",
            rule_id=entry.get("rule_id") or "",
            kind=entry.get("kind") or "",
            targets=entry.get("targets") or [],
        )
        entry["scope"] = scope
        entry["primary_issue_id"] = primary_iid
        entry["related_issue_ids"] = rel_iids
        entry["related_issue_titles"] = [issue_titles.get(x, x) for x in rel_iids]
        entry["binding_source"] = bsrc
        entry["is_cross_issue"] = scope == "cross_issue"
        pool.append(entry)

    # 1) 重整人工成果失效/未匹配差异（全局高优）
    for rev in case.get("reorg_manual_review") or []:
        if not isinstance(rev, dict) or rev.get("resolved"):
            continue
        rid = str(rev.get("review_id") or "")
        tgs = (
            doc_refs.project_targets(
                ref_idx,
                [dict(doc=rev.get("doc") or "", page=int(rev.get("page") or 0), item=rev.get("item_id") or "", title=rev.get("doc_title") or "")],
            )
            if rev.get("doc")
            else []
        )
        _push(
            dict(
                blocker_id=f"REORG:{rid}",
                source="reorg",
                kind="reorg_review",
                rule_id="reorg_manual_review",
                priority="high",
                state=rev.get("status") or "invalidated",
                stale=rev.get("status") == "invalidated",
                topic=f"{rev.get('op_label') or '人工成果'} · {rev.get('doc_title') or '全卷'}",
                text=rev.get("reason") or "",
                targets=tgs,
                review_id=rid,
            )
        )

    # 2) case_facts 跨材料冲突（来自 base["dv"]）+ 未匹配历史裁决
    dv = base.get("dv") or {}
    for t in dv.get("targets") or []:
        dec = t.get("decision")
        if dec and dec.get("state") == "active":
            continue
        tgs = doc_refs.project_targets(
            ref_idx,
            t.get("targets")
            or [
                dict(doc=o["doc"], page=o.get("page", 0), item=o.get("item", ""), sids=o.get("sids") or [], regions=o.get("regions") or [], title=o.get("doc_title") or o["doc"])
                for o in (t.get("options") or [])
            ],
        )
        _push(
            dict(
                blocker_id=f"DEC:{t['target_key']}",
                source="decision",
                kind=t.get("kind") or "conflict",
                rule_id=t.get("kind") or "decision_conflict",
                priority="high",
                state="stale" if (dec and dec.get("stale")) else "pending",
                stale=bool(dec and dec.get("stale")),
                stale_reason=(dec or {}).get("stale_reason") or "",
                fact_id=t.get("fact_id") or "",
                target_key=t["target_key"],
                fingerprint=t.get("fingerprint") or "",
                topic=t.get("topic") or "跨材料分歧待核",
                text=t.get("text") or "",
                targets=tgs,
            )
        )
    for u in dv.get("unmatched") or []:
        did = str(u.get("decision_id") or "")
        _push(
            dict(
                blocker_id=f"UNMATCHED:{did}",
                source="decision",
                kind="unmatched_decision",
                rule_id="unmatched_decision",
                priority="high",
                state="unmatched",
                stale=True,
                topic=f"未匹配历史裁决 · {u.get('topic') or did}",
                text=u.get("stale_reason") or "历史裁决未能匹配当前事实，请人工复核。",
                targets=[],
            )
        )

    # 3) 规则型跨材料待核提醒（复用 base["ib"]["audit_items"]，绝不重复调 reconcile_audit_checks）
    for a in (base.get("ib") or {}).get("audit_items") or []:
        if not a.get("is_unhandled"):
            continue
        _push(
            dict(
                blocker_id=f"AUD:{a['id']}",
                source="audit",
                kind=a.get("kind") or "audit",
                rule_id=a.get("rule_id") or "",
                priority="high" if (a.get("stale") or a.get("is_identity_anomaly")) else "normal",
                state=a.get("state") or "pending",
                stale=bool(a.get("stale")),
                stale_reason=a.get("stale_reason") or "",
                audit_id=a["id"],
                fingerprint=a.get("fingerprint") or "",
                topic=a.get("topic") or "规则提醒",
                text=a.get("text") or "",
                targets=a.get("targets") or [],
            )
        )

    # 4) 疑似同笔待核凭证对（来自 base["led"]）
    led = base.get("led") or {}
    v_by_id = {v["voucher_id"]: v for v in (led.get("transaction_refs") or [])}
    for cand in led.get("duplicate_candidates") or []:
        if cand.get("status") != "pending":
            continue
        cand_tgs = []
        for vid in cand.get("vouchers") or []:
            vr = v_by_id.get(vid)
            if vr and vr.get("doc"):
                cand_tgs.append(
                    dict(
                        doc=vr["doc"],
                        page=int(vr.get("page") or 0),
                        sids=list(vr.get("sids") or []),
                        regions=list(vr.get("regions") or []),
                        title=vr.get("doc_title") or vr["doc"],
                        role="疑似同笔凭证",
                    )
                )
        _push(
            dict(
                blocker_id=f"DEDUP:{cand['pair_key']}",
                source="ledger",
                kind="duplicate_candidate",
                rule_id="duplicate_voucher_pair",
                priority="high",
                state="pending",
                stale=False,
                pair_key=cand["pair_key"],
                topic=f"疑似同笔凭证 · {cand.get('amount_yuan', '')} 元",
                text=cand.get("reason") or "",
                targets=doc_refs.project_targets(ref_idx, cand_tgs),
            )
        )

    # 5) 高优结构性原图待辨异常（来自 base["cov"]，不含常规低置信度字迹碎片；保留人工 linked_issue_id）
    for ex in (base.get("cov") or {}).get("exceptions") or []:
        if ex.get("source_layer") != "structural" or ex.get("kind") == "ocr_low_confidence":
            continue
        sig = (ex.get("doc") or "", int(ex.get("page") or 0), ex.get("sid") or ex.get("key") or "")
        seen_high_read.add(sig)
        tg_list = doc_refs.project_targets(
            ref_idx,
            [
                dict(
                    doc=ex.get("doc") or "",
                    page=int(ex.get("page") or 0),
                    sids=[ex["sid"]] if ex.get("sid") and ex.get("kind") != "ocr_blind_region" else [],
                    regions=[ex["box"]] if ex.get("box") else [],
                    src=ex.get("src"),
                    title=ex.get("doc_title") or ex.get("doc") or "",
                )
            ],
        )
        _push(
            dict(
                blocker_id=f"COV:{ex['key']}",
                source="coverage",
                kind=ex.get("kind") or "coverage",
                rule_id=ex.get("kind") or "coverage",
                priority=ex.get("priority") or "high",
                state="stale" if ex.get("stale") else "pending",
                stale=bool(ex.get("stale")),
                stale_reason=ex.get("stale_reason") or "",
                coverage_key=ex["key"],
                content_rev=ex.get("content_rev") or "",
                linked_issue_id=ex.get("linked_issue_id") or "",
                topic=ex.get("title") or "原图待辨",
                text=ex.get("detail") or "",
                targets=tg_list,
            )
        )

    # 6) 材料级律师主动留疑 / 原文待辨 / 原文变动复核（绝不被低置信度抵消）
    for d in case.get("docs") or []:
        if d.get("ignored"):
            continue
        did = d["id"]
        for it in d.get("items") or []:
            if not it.get("verify") and it.get("status") != "doubtful" and not it.get("recheck"):
                continue
            pg_i = int(it.get("page") or 0)
            sig = (did, pg_i, it.get("sid") or it.get("id") or "")
            if sig in seen_high_read:
                continue
            seen_high_read.add(sig)
            tg = doc_refs.make_target(ref_idx, d, item=it)
            lbl = "主动留疑" if it.get("status") == "doubtful" else ("原文已改待复核" if it.get("recheck") else "原文待辨")
            _push(
                dict(
                    blocker_id=f"ITEM:{did}:{it['id']}",
                    source="item",
                    kind="item_doubtful" if it.get("status") == "doubtful" else "item_verify",
                    rule_id="item_review",
                    priority="high",
                    state="stale" if it.get("recheck") else "pending",
                    stale=bool(it.get("recheck")),
                    topic=f"{lbl} · {ref_idx.doc_label(d)} · {it.get('title') or '摘录'}",
                    text=it.get("verify") or it.get("reorg_notice") or str(it.get("text") or "")[:120],
                    targets=[tg] if tg else [],
                )
            )

    by_issue = {iid: [] for iid, _ in active_issues}
    global_blockers = []
    for b in pool:
        if b["scope"] == "global":
            global_blockers.append(b)
        else:
            for iid in b["related_issue_ids"]:
                if iid in by_issue:
                    by_issue[iid].append(b)

    pending_summary = dict(
        total_unique=len(pool),
        issue_bound_unique=sum(1 for b in pool if b["scope"] == "issue"),
        cross_issue_unique=sum(1 for b in pool if b["scope"] == "cross_issue"),
        global_unique=len(global_blockers),
        reorg_reviews=sum(1 for b in pool if b["source"] == "reorg"),
        by_issue={iid: len(lst) for iid, lst in by_issue.items()},
    )
    return pool, by_issue, global_blockers, pending_summary


def build_issue_table(case, *, case_dir=None, _base=None):
    """构建 6 列争点核验表（方向 2 模型争点优先，任意案由通用；无模型争点时退回买卖合同启发式模板）。"""
    base = _base if _base is not None else snapshot.build_shared_base(case, case_dir=case_dir)
    snap_int = snapshot.resolve_case_snapshot(case, audience="internal", _base=base, case_dir=case_dir)
    docs_by_id = {d["id"]: d for d in (case.get("docs") or [])}
    cov = base["cov"]
    led = base["led"]
    active_issues, catalog_source, cause_label, cause_profile = _resolve_issue_catalog(case)
    issue_titles = dict(active_issues)
    tpl_spec = issue_templates.get_template(
        "labor_termination"
        if catalog_source == "labor_termination"
        else ("sales_seller" if catalog_source == "sales_template" else "generic")
    )
    default_pay_issue = (
        tpl_spec["pay_issue"]
        if tpl_spec["pay_issue"] in issue_titles
        else ("I-03" if "I-03" in issue_titles else ("G-03" if "G-03" in issue_titles else active_issues[0][0]))
    )
    default_bal_issue = (
        tpl_spec["balance_issue"]
        if tpl_spec["balance_issue"] in issue_titles
        else ("I-04" if "I-04" in issue_titles else ("G-04" if "G-04" in issue_titles else active_issues[0][0]))
    )
    default_other_issue = (
        tpl_spec["catch_all"]
        if tpl_spec["catch_all"] in issue_titles
        else ("I-99" if "I-99" in issue_titles else ("G-99" if "G-99" in issue_titles else active_issues[-1][0]))
    )
    cov_actions_state = coverage.load_actions(case_dir)
    counter_checks = cov_actions_state.get("counter_checks") or {}
    row_verifications = cov_actions_state.get("row_verifications") or {}
    issue_overrides = cov_actions_state.get("issue_overrides") or {}
    issue_slot_na = cov_actions_state.get("issue_slot_na") or {}
    confirmed_pairs = _confirmed_item_pairs(case)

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

    is_labor_or_injury = bool(
        cause_profile.get("is_labor_cause")
        or "工伤" in (cause_profile.get("cause") or "")
        or "工伤" in (cause_profile.get("cause_subtype") or "")
    )
    ledger_mode = "labor_income" if is_labor_or_injury else "sales_allocation"

    # 预先提取各银行/收款凭证的对方户名与计薪期线索（供劳动/工伤场景默认展示）
    all_vouchers, _ = ledger.extract_vouchers_and_obligations(case, state=ledger.load_ledger_state(case_dir))
    v_detail = {v["voucher_id"]: v for v in all_vouchers}
    _PAY_PERIOD_RE = re.compile(r"(20\d{2}\s*[年./-]\s*\d{1,2}\s*月?(?:份)?|\d{1,2}\s*月份?)\s*(?:工资|薪资|薪酬|代发|津贴|报酬)")

    # 只取该笔原文及同页唯一交易的户名。人工补录、其他行和入账月份不能冒充凭证信息。
    by_page = {}
    for ref in led["transaction_refs"]:
        by_page.setdefault((ref["doc"], ref["page"]), set()).add(ref["transaction_id"])

    def _extract_tx_counterparty_and_period(tx_refs):
        cps, periods = [], []
        for ref in tx_refs:
            did, pg = ref["doc"], ref["page"]
            doc = docs_by_id.get(did) or {}
            page = {s["id"]: s["text"] for s in doc.get("spans") or [] if s.get("page", 0) == pg}
            ref_ids = set(ref.get("sids") or [])
            texts = [page[sid] for sid in page if sid in ref_ids]
            for it in doc.get("items") or []:
                if it.get("page", 0) != pg or it.get("status") != "confirmed" or it.get("verify") or it.get("recheck"):
                    continue
                ids = set(it.get("sids") or [it.get("sid")])
                raw = "".join(page[sid] for sid in page if sid in ids)
                if not raw:
                    continue
                if ids & ref_ids:
                    texts.append(raw)
                if it.get("code") != "counterparty" or not (ids & ref_ids or len(by_page[(did, pg)]) == 1):
                    continue
                cp = str((it.get("values") or {}).get("counterparty") or it.get("text") or "").strip()
                if cp and re.sub(r"\s+", "", cp) in re.sub(r"\s+", "", raw) and cp not in cps:
                    cps.append(cp)
            for text in texts:
                for m in _PAY_PERIOD_RE.finditer(text):
                    period = re.sub(r"\s+", "", m.group(1))
                    if period not in periods:
                        periods.append(period)
        return " / ".join(cps[:2]), " / ".join(periods[:2])

    for tx in led["transactions"]:
        fact_ids_in_ledger.update(tx["fact_ids"])
        tx_refs = refs_by_tx.get(tx["transaction_id"]) or []
        tx_allocs = allocs_by_tx.get(tx["transaction_id"]) or []
        tx_cp, tx_period = _extract_tx_counterparty_and_period(tx_refs) if ledger_mode == "labor_income" else ("", "")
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
        tx_row_id = f"ROW-TX-{tx['transaction_id']}"
        if is_refund:
            prop = f"退款/冲正 {tx['amount_yuan']} 元" + (f"（{tx['occurred_at']}）" if tx["occurred_at"] else "")
            blocker = "pending_dedup" if tx["status"] == "pending_dedup" else ("pending" if counter_items else "")
        elif ledger_mode == "labor_income":
            prop = (
                f"入账 {tx['amount_yuan']} 元"
                + (f"（{tx['occurred_at']}）" if tx["occurred_at"] else "")
                + (f" · 已归并 {tx['voucher_count']} 份凭证" if tx["voucher_count"] > 1 else "")
            )
            if tx["status"] == "pending_dedup":
                blocker = "pending_dedup"
            elif counter_items:
                blocker = "pending"
            else:
                blocker = ""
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
                blocker = "pending_dedup"
            elif tx["unallocated_fen"] > 0 and led["obligations"]:
                blocker = "pending_allocation"
            elif counter_items:
                blocker = "pending"
            else:
                blocker = ""
        ver_info = _resolve_row_verification(
            case,
            docs_by_id,
            confirmed_pairs,
            row_verifications,
            row_id=tx_row_id,
            support_refs=support_refs,
            proposition=prop,
            fact_kind="occ",
            base_blocker=blocker,
        )

        rows.append(
            dict(
                row_id=tx_row_id,
                issue_id=issue_id,
                issue_title=issue_titles[issue_id],
                proposition=prop,
                fact_kind="occ",
                fact_kind_label=_kind_label("occ"),
                support_refs=support_refs,
                counter_items=counter_items,
                **ver_info,
                transaction_id=tx["transaction_id"],
                pair_key=linked_pair_keys[0] if linked_pair_keys else "",
                amount_fen=tx["amount_fen"],
                unallocated_fen=tx["unallocated_fen"],
                direction=tx["direction"],
                counterparty=tx_cp,
                pay_period=tx_period,
            )
        )

    # 2) 单方陈述付款凭证（stmt_only，强制单列于 I-03，绝不混入已确认交易）
    for sv in led["stmt_only_vouchers"]:
        if sv["fact_id"]:
            fact_ids_in_ledger.add(sv["fact_id"])
        sref = _build_source_ref_with_context(docs_by_id, sv["doc"], sv["page"], sv["sids"], sv["regions"], sv["quote"])
        sv_row_id = f"ROW-STMT-{sv['voucher_id']}"
        sv_prop = f"单方自述付款 {sv['amount_yuan']} 元（{sv['title']}，未计入已确认实付总额）"
        sv_ver = _resolve_row_verification(
            case,
            docs_by_id,
            confirmed_pairs,
            row_verifications,
            row_id=sv_row_id,
            support_refs=[sref],
            proposition=sv_prop,
            fact_kind="stmt_only",
        )
        rows.append(
            dict(
                row_id=sv_row_id,
                issue_id=default_pay_issue,
                issue_title=issue_titles[default_pay_issue],
                proposition=sv_prop,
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
                **sv_ver,
                voucher_id=sv["voucher_id"],
                amount_fen=sv["amount_fen"],
            )
        )

    chat_collapsed_items = 0
    chat_grouped_rows = 0

    # 3) 来自 case_facts 的非交易命题（合同价款/交付签收/其他事实）
    if snap_int["facts"]:
        for f in snap_int["facts"]:
            if f["id"] in fact_ids_in_ledger:
                continue
            model_iid = str(f.get("issue_id") or "").strip()
            invalid_iid = str(f.get("invalid_issue_id") or "").strip()
            if model_iid and model_iid in issue_titles:
                issue_id = model_iid
                cls_source = "model"
            elif invalid_iid:
                # 非法争点编号回退兜底待分配并明示，绝不丢弃有效原文
                issue_id = default_other_issue
                cls_source = "invalid_fallback"
            elif catalog_source == "model":
                issue_id = default_other_issue
                cls_source = "model"
            else:
                issue_id = _classify_fact_issue(f, issue_titles, template_id=catalog_source)
                cls_source = "template_rule" if catalog_source == "labor_termination" else "fallback_heuristic"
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
            fact_row_id = f"ROW-FACT-{f['id']}"
            has_active_adopt = any(
                adj["state"] == "active" and adj.get("status") == "adopted"
                for adj in (f.get("adjudication") or [])
            )
            if f["has_stale"]:
                blocker = "stale"
            elif f["has_unresolved"] or counter_items:
                blocker = "pending"
            else:
                blocker = ""
            ver_info = _resolve_row_verification(
                case,
                docs_by_id,
                confirmed_pairs,
                row_verifications,
                row_id=fact_row_id,
                support_refs=support_refs,
                proposition=f["title"],
                fact_kind=fkind,
                base_blocker=blocker,
                has_active_adopt=has_active_adopt,
            )

            rows.append(
                dict(
                    row_id=fact_row_id,
                    issue_id=issue_id,
                    issue_title=issue_titles[issue_id],
                    classification_source=cls_source,
                    fact_id=f["id"],
                    invalid_issue_id=invalid_iid,
                    ref_issue_ids=[
                        rx for rx in (f.get("ref_issue_ids") or []) if rx in issue_titles and rx != issue_id
                    ],
                    proposition=f["title"],
                    fact_kind=fkind,
                    fact_kind_label=_kind_label(fkind),
                    support_refs=support_refs,
                    counter_items=counter_items,
                    loaded_warnings=f.get("loaded_warnings") or [],
                    **ver_info,
                )
            )
    else:
        # 纯本地离线兜底（无 case_facts 时从有效材料的 items 填充争点表，严格跳过已忽略材料）
        # 降噪原则：人工置顶/编辑/确认/存疑/复核条目 100% 保留单行；大批自动提取的聊天记录按会话/材料折叠，避免 300+ 碎消息淹没主表
        pending_chat_docs = {}
        for d in case.get("docs") or []:
            if d.get("ignored"):
                continue
            did = d["id"]
            is_chat_doc = d.get("profile") in ("chat", "sms")
            for it in d.get("items") or []:
                if not it.get("key") and it.get("status") == "pending":
                    continue
                if d.get("profile") == "bank" and (it.get("values") or {}).get("amount"):
                    continue  # 已由 ledger 交易行承载
                if not it.get("pinned") and it.get("status") == "pending" and _is_boilerplate_issue_item(it.get("title"), it.get("text")):
                    continue
                is_manual_or_flagged = bool(
                    it.get("pinned")
                    or it.get("edited")
                    or it.get("status") in ("confirmed", "doubtful")
                    or it.get("verify")
                    or it.get("recheck")
                )
                if is_chat_doc and not is_manual_or_flagged:
                    pending_chat_docs.setdefault(did, []).append((d, it))
                    continue
                fake_f = dict(state="occ", t="other", title=f"{it.get('title') or ''} {str(it.get('text') or '')[:80]}")
                issue_id = _classify_fact_issue(fake_f, issue_titles, template_id=catalog_source)
                fkind = "stmt_only" if is_chat_doc else "occ"
                sids = list(it.get("sids") or ([it["sid"]] if it.get("sid") else []))
                regs = list(it.get("regions") or ([it["box"]] if it.get("box") else []))
                sref = _build_source_ref_with_context(docs_by_id, did, it.get("page", 0), sids, regs, it.get("text") or "")
                counters = []
                if it.get("verify"):
                    counters.append(dict(kind="verify", text=it["verify"], detail=it.get("text") or "", source_ref=sref))
                if it.get("recheck"):
                    counters.append(dict(kind="recheck", text=it.get("reorg_notice") or "底层原文已变动，请复核", detail=it.get("text") or "", source_ref=sref))
                it_row_id = f"ROW-ITEM-{did}-{it['id']}"
                it_prop = f"{it.get('title') or ''}：{str(it.get('text') or '')[:80]}".strip("：")
                item_human_ok = _item_human_verified(case, d, it, confirmed_pairs)
                blocker = "stale" if it.get("recheck") else ("pending" if (counters or it.get("status") == "doubtful") else "")
                ver_info = _resolve_row_verification(
                    case,
                    docs_by_id,
                    confirmed_pairs,
                    row_verifications,
                    row_id=it_row_id,
                    support_refs=[sref],
                    proposition=it_prop,
                    fact_kind=fkind,
                    base_blocker=blocker,
                    item_verified_override=item_human_ok,
                )
                rows.append(
                    dict(
                        row_id=it_row_id,
                        issue_id=issue_id,
                        issue_title=issue_titles[issue_id],
                        proposition=it_prop,
                        fact_kind=fkind,
                        fact_kind_label=_kind_label(fkind),
                        support_refs=[sref],
                        counter_items=counters,
                        **ver_info,
                    )
                )

        # 折叠大批自动提取的聊天记录：优先复用 chat_claims 按话题归组；未覆盖且 >=3 条的聊天文档按材料折叠为 1 行
        if pending_chat_docs:
            covered_chat_dids = set()
            for cl_idx, cl in enumerate(chat_summary.audit_claims(case), 1):
                anchors = [a for a in (cl.get("anchors") or []) if a.get("doc") in pending_chat_docs]
                if not anchors:
                    continue
                for a in anchors:
                    covered_chat_dids.add(a["doc"])
                cl_refs = [
                    _build_source_ref_with_context(
                        docs_by_id,
                        a["doc"],
                        int(a.get("page") or 0),
                        list(a.get("sids") or []),
                        list(a.get("regions") or []),
                        a.get("quote") or cl.get("text") or "",
                    )
                    for a in anchors[:8]
                ]
                conv_prefix = (cl["conversation_title"] + " · ") if cl.get("show_conv") else ""
                cl_prop = f"{conv_prefix}{cl.get('topic') or '沟通线索'}：{str(cl.get('text') or '')[:85]}".strip("：")
                fake_f = dict(state="occ", t="comm", title=cl_prop)
                issue_id = _classify_fact_issue(fake_f, issue_titles, template_id=catalog_source)
                cl_row_id = f"ROW-CHAT-CLAIM-{cl.get('id') or cl_idx}"
                ver_info = _resolve_row_verification(
                    case,
                    docs_by_id,
                    confirmed_pairs,
                    row_verifications,
                    row_id=cl_row_id,
                    support_refs=cl_refs,
                    proposition=cl_prop,
                    fact_kind="stmt_only",
                    base_blocker="",
                )
                rows.append(
                    dict(
                        row_id=cl_row_id,
                        issue_id=issue_id,
                        issue_title=issue_titles[issue_id],
                        proposition=cl_prop,
                        fact_kind="stmt_only",
                        fact_kind_label=_kind_label("stmt_only"),
                        support_refs=cl_refs,
                        counter_items=[],
                        **ver_info,
                    )
                )
                chat_grouped_rows += 1
            for cdid in covered_chat_dids:
                chat_collapsed_items += len(pending_chat_docs.get(cdid) or [])

            for did, pairs in pending_chat_docs.items():
                if did in covered_chat_dids:
                    continue
                if len(pairs) <= 2:
                    for d, it in pairs:
                        fake_f = dict(state="occ", t="other", title=f"{it.get('title') or ''} {str(it.get('text') or '')[:80]}")
                        issue_id = _classify_fact_issue(fake_f, issue_titles, template_id=catalog_source)
                        sids = list(it.get("sids") or ([it["sid"]] if it.get("sid") else []))
                        regs = list(it.get("regions") or ([it["box"]] if it.get("box") else []))
                        sref = _build_source_ref_with_context(docs_by_id, did, it.get("page", 0), sids, regs, it.get("text") or "")
                        it_row_id = f"ROW-ITEM-{did}-{it['id']}"
                        it_prop = f"{it.get('title') or ''}：{str(it.get('text') or '')[:80]}".strip("：")
                        ver_info = _resolve_row_verification(
                            case,
                            docs_by_id,
                            confirmed_pairs,
                            row_verifications,
                            row_id=it_row_id,
                            support_refs=[sref],
                            proposition=it_prop,
                            fact_kind="stmt_only",
                            base_blocker="",
                            item_verified_override=False,
                        )
                        rows.append(
                            dict(
                                row_id=it_row_id,
                                issue_id=issue_id,
                                issue_title=issue_titles[issue_id],
                                proposition=it_prop,
                                fact_kind="stmt_only",
                                fact_kind_label=_kind_label("stmt_only"),
                                support_refs=[sref],
                                counter_items=[],
                                **ver_info,
                            )
                        )
                else:
                    d0 = pairs[0][0]
                    sample_refs = []
                    seen_pgs = set()
                    for _, it in pairs:
                        pg_i = int(it.get("page") or 0)
                        if pg_i in seen_pgs and len(sample_refs) >= 6:
                            continue
                        seen_pgs.add(pg_i)
                        sids = list(it.get("sids") or ([it["sid"]] if it.get("sid") else []))
                        regs = list(it.get("regions") or ([it["box"]] if it.get("box") else []))
                        sample_refs.append(
                            _build_source_ref_with_context(docs_by_id, did, pg_i, sids, regs, it.get("text") or "")
                        )
                        if len(sample_refs) >= 6:
                            break
                    sample_txt = " ".join(str(it.get("text") or "")[:36] for _, it in pairs[:3])
                    fake_f = dict(state="occ", t="comm", title=f"{d0.get('title') or ''} {sample_txt}")
                    issue_id = _classify_fact_issue(fake_f, issue_titles, template_id=catalog_source)
                    grp_row_id = f"ROW-CHAT-DOC-{did}"
                    grp_prop = f"《{d0.get('title') or '沟通记录'}》待核沟通摘录（已折叠 {len(pairs)} 条，共 {d0.get('pages', 1)} 页）"
                    ver_info = _resolve_row_verification(
                        case,
                        docs_by_id,
                        confirmed_pairs,
                        row_verifications,
                        row_id=grp_row_id,
                        support_refs=sample_refs,
                        proposition=grp_prop,
                        fact_kind="stmt_only",
                        base_blocker="",
                    )
                    rows.append(
                        dict(
                            row_id=grp_row_id,
                            issue_id=issue_id,
                            issue_title=issue_titles[issue_id],
                            proposition=grp_prop,
                            fact_kind="stmt_only",
                            fact_kind_label=_kind_label("stmt_only"),
                            support_refs=sample_refs,
                            counter_items=[],
                            **ver_info,
                        )
                    )
                    chat_collapsed_items += len(pairs)
                    chat_grouped_rows += 1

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

        bal_row_id = f"ROW-BAL-{ob['obligation_id']}"
        bal_ver = _resolve_row_verification(
            case,
            docs_by_id,
            confirmed_pairs,
            row_verifications,
            row_id=bal_row_id,
            support_refs=ob_refs,
            proposition=prop,
            fact_kind="est",
            base_blocker=row_st,
            item_verified_override=False,
        )
        rows.append(
            dict(
                row_id=bal_row_id,
                issue_id=default_bal_issue,
                issue_title=issue_titles[default_bal_issue],
                obligation_id=ob["obligation_id"],
                proposition=prop,
                fact_kind="est",
                fact_kind_label=_kind_label("est"),
                support_refs=ob_refs,
                counter_items=counters,
                **bal_ver,
                estimated_balance_fen=ob["estimated_balance_fen"],
            )
        )

    # 为每行绑定稳定来源锚点、人工改归（原文未变时人工优先，不拿改归值与模型新值直接比较）、金额口径及带版本校验的反证核查
    for r in rows:
        anc_key, src_rev = _row_source_anchor_and_rev(docs_by_id, r.get("support_refs"), fallback_id=r["row_id"])
        r["source_anchor_key"] = anc_key
        r["source_text_rev"] = src_rev
        r["manual_issue_override"] = False
        r["manual_issue_stale"] = False
        r.setdefault("ref_issue_ids", [])

        ov = issue_overrides.get(anc_key) if isinstance(issue_overrides, dict) else None
        if isinstance(ov, dict) and ov.get("issue_id"):
            if ov.get("source_rev") == src_rev and ov["issue_id"] in issue_titles:
                r["issue_id"] = ov["issue_id"]
                r["issue_title"] = issue_titles[ov["issue_id"]]
                r["manual_issue_override"] = True
                r["classification_source"] = "manual"
                r["ref_issue_ids"] = [
                    rx for rx in (ov.get("ref_issue_ids") or []) if rx in issue_titles and rx != r["issue_id"]
                ]
            elif ov.get("source_rev") and ov.get("source_rev") != src_rev:
                r["manual_issue_stale"] = True

        amt_role = issue_templates.detect_amount_role(
            r.get("proposition") or "",
            r.get("fact_kind") or "occ",
            is_ledger_tx=bool(r.get("transaction_id")),
        )
        r["amount_role"] = amt_role
        r["amount_role_label"] = issue_templates.AMOUNT_ROLE_LABELS.get(amt_role, "")
        if ledger_mode == "labor_income" and r.get("transaction_id") and r.get("direction") == "in":
            r["amount_role_label"] = "入账金额"

        # 反证核查版本守卫：底层原文变动或行号重用时自动失效回「未核查」（同时保留 stale 标记供提示）
        cc = counter_checks.get(r["row_id"])
        cc_rev_ok = True
        if isinstance(cc, dict):
            if cc.get("content_rev") and cc["content_rev"] != r.get("verification_rev"):
                cc_rev_ok = False
            if cc.get("anchor_key") and cc["anchor_key"] != anc_key:
                cc_rev_ok = False
        cc_status_raw = str(cc.get("status") or "") if isinstance(cc, dict) else ""
        r["counter_check_stale"] = bool(
            isinstance(cc, dict) and cc_status_raw in ("checked_none", "checked_qualified") and not cc_rev_ok
        )
        r["counter_checked_none"] = bool(
            isinstance(cc, dict) and cc_status_raw == "checked_none" and cc_rev_ok and not r.get("counter_items")
        )
        r["counter_checked_qualified"] = bool(
            isinstance(cc, dict) and cc_status_raw == "checked_qualified" and cc_rev_ok
        )
        r["counter_check_status"] = (
            "checked_qualified"
            if r["counter_checked_qualified"]
            else ("checked_none" if r["counter_checked_none"] else "unchecked")
        )
        r["counter_qualification_note"] = (
            str(cc.get("note") or "") if r["counter_checked_qualified"] else ""
        )
        r["counter_check_actor"] = (
            str(cc.get("actor") or "律师") if (r["counter_checked_qualified"] or r["counter_checked_none"]) else ""
        )
        r["counter_check_label"] = (
            "已核查，有限定"
            if r["counter_checked_qualified"]
            else ("已核查，暂未发现" if r["counter_checked_none"] else "未核查")
        )

    order_rank = {iid: idx for idx, (iid, _) in enumerate(active_issues)}
    rows.sort(key=lambda r: (order_rank.get(r["issue_id"], 99), r["row_id"]))

    # 双凭证并排对账卡片数据（供前端一键点开）
    v_by_id = {r["voucher_id"]: r for r in led["transaction_refs"]}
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

    ref_idx = doc_refs.build_index(case)
    pending_pool, blockers_by_issue, global_blockers, pending_summary = _build_pending_pool_and_bind(
        case, base, rows, active_issues, issue_titles, ref_idx
    )

    slots_cfg = tpl_spec.get("slots") or {}
    issue_groups = []
    groups_by_id = {}
    for iid, ititle in active_issues:
        grp_rows = [r for r in rows if r["issue_id"] == iid]
        ref_rows = [r for r in rows if r["issue_id"] != iid and iid in (r.get("ref_issue_ids") or [])]
        grp_blockers = blockers_by_issue.get(iid) or []
        if grp_rows or ref_rows or grp_blockers or iid not in ("I-99", "G-99", "L-99"):
            na_rec = issue_slot_na.get(iid) if isinstance(issue_slot_na, dict) else None
            is_na = bool(isinstance(na_rec, dict) and na_rec.get("na"))
            na_reason = str(na_rec.get("reason") or "") if is_na else ""
            all_slot_rows = grp_rows + ref_rows
            obj_rows = [r for r in all_slot_rows if r.get("fact_kind") != "stmt_only"]
            stmt_rows = [r for r in all_slot_rows if r.get("fact_kind") == "stmt_only"]
            # 仅真实反证/限定/冲突算“有相反材料”，不再把余额试算或单方提示等技术提示误标成“有相反材料”
            has_counter = any(
                bool(r.get("counter_checked_qualified"))
                or any(ci.get("kind") in _REAL_COUNTER_KINDS for ci in (r.get("counter_items") or []))
                for r in all_slot_rows
            )
            all_verified = bool(all_slot_rows) and all(
                bool(r.get("source_verified") or r.get("lawyer_adopted")) for r in all_slot_rows
            )
            if is_na:
                gap_st, gap_lbl = "not_applicable", "不适用"
            elif not all_slot_rows:
                gap_st, gap_lbl = "missing", "未见材料"
            elif has_counter:
                gap_st, gap_lbl = "has_counter", "有相反材料"
            elif not obj_rows and stmt_rows:
                gap_st, gap_lbl = "stmt_only", "仅单方陈述"
            elif all_verified:
                gap_st, gap_lbl = "verified_source", "已对图"
            else:
                gap_st, gap_lbl = "located_pending", "已有材料待核"
            smeta = slots_cfg.get(iid) or {}
            grp_obj = dict(
                issue_id=iid,
                title=ititle,
                summary=smeta.get("summary") or "",
                required_evidence=list(smeta.get("required_evidence") or []),
                default_gap_question=smeta.get("default_gap_question") or f"请补充与「{ititle}」相关的原始书面或电子证据。",
                not_applicable=is_na,
                na_reason=na_reason,
                gap_status=gap_st,
                gap_label=gap_lbl,
                workflow_cues=[],
                row_count=len(grp_rows),
                referenced_count=len(ref_rows),
                blocker_count=len(grp_blockers),
                direct_blocker_count=sum(1 for b in grp_blockers if not b.get("is_cross_issue")),
                cross_blocker_count=sum(1 for b in grp_blockers if b.get("is_cross_issue")),
                blockers=grp_blockers,
                pending_count=sum(
                    1
                    for r in grp_rows
                    if not (
                        r["status"] in ("source_verified", "adopted")
                        or (r["status"] == "stmt_only" and r.get("source_verified") and not r.get("verification_stale"))
                    )
                ),
                human_verified_count=sum(1 for r in grp_rows if r.get("source_verified") or r.get("lawyer_adopted")),
                adopted_count=sum(1 for r in grp_rows if r.get("lawyer_adopted")),
                rows=grp_rows,
                referenced_rows=[
                    dict(
                        row_id=rr["row_id"],
                        primary_issue_id=rr["issue_id"],
                        primary_issue_title=rr["issue_title"],
                        proposition=rr["proposition"],
                        fact_kind=rr["fact_kind"],
                        status_label=rr["status_label"],
                    )
                    for rr in ref_rows
                ],
            )
            issue_groups.append(grp_obj)
            groups_by_id[iid] = grp_obj

    # 通用声明式跨槽位缺口联动（纯数据驱动，drafts.py 不含任何案由专属硬编码分支）
    rows_by_id = {r["row_id"]: r for r in rows}
    for cue_rule in tpl_spec.get("cross_slot_cues") or []:
        src_grp = groups_by_id.get(cue_rule.get("source_slot"))
        miss_grp = groups_by_id.get(cue_rule.get("require_missing_slot"))
        if not src_grp or src_grp["not_applicable"]:
            continue
        if miss_grp and (miss_grp["rows"] or miss_grp["referenced_rows"]):
            continue
        src_all = list(src_grp["rows"]) + [
            rows_by_id[rr["row_id"]] for rr in src_grp["referenced_rows"] if rr["row_id"] in rows_by_id
        ]
        req_kind = cue_rule.get("require_source_has_kind")
        if req_kind and not any(r.get("fact_kind") == req_kind for r in src_all):
            continue
        cue_text = str(cue_rule.get("cue_text") or "").strip()
        if cue_text and cue_text not in src_grp["workflow_cues"]:
            src_grp["workflow_cues"].append(cue_text)

    default_show_ledger = bool(
        tpl_spec.get("default_show_ledger")
        or (catalog_source != "labor_termination" and led["summary"].get("has_financial_data"))
    )

    def _is_row_unhandled(r):
        if r["status"] in ("source_verified", "adopted"):
            return False
        if r["status"] == "stmt_only" and r.get("source_verified") and not r.get("verification_stale"):
            return False
        return True

    labor_tx_rows = [r for r in rows if r.get("transaction_id") and r.get("direction") != "refund"]
    labor_periods = list(dict.fromkeys(r["pay_period"] for r in labor_tx_rows if r.get("pay_period")))
    labor_income_summary = dict(
        total_in_yuan=led["summary"].get("confirmed_in_yuan") or "尚未核算",
        tx_count=len(labor_tx_rows),
        with_counterparty_count=sum(1 for r in labor_tx_rows if r.get("counterparty")),
        pay_periods=labor_periods[:6],
        stmt_only_count=led["summary"].get("stmt_only_count", 0),
        stmt_only_claimed_yuan=led["summary"].get("stmt_only_claimed_yuan", "0.00"),
    )

    stmt_only_verified_rows = sum(
        1
        for r in rows
        if r.get("fact_kind") == "stmt_only" and r.get("source_verified") and not r.get("verification_stale")
    )
    stmt_only_unverified_rows = sum(
        1
        for r in rows
        if r.get("fact_kind") == "stmt_only" and (not r.get("source_verified") or r.get("verification_stale"))
    )
    unhandled_rows = sum(1 for r in rows if _is_row_unhandled(r))

    return dict(
        schema="issue-table/1",
        cause_template=cause_label,
        cause_profile=cause_profile,
        catalog_source=catalog_source,
        ledger_mode=ledger_mode,
        labor_income_summary=labor_income_summary,
        has_financial_data=bool(led["summary"].get("has_financial_data")),
        default_show_ledger=default_show_ledger,
        case_id=case["id"],
        case_name=snap_int["case_name"],
        case_version=snap_int["case_version"],
        snapshot_revision=base["revision"],
        summary=dict(
            issue_mode="mode_a" if snap_int["facts"] else "local_fallback",
            facts_engine=str((case.get("case_facts") or {}).get("engine") or ""),
            issue_group_count=len([g for g in issue_groups if g["issue_id"] not in ("G-99", "I-99", "L-99")]),
            chat_collapsed_items=chat_collapsed_items,
            chat_grouped_rows=chat_grouped_rows,
            total_rows=len(rows),
            located_unverified_rows=sum(1 for r in rows if r["status"] == "located"),
            source_verified_rows=sum(
                1
                for r in rows
                if r.get("source_verified") and not r.get("lawyer_adopted") and r.get("fact_kind") != "stmt_only"
            ),
            stmt_only_verified_rows=stmt_only_verified_rows,
            stmt_only_unverified_rows=stmt_only_unverified_rows,
            adopted_rows=sum(1 for r in rows if r.get("lawyer_adopted")),
            human_verified_rows=sum(1 for r in rows if r.get("source_verified") or r.get("lawyer_adopted")),
            verified_rows=sum(1 for r in rows if r["status"] in ("source_verified", "adopted")),
            unhandled_rows=unhandled_rows,
            pending_rows=unhandled_rows,
            qualified_counter_rows=sum(1 for r in rows if r.get("counter_checked_qualified")),
            pending_duplicates=led["summary"]["duplicate_candidates_pending"],
            coverage_exceptions=cov["queue_summary"]["active_total"],
            coverage_stale=cov["queue_summary"]["stale_total"],
        ),
        issues=issue_groups,
        rows=rows,
        pending_pool=pending_pool,
        global_blockers=global_blockers,
        pending_summary=pending_summary,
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
    """导出单案由（买卖合同货款纠纷 · 卖方代理）可编辑 A4 Word 初稿（经案由确认与 external 快照硬闸口，字节级可复现）。"""
    assert_sales_draft_allowed(case)
    base = _base if _base is not None else snapshot.build_shared_base(case, case_dir=case_dir)
    ext = snapshot.resolve_case_snapshot(case, audience="external", _base=base, case_dir=case_dir)
    led = base["led"]
    fp = draft_fingerprint(case, case_dir=case_dir, _base=base)
    gate = ext["pending_gate"]
    lsum = led["summary"]
    is_draft_pending = bool(gate["has_pending_blockers"])

    title_suffix = "（待核草稿）" if is_draft_pending else "（卖方货款纠纷初稿）"
    doc = core.new_a4_doc(f"{ext['case_name']} · 民事起诉状初稿{title_suffix}")
    doc.add_heading(f"民 事 起 诉 状{title_suffix}", level=1)
    doc.add_paragraph(
        f"案卷名称：{ext['case_name']} ｜ 版本：v{ext['case_version']} ｜ 快照修订：{ext['revision'][:8]}"
    )

    if is_draft_pending:
        doc.add_paragraph(
            "【待核草稿 · 律师终审签核闸口提示】本稿包含尚未核完的材料或待确认项，请在工作台核定后重新生成正式稿，正式提交前请删除本提示。"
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

    agr_facts = [f for f in ext["facts"] if f["state"] == "agr" and not f["stmt_only"]]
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
        core.style_docx_table(tbl, [24, 22, 16, 22, 48, 34])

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

    return core.save_docx_bytes(doc)
