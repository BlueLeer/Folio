"""声明式争点模板配置层（数据驱动，杜绝在业务代码中为各案由堆砌硬编码 if/elif）。

设计原则（对齐 ADR-01 v2 与 P1 方案）：
1. 仅对少数高频核心争议提供“审理要件 / 必核缺口槽位”声明式配置；
2. 未知案由及未显式选定子类型的劳动争议默认沿用通用目录（generic）+ 模型动态争点 + 律师自建争点；
3. 严禁为降低“其他”比例强塞类别，无法归属的条目诚实保留在兜底槽位（G-99 / I-99 / L-99）。
"""

import re

SALES_ISSUES = (
    ("I-01", "约定价款及付款条件"),
    ("I-02", "实际交付与签收"),
    ("I-03", "已付金额及对应订单"),
    ("I-04", "退货、抵扣与剩余款项"),
    ("I-99", "其他待核事实"),
)

GENERIC_ISSUES = (
    ("G-01", "主体与基础关系"),
    ("G-02", "履行与事实经过"),
    ("G-03", "款项与财务往来"),
    ("G-04", "异议、变更与争议款项"),
    ("G-99", "其他待核事实"),
)

LABOR_TERMINATION_ISSUES = (
    ("L-01", "解除理由与送达程序"),
    ("L-02", "规章制度依据与民主公示"),
    ("L-03", "指称违纪与离岗事实核验"),
    ("L-04", "外出授权与请假审批"),
    ("L-05", "调岗降薪与报酬核算"),
    ("L-06", "解除后请求与证明缺口"),
    ("L-99", "其他待核事实"),
)

ISSUE_TEMPLATES = {
    "sales_seller": dict(
        id="sales_seller",
        label="买卖合同纠纷（卖方代理）",
        cause_hint="买卖合同纠纷",
        subtype_hint="货款追索",
        catch_all="I-99",
        pay_issue="I-03",
        balance_issue="I-04",
        default_show_ledger=True,
        draft_supported=True,
        draft_support_note="支持导出买卖合同（卖方代理）可编辑起诉状初稿。",
        issues=SALES_ISSUES,
        slots={
            "I-01": dict(
                summary="核对合同总价、单价、付款节点与违约金约定",
                required_evidence=["买卖/供货合同原件", "订单或补充协议"],
                default_gap_question="请补充完整买卖/供货合同及约定价款与付款期限的补充协议。",
            ),
            "I-02": dict(
                summary="核对实际发货、物流与买方签收验收凭证",
                required_evidence=["送货单/签收单原件", "物流运单或验收记录"],
                default_gap_question="请补充买方签收确认的送货单、验收单或完整物流签收记录。",
            ),
            "I-03": dict(
                summary="核对已付银行流水/回单、排查重复凭证并明确合同归属",
                required_evidence=["银行收款流水与电子回单", "对账单"],
                default_gap_question="请补充完整银行收款流水与回单，并核实各笔款项对应合同。",
            ),
            "I-04": dict(
                summary="核对退货、质量异议、抵扣与剩余欠款试算口径",
                required_evidence=["退货/质量沟通记录", "结算对账单"],
                default_gap_question="请核实是否存在退货、质量异议或扣款约定，并补充相关凭证。",
            ),
        },
    ),
    "labor_termination": dict(
        id="labor_termination",
        label="劳动争议 · 劳动合同解除争议",
        cause_hint="劳动争议",
        subtype_hint="解除争议",
        catch_all="L-99",
        pay_issue="L-05",
        balance_issue="L-06",
        default_show_ledger=False,
        draft_supported=False,
        draft_support_note="劳动争议当前暂未开放专用仲裁申请书/起诉状 Word 初稿，请优先导出《证据目录》《内部核验底稿》与《委托人补证清单》。",
        issues=LABOR_TERMINATION_ISSUES,
        cross_slot_cues=[
            dict(
                source_slot="L-03",
                require_missing_slot="L-04",
                require_source_has_kind="stmt_only",
                cue_text="有工作沟通，外出授权待补",
            ),
        ],
        slots={
            "L-01": dict(
                summary="核对解除通知书载明事由、落款送达方式、签收时间及是否履行通知工会程序",
                required_evidence=["解除劳动合同通知书原件", "快递底单/签收或送达回执", "通知工会程序凭证（如有）"],
                default_gap_question="请补充解除劳动合同通知书完整原件、实际签收/送达时间记录，以及公司是否事先通知工会的相关情况。",
            ),
            "L-02": dict(
                summary="核对用人单位援引的规章制度文本、民主制定程序（职代会/讨论）及向劳动者公示签收记录",
                required_evidence=["员工手册/考勤违纪制度全文", "民主制定程序记录", "员工签收或公示告知凭证"],
                default_gap_question="请核实并补充公司解除通知所引用的规章制度全文，以及您是否曾签收该制度或知悉其公示与民主程序。",
            ),
            "L-03": dict(
                summary="聚焦公司指称未经许可离岗/脱岗/违纪的具体时段，并对照同日工作沟通、会议与成果",
                required_evidence=["原始考勤明细及统计表（含备注）", "争议时段内的工作群沟通、任务安排或成果记录"],
                default_gap_question="针对公司指称违纪或未经许可离岗的具体日期和时段，请逐项核实当天实际工作安排，并补充工作沟通或成果记录。",
            ),
            "L-04": dict(
                summary="核对争议时段的外勤/公出/请假审批、主管派工指令或事后报备记录",
                required_evidence=["请假/外勤/公出审批截图", "主管安排外出办事或同意离岗的聊天/书面指令"],
                default_gap_question="请补充争议时段的外勤/请假审批记录，或主管安排外出办事、同意离岗的聊天/书面凭证。",
            ),
            "L-05": dict(
                summary="核对调岗降薪通知、协商与异议记录，严格区分约定工资、实发流水与单方主张金额",
                required_evidence=["劳动合同薪酬条款", "调岗降薪通知及异议记录", "近12个月银行工资流水/个税/社保明细"],
                default_gap_question="请核实劳动合同约定薪资与实际发放标准，补充近12个月银行工资流水及调岗降薪异议记录。",
            ),
            "L-06": dict(
                summary="梳理经济补偿/赔偿金、工资差额或退薪主张、离职证明与工作交接等解除后事项缺口",
                required_evidence=["离职证明与工作交接单", "解除后费用结算或退薪主张明细"],
                default_gap_question="请补充离职证明、工作交接单及公司关于工资扣减或退薪主张的相关书面依据。",
            ),
        },
    ),
    "generic": dict(
        id="generic",
        label="通用争点目录",
        cause_hint="",
        subtype_hint="",
        catch_all="G-99",
        pay_issue="G-03",
        balance_issue="G-04",
        default_show_ledger=False,
        draft_supported=False,
        draft_support_note="当前案由暂未开放专用起诉状 Word 初稿，请先使用通用《证据目录》《内部核验底稿》与《委托人补证清单》。",
        issues=GENERIC_ISSUES,
        slots={},
    ),
}

AMOUNT_ROLE_LABELS = {
    "claimed": "主张金额",
    "paid": "实付金额",
    "estimated": "试算金额",
}

# 保守通用语义词表（仅用于无模型 issue_id 时的兜底初归；按语义收窄财务词表，避免孤立词误伤）
_WORK_PERF_RE = re.compile(
    r"交货|交付|发货|签收|收货|物流|运单|验收|入库|送货|"
    r"考勤|履职|打卡|入职|在职|脱岗|缺勤|旷工|离岗|外勤|工作|岗位职责|会议|参会|培训|办理|取件|盖章|送件|调取|进度"
)
_REAL_MONEY_RE = re.compile(
    r"付款|收款|转入|入账|回单|银行流水|流水明细|已付|支付|汇款|定金|预付款|货款|"
    r"工资|薪资|薪酬|底薪|绩效|加班费|加班工资|社保(?:缴纳|明细|基数)|(?:缴纳|补缴|扣缴)公积金|公积金(?:缴存|基数|明细)|退还.*工资|经济补偿|赔偿金"
)
_DEDUCT_DISPUTE_RE = re.compile(
    r"退货|退款|退回|抵扣|扣减|折抵|冲抵|违约金|质量|尾款|尚欠|余额|欠款|结算|对账|解除|辞退|调岗|降薪|异议|拒绝"
)
_CONTRACT_REL_RE = re.compile(
    r"签订合同|买卖合同|供货合同|劳动合同|框架协议|补充协议|协议书|合同总价|合同约定|价款|总价|单价|付款条件|付款期限|订单编号|营业执照|工商登记|身份证明"
)

# 劳动合同解除专项槽位保守初归词表（未知项诚实留 L-99，绝不硬塞）
_L01_TERM_RE = re.compile(r"解除劳动合同|解除通知|辞退通知|开除通知|终止劳动合同|送达|快递底单|签收通知|通知工会|解除事由")
_L02_RULE_RE = re.compile(r"规章制度|员工手册|考勤制度|奖惩制度|管理规定|民主程序|职代会|职工代表大会|公示|签收制度")
_L04_AUTH_RE = re.compile(r"外勤审批|请假审批|公出审批|外出授权|批准外出|同意请假|准假|审批通过|外勤申请|请假条|公出单|报备批准")
_L05_PAY_RE = re.compile(r"调岗|岗位调整|降薪|薪资调整|工资标准|基本工资|岗位工资|月薪|工资流水|个税|社保(?:缴纳|明细|基数)|公积金(?:缴存|基数|明细)")
_L06_POST_RE = re.compile(r"经济补偿|赔偿金|退还.*工资|退薪|离职证明|工作交接|违约金|解除后|仲裁请求|诉请")
_L03_FACT_RE = re.compile(r"未经许可离岗|离岗|脱岗|缺勤|旷工|违纪|考勤|打卡|履职|工作|会议|办理|取件|盖章|调取|进度")

_AMOUNT_MENTION_RE = re.compile(r"(?:\d[\d,]*(?:\.\d+)?\s*(?:万?元|块)|工资|薪资|薪酬|货款|价款|补偿|赔偿|退还|扣款|金额)")
_PAID_ROLE_RE = re.compile(r"已付|实付|入账|实发|已发放|银行流水|电子回单|转账回单|收款回单")
_EST_ROLE_RE = re.compile(r"试算|推定|折算|暂计|按.*计算")
_CLAIMED_ROLE_RE = re.compile(r"主张|请求|诉请|要求|退还|索赔|经济补偿|赔偿金|通知.*元|调整为|降薪|尚欠|欠款")


def get_template(template_id):
    return ISSUE_TEMPLATES.get(template_id) or ISSUE_TEMPLATES["generic"]


def detect_amount_role(text, fact_kind="occ", *, is_ledger_tx=False):
    """对涉金额记录明确区分 主张(claimed) / 实付(paid) / 试算(estimated)。"""
    if fact_kind == "est":
        return "estimated"
    if is_ledger_tx:
        return "paid"
    s = str(text or "")
    if not _AMOUNT_MENTION_RE.search(s):
        return ""
    if _EST_ROLE_RE.search(s):
        return "estimated"
    if _CLAIMED_ROLE_RE.search(s):
        return "claimed"
    if _PAID_ROLE_RE.search(s):
        return "paid"
    return ""


def classify_fact_for_template(fact, template_id, issue_titles=None):
    """保守初归：按生效模板将事实归入对应争点；无法可靠判定时诚实保留在兜底槽位（绝不硬塞）。"""
    state = fact.get("state") or "occ"
    ftype = fact.get("t") or "other"
    title = str(fact.get("title") or "")
    rec_texts = " ".join(
        f"{r.get('nature', '')} {r.get('q', '')}" for r in (fact.get("raw_records") or fact.get("recs") or [])
    )
    joined = f"{title} {rec_texts}".strip()

    # 1) 劳动合同解除争议专项模板（L-01..L-06, L-99）
    if template_id == "labor_termination" or (issue_titles and "L-01" in issue_titles):
        if _L04_AUTH_RE.search(joined):
            return "L-04"
        if _L02_RULE_RE.search(title) or (_L02_RULE_RE.search(joined) and not _L01_TERM_RE.search(title)):
            return "L-02"
        if _L06_POST_RE.search(title) or (state == "est" and _AMOUNT_MENTION_RE.search(joined)):
            return "L-06"
        if _L05_PAY_RE.search(title) or _L05_PAY_RE.search(joined):
            return "L-05"
        if _L01_TERM_RE.search(title):
            return "L-01"
        if _L03_FACT_RE.search(joined):
            return "L-03"
        if _L01_TERM_RE.search(joined):
            return "L-01"
        if _L06_POST_RE.search(joined):
            return "L-06"
        return "L-99"

    # 2) 通用模板（G-01..G-04, G-99）与买卖合同卖方模板（I-01..I-04, I-99）
    use_generic = bool(
        template_id == "generic" or (issue_titles and "I-01" not in issue_titles and "G-01" in issue_titles)
    )
    i1 = "G-01" if use_generic else "I-01"
    i2 = "G-02" if use_generic else "I-02"
    i3 = "G-03" if use_generic else "I-03"
    i4 = "G-04" if use_generic else "I-04"
    i99 = "G-99" if use_generic else "I-99"

    if state == "agr" or ftype == "agree":
        return i1
    if state == "est":
        return i4

    if _DEDUCT_DISPUTE_RE.search(title) and any(k in title for k in ("退", "扣", "余", "尚欠", "解除", "辞退", "调岗", "降薪", "异议")):
        return i4
    if ftype == "pay" or _REAL_MONEY_RE.search(title):
        return i3
    if ftype == "perf" or _WORK_PERF_RE.search(joined):
        return i2
    if _REAL_MONEY_RE.search(joined):
        return i3
    if _DEDUCT_DISPUTE_RE.search(joined):
        return i4
    if _CONTRACT_REL_RE.search(joined):
        return i1
    return i99
