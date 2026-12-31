"""统一底层范围过滤、案由确认与外发/导出闸口中间件。

职责：
1. 忽略材料全链路硬过滤（active_docs / ignored_doc_ids / filter_outbound_docs）：
   - 默认在全量精读、增量精读、局部重问、争点审校与对外快照中排除目录已忽略材料；
   - 保留 case.json 内部历史留痕，绝不静默删改原案；
2. 混合摘要污染检测（audit_bundle_scope）：
   - 当已有 case_facts 的摘要或单条事实混合引用了“有效材料 + 已忽略材料”时，准确识别污染来源；
   - 可安全剥离纯忽略条目；若存在无法安全拆开的混合摘要或混合事实，强制要求重算或阻断外发；
3. 外发前预览清单（build_outbound_preview）：
   - 在实际发送至外部模型前，明确列出接收服务、模型、发送份数、已排除忽略件数、发送字段、脱敏状态与拦截原因；
4. 案由与代理方确认闸口（resolve_cause_profile / assert_sales_draft_allowed）：
   - 未经确认案由与代理方时仅使用通用争点与通用文书，防止劳动争议或未知案由错套买卖合同卖方模板。
"""

import re

_SALES_CAUSE_RE = re.compile(r"买卖|货款|供货|购销")
_LABOR_CAUSE_RE = re.compile(r"劳动|劳务|人事|辞退|解雇|工伤")
_BUYER_ROLE_RE = re.compile(r"买方|采购方|被告|被申请人")
_SELLER_ROLE_RE = re.compile(r"卖方|供货方|销货方|原告|申请人")

CAUSE_SUBTYPE_OPTIONS = (
    "",
    "解除争议",
    "货款追索",
    "薪酬加班争议",
    "工伤待遇争议",
    "其他争议",
)

CAUSE_OPTIONS = (
    "",
    "买卖合同纠纷",
    "劳动争议",
    "民间借贷纠纷",
    "建设工程施工合同纠纷",
    "房屋租赁合同纠纷",
    "侵权责任纠纷",
    "其他民事纠纷",
)

PARTY_ROLE_OPTIONS = (
    "",
    "原告",
    "被告",
    "卖方代理",
    "买方代理",
    "劳动者",
    "用人单位",
    "申请人",
    "被申请人",
)


def ignored_doc_ids(case):
    """返回目录中已标记忽略的材料 ID 集合。"""
    return {d["id"] for d in (case.get("docs") or []) if isinstance(d, dict) and d.get("ignored") and d.get("id")}


def active_docs(case):
    """返回未被目录忽略的有效材料列表（保持原顺序）。"""
    return [d for d in (case.get("docs") or []) if isinstance(d, dict) and not d.get("ignored")]


def filter_outbound_docs(case, doc_ids=None, *, include_ignored=False):
    """按外发范围过滤材料列表，默认严格排除目录已忽略材料。"""
    ignored = set() if include_ignored else ignored_doc_ids(case)
    allow = set(doc_ids) if doc_ids is not None else None
    included = []
    excluded_ignored = []
    for d in case.get("docs") or []:
        did = d.get("id")
        if not did:
            continue
        if did in ignored:
            excluded_ignored.append(did)
            continue
        if allow is not None and did not in allow:
            continue
        included.append(d)
    return included, excluded_ignored


def audit_bundle_scope(case, bundle):
    """检查已有 case_facts 中是否包含当前已忽略材料的引用或混合衍生摘要。

    返回字典：
    - ignored_ids: 当前目录已忽略材料集合
    - pure_ignored_fact_ids: 仅引用已忽略材料的事实 ID 列表（可安全从外发上下文剔除）
    - mixed_fact_ids: 同时引用有效材料与已忽略材料的事实 ID 列表（存在混合衍生风险）
    - summary_contaminated: bundle.summary 是否在覆盖范围包含已忽略材料时生成
    - safe_existing_facts: 剔除纯忽略事实后的只读事实目录（仅在无混合污染时安全）
    - has_mixed_contamination: 是否存在无法安全拆开的混合摘要/混合事实
    - reason: 人类可读的阻断说明
    """
    ig = ignored_doc_ids(case)
    if not isinstance(bundle, dict) or not ig:
        facts = (bundle or {}).get("facts") or [] if isinstance(bundle, dict) else []
        return dict(
            ignored_ids=sorted(ig),
            pure_ignored_fact_ids=[],
            mixed_fact_ids=[],
            summary_contaminated=False,
            has_mixed_contamination=False,
            safe_existing_facts=list(facts),
            reason="",
        )

    cov = bundle.get("covered_pages") or {}
    cov_has_ignored = bool(set(cov.keys()) & ig)
    facts = bundle.get("facts") or []

    pure_ignored = []
    mixed_facts = []
    safe_facts = []
    any_fact_uses_ignored = False

    for f in facts:
        rec_docs = [r.get("d") for r in (f.get("recs") or []) if r.get("d")]
        if not rec_docs:
            safe_facts.append(f)
            continue
        ig_hits = [d for d in rec_docs if d in ig]
        act_hits = [d for d in rec_docs if d not in ig]
        if ig_hits:
            any_fact_uses_ignored = True
            if not act_hits:
                pure_ignored.append(f.get("id") or "")
            else:
                mixed_facts.append(f.get("id") or "")
        else:
            safe_facts.append(f)

    summary_text = str(bundle.get("summary") or "").strip()
    summary_contaminated = bool(summary_text and (cov_has_ignored or any_fact_uses_ignored))
    has_mixed = bool(mixed_facts or summary_contaminated)

    reasons = []
    if mixed_facts:
        reasons.append(f"{len(mixed_facts)} 条已有事实混合引用了已忽略材料与有效材料")
    if summary_contaminated:
        reasons.append("已有全案摘要包含已忽略材料来源")
    reason = ""
    if has_mixed:
        reason = "；".join(reasons) + "，无法安全拆开，请重新全量精读（将自动排除已忽略材料）后再发送。"

    return dict(
        ignored_ids=sorted(ig),
        pure_ignored_fact_ids=pure_ignored,
        mixed_fact_ids=mixed_facts,
        summary_contaminated=summary_contaminated,
        has_mixed_contamination=has_mixed,
        safe_existing_facts=safe_facts,
        reason=reason,
    )


def resolve_cause_profile(case):
    """确定当前案卷的案由、代理方与专用模板授权状态（前后端唯一权威口径）。

    规则：
    1. 显式确认（cause_confirmed=True）优先级最高；
    2. 内置买卖合同卖方模拟样例（demo=True）默认视为已确认买卖合同（卖方代理）；
    3. 其他未确认案卷（含劳动争议或未填案由）一律不启用买卖合同卖方模板与专用起诉状初稿。
    """
    from folio.deliverables import issue_templates

    cf = case.get("case_facts") if isinstance(case.get("case_facts"), dict) else {}
    explicit_cause = str(case.get("cause") or "").strip()
    explicit_role = str(case.get("party_role") or "").strip()
    explicit_subtype = str(case.get("cause_subtype") or "").strip()
    explicit_template = str(case.get("issue_template") or "").strip()
    model_cause = str(cf.get("cause") or "").strip()
    is_demo = bool(case.get("demo"))

    confirmed_raw = case.get("cause_confirmed")
    if confirmed_raw is True:
        confirmed = True
        cause = explicit_cause or model_cause
        role = explicit_role
    elif confirmed_raw is False:
        confirmed = False
        cause = explicit_cause or model_cause
        role = explicit_role
    elif is_demo:
        confirmed = True
        cause = explicit_cause or "买卖合同纠纷"
        role = explicit_role or "卖方代理"
    else:
        confirmed = False
        cause = explicit_cause or model_cause
        role = explicit_role

    is_sales_cause = bool(cause and _SALES_CAUSE_RE.search(cause))
    is_labor_cause = bool(cause and _LABOR_CAUSE_RE.search(cause))
    is_buyer_role = bool(role and _BUYER_ROLE_RE.search(role) and not _SELLER_ROLE_RE.search(role))
    is_seller_role = bool(role and _SELLER_ROLE_RE.search(role)) or (is_demo and not is_buyer_role)
    sales_draft_allowed = bool(confirmed and is_sales_cause and is_seller_role and not is_buyer_role)
    # 劳动合同解除专项模板：必须同时确认劳动争议且显式选择“解除争议”或 labor_termination，不默认所有劳动争议都涉及解除
    labor_termination_enabled = bool(
        confirmed
        and is_labor_cause
        and (explicit_template == "labor_termination" or "解除" in explicit_subtype)
    )

    if labor_termination_enabled:
        active_template_id = "labor_termination"
    elif sales_draft_allowed:
        active_template_id = "sales_seller"
    else:
        active_template_id = "generic"

    tpl_spec = issue_templates.get_template(active_template_id)

    if labor_termination_enabled:
        display_label = f"{cause} · 解除争议（{role}）" if role else f"{cause} · 解除争议"
    elif sales_draft_allowed:
        display_label = f"{cause}（{role or '卖方代理'}）"
    elif cause:
        sub_part = f" · {explicit_subtype}" if explicit_subtype else ""
        display_label = f"{cause}{sub_part}（{role}）" if role else f"{cause}{sub_part}"
    else:
        display_label = "通用视图（未指定案由）"

    return dict(
        cause=cause,
        party_role=role,
        cause_subtype=explicit_subtype,
        issue_template=explicit_template,
        active_template_id=active_template_id,
        confirmed=confirmed,
        is_sales_cause=is_sales_cause,
        is_labor_cause=is_labor_cause,
        sales_draft_allowed=sales_draft_allowed,
        labor_termination_enabled=labor_termination_enabled,
        draft_supported=bool(tpl_spec.get("draft_supported")),
        draft_support_note=str(tpl_spec.get("draft_support_note") or ""),
        default_show_ledger=bool(tpl_spec.get("default_show_ledger")),
        display_label=display_label,
        cause_options=list(CAUSE_OPTIONS),
        cause_subtype_options=list(CAUSE_SUBTYPE_OPTIONS),
        party_role_options=list(PARTY_ROLE_OPTIONS),
    )


def assert_sales_draft_allowed(case):
    """后端硬闸口：仅在案由确认为买卖合同且代理方为卖方时允许导出买卖合同卖方起诉状初稿。"""
    prof = resolve_cause_profile(case)
    if not prof["sales_draft_allowed"]:
        raise ValueError(
            "当前案卷尚未确认适用「买卖合同纠纷（卖方代理）」，暂不导出专用起诉状初稿；"
            "请先在案情设置中确认案由与代理方，或导出通用《证据目录》。"
        )
    return prof


def build_outbound_preview(case, *, service="", model="", incremental=False, desensitized=False):
    """生成发送给外部模型前的确认预览（服务方、份数、已排除忽略件、字段、脱敏状态与拦截校验）。"""
    from folio.facts import case_facts

    ig_ids = ignored_doc_ids(case)
    existing = case.get("case_facts") if isinstance(case.get("case_facts"), dict) else None
    blocked_reason = ""

    if incremental and existing and existing.get("facts"):
        audit = audit_bundle_scope(case, existing)
        if audit["has_mixed_contamination"]:
            blocked_reason = audit["reason"]
            docs_out = []
        else:
            pending_ids = case_facts.uncovered_doc_ids(case, existing)
            docs_out, _ = filter_outbound_docs(case, doc_ids=pending_ids)
    else:
        docs_out, _ = filter_outbound_docs(case)

    fields_sent = ["材料编号与标题", "OCR 文本行（含行号）"]
    if str(case.get("brief") or "").strip():
        fields_sent.append("案情说明")
    if incremental and existing and existing.get("facts") and not blocked_reason:
        fields_sent.append("已有有效事实目录（已排除忽略件）")

    preview_docs = [
        dict(id=d["id"], title=d.get("title") or d["id"], pages=int(d.get("pages") or 1))
        for d in docs_out
    ]
    return dict(
        service=str(service or "").strip(),
        model=str(model or "").strip(),
        mode="incremental" if incremental else "full",
        active_doc_count=len(docs_out),
        ignored_excluded_count=len(ig_ids),
        ignored_doc_ids=sorted(ig_ids),
        included_docs=preview_docs,
        fields_sent=fields_sent,
        desensitized=bool(desensitized),
        desensitize_label="已脱敏" if desensitized else "未脱敏（原文片段）",
        blocked=bool(blocked_reason),
        blocked_reason=blocked_reason,
    )
