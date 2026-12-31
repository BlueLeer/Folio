"""第2步确定性跨文档核查、异构多页 PDF 逐页分型与多页拍照合同可撤销逻辑归组引擎。

所有输出严格遵循法律中立与坐标锚定底线：
- 每条核查线索均双侧/多侧锚定真实存在的 doc + item + page（不伪造条目）；
- 绝不把时间差、同日记录或单方通知金额自动断言为“矛盾”或“已证实”，仅输出中性待核提示；
- 不物理改动任何源页索引、span ID 或手写 OCR 原值。
"""

import hashlib
import re
from collections import defaultdict
from datetime import date

from folio.core import doc_refs

CLAUSE_NUM = re.compile(r"第([一二三四五六七八九十百\d]+)条")
PAGE_FOOTER = re.compile(r"^\s*(\d{1,2})\s*$")
DATE_RANGE = re.compile(
    r"(20\d{2})年(\d{1,2})月(\d{1,2})日\s*(?:至|到|-|~|—)\s*(?:(20\d{2})年)?(\d{1,2})月(\d{1,2})日"
)
MD_RE = re.compile(r"(?:(20\d{2})年)?(\d{1,2})月(\d{1,2})日")
SALARY_RE = re.compile(
    r"(?:税前)?(?:基本工资|岗位工资|薪酬标准|月薪|工资标准)[^。；\n]{0,12}?(\d[\d,]*(?:\.\d+)?)\s*元\s*/?\s*月"
)
NEAR_ID_RE = re.compile(r"(?:身份证号(?:码)?|公民身份号码)[：:\s]*([0-9A-Za-z]{14,19})")
COURIER_NO_RE = re.compile(r"(?<!\d)(\d{12,15})(?!\d)")
TABLE_REMARK_HINT = re.compile(r"申请|请假|扣除|外出|公干|出差|加班|审批|补卡|实际缺岗")
PROJ_CODE_RE = re.compile(r"(?<![A-Za-z])([A-Za-z]{2,6})(?![A-Za-z])")
COMMON_ASCII_STOP = {"PDF", "JPG", "PNG", "CHN", "RMB", "CNY", "APP", "HOT", "ZIP", "PPT", "DOC", "DOCX", "OK", "QQ", "COM", "WWW"}

ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
ID_CHECK_CHARS = "10X98765432"


def _valid_id(code):
    s = (code or "").upper()
    if not re.fullmatch(r"\d{17}[\dX]", s):
        return False
    try:
        date(int(s[6:10]), int(s[10:12]), int(s[12:14]))
    except ValueError:
        return False
    return ID_CHECK_CHARS[sum(int(ch) * w for ch, w in zip(s[:17], ID_WEIGHTS)) % 11] == s[17]


def _find_page_match(doc, pattern):
    """按页扫描 OCR 正文，返回首次命中的 (0-based page, Match) 列表，避免跨页拼接丢失真实页码。"""
    hits = []
    for pg, txt in enumerate(doc.get("text") or []):
        for m in pattern.finditer(txt or ""):
            hits.append((pg, m))
    return hits


def _pick_item_on_page(doc, page=None, keyword=None, *, strict_page=False):
    """优先在指定页内匹配真实摘录；strict_page=True 时绝不跨页回退到第 1 页封面。"""
    items = doc.get("items") or []
    if not items:
        return None
    if page is not None:
        pool = [x for x in items if int(x.get("page") or 0) == int(page)]
        if not pool:
            if strict_page:
                return None
            pool = items
    else:
        pool = items
    if keyword:
        hit = next((x for x in pool if re.search(keyword, x.get("text", "") + x.get("title", ""))), None)
        if hit:
            return hit
        if strict_page:
            return None
    key_hit = next((x for x in pool if x.get("key")), None)
    return key_hit or pool[0]


def _pick_spans_on_page(doc, page, keyword):
    """在指定页的 OCR spans 中定位命中关键词的行，提供精准 span 级原图高亮。"""
    if page is None or not keyword:
        return [], []
    matched = [
        s
        for s in (doc.get("spans") or [])
        if int(s.get("page") or 0) == int(page) and re.search(keyword, str(s.get("text") or ""))
    ]
    if not matched:
        return [], []
    sids = [str(s["id"]) for s in matched if s.get("id")]
    regs = [list(s["box"]) for s in matched if isinstance(s.get("box"), (list, tuple)) and len(s["box"]) == 4]
    return sids, regs


def _pick_item(doc, page=None, keyword=None):
    """兼容旧调用签名：非严格页模式挑选锚点 item。"""
    return _pick_item_on_page(doc, page=page, keyword=keyword, strict_page=False)


def _target(doc, it=None, page=None, keyword=None, label=None, *, idx=None, role="", snippet="", strict_page=False):
    if not isinstance(doc, dict) or not doc.get("id"):
        return None
    ref_idx = idx if idx is not None else doc_refs.build_index({"docs": [doc]})
    if it is not None:
        return doc_refs.make_target(
            ref_idx,
            doc,
            page=it.get("page", page or 0),
            item=it,
            role=role,
            snippet=snippet,
            label=label,
        )
    if strict_page and page is not None:
        matched_it = _pick_item_on_page(doc, page=page, keyword=keyword, strict_page=True)
        if matched_it:
            return doc_refs.make_target(
                ref_idx,
                doc,
                page=page,
                item=matched_it,
                role=role,
                snippet=snippet,
                label=label,
            )
        sids, regs = _pick_spans_on_page(doc, page, keyword)
        if sids:
            return doc_refs.make_target(
                ref_idx,
                doc,
                page=page,
                item="",
                sids=sids,
                regions=regs,
                precision="span",
                role=role,
                snippet=snippet,
                label=label,
            )
        # 无法定位到具体摘录或行时，诚实定位到该准确页的整页视图，绝不跳错页到第 1 页封面
        return doc_refs.make_target(
            ref_idx,
            doc,
            page=page,
            item="",
            sids=[],
            regions=[],
            precision="page",
            role=role,
            snippet=snippet,
            label=label,
        )
    picked = _pick_item_on_page(doc, page=page, keyword=keyword, strict_page=False)
    if picked:
        return doc_refs.make_target(
            ref_idx,
            doc,
            page=picked.get("page", page or 0),
            item=picked,
            role=role,
            snippet=snippet,
            label=label,
        )
    return doc_refs.make_target(
        ref_idx,
        doc,
        page=page or 0,
        item="",
        precision="page",
        role=role,
        snippet=snippet,
        label=label,
    )


def _classify_page_role(text):
    compact = re.sub(r"\s+", "", text or "")
    if not compact:
        return "空白页", {}
    if re.search(r"快递费用|取件员|已验视|签收档", compact) or (
        "寄" in compact and "收" in compact and COURIER_NO_RE.search(compact)
    ):
        m = COURIER_NO_RE.search(compact)
        return "快递底单", {"tracking_no": m.group(1) if m else ""}
    if re.search(r"关于.{2,24}的通知|通知书|特此通知|决定书|律师函", compact):
        return "通知正文", {}
    if re.search(r"统计表|明细表", compact) and re.search(r"序号|日期|缺勤|小时|备注|金额", compact):
        return "明细统计表", {}
    if re.search(r"第[一二三四五六七八九十]+条", compact) and re.search(r"甲方|乙方|合同", compact):
        return "合同正文", {}
    return "通用页面", {}


def enrich_multipage_doc(doc):
    """对多页非版面文档（如异构 PDF）执行逐页分型，并把统计表中的实质备注提炼为重点条。"""
    if doc.get("profile") or doc.get("pages", 1) < 2:
        doc.pop("page_roles", None)
        return
    roles = []
    texts = doc.get("text") or []
    for pg in range(doc["pages"]):
        txt = texts[pg] if pg < len(texts) else ""
        role, meta = _classify_page_role(txt)
        roles.append(dict(page=pg, role=role, **meta))

        # 若为明细统计表，确保其中包含实质说明的“备注”段落进入 items 并标为重点
        if role == "明细统计表":
            pg_items = [it for it in doc.get("items", []) if it.get("page") == pg]
            remark_hits = [
                it
                for it in pg_items
                if len(re.sub(r"\s+", "", it.get("text", ""))) >= 12
                and TABLE_REMARK_HINT.search(it.get("text", ""))
            ]
            for it in remark_hits[:3]:
                if it.get("title") in ("原文摘录", "段落摘录"):
                    it["title"] = "表格备注"
                if not it.get("pinned"):
                    it["key"] = True
            # 若统计表备注在原始 spans 中被拆成相邻短行且尚未形成长 item，也按几何归并一条可追溯表格备注
            if not remark_hits:
                pg_spans = [s for s in doc.get("spans", []) if s.get("page") == pg and s.get("box")]
                rem_spans = [
                    s
                    for s in pg_spans
                    if s["box"][0] >= 0.55 and len(re.sub(r"\s+", "", s.get("text", ""))) >= 4
                ]
                rem_spans.sort(key=lambda s: (s["box"][1], s["box"][0]))
                joined = "".join(s["text"].strip() for s in rem_spans)
                if len(re.sub(r"\s+", "", joined)) >= 12 and TABLE_REMARK_HINT.search(joined):
                    sids = [s["id"] for s in rem_spans]
                    regs = [s["box"] for s in rem_spans]
                    iid = hashlib.sha256(f"{doc['id']}:tblremark:{','.join(sids)}".encode()).hexdigest()[:16]
                    if not any(x["id"] == iid for x in doc.get("items", [])):
                        doc["items"].append(
                            dict(
                                id=iid,
                                title="表格备注",
                                text=joined,
                                page=pg,
                                box=regs[0],
                                regions=regs,
                                sid=sids[0],
                                sids=sids,
                                rid=None,
                                status="pending",
                                key=True,
                            )
                        )
    doc["page_roles"] = roles


def detect_photo_contract_groups(case):
    """检测连续单页拍照合同（如封面+须知+页码3..12+第一条..第十四条），生成可撤销逻辑归组。

    绝不修改原 doc 的 refs、page 或 span ID。
    """
    docs = [d for d in case.get("docs", []) if not d.get("ignored")]
    candidates = []
    for idx, d in enumerate(docs):
        if d.get("ignored") or d.get("profile") or d.get("pages", 1) != 1:
            continue
        fname = d.get("filename", "")
        if not re.search(r"\.(?:jpe?g|png)$", fname, re.I):
            continue
        txt = "\n".join(d.get("text") or [])
        clauses = CLAUSE_NUM.findall(txt)
        is_contract_like = (
            d.get("category") == "合同材料"
            or bool(clauses)
            or bool(re.search(r"劳动合同|买卖合同|租赁合同|甲方.*乙方|签订注意事项", txt))
        )
        # 排除独立通知书（如《岗位调整通知书》虽含“劳动合同”字样，但本身是通知书）
        if re.search(r"通知书|关于.+的通知|决定书", txt[:120]):
            is_contract_like = False
        if not is_contract_like:
            continue
        # 检测底部页码（位于页面下 18% 的独立 1-2 位数字）
        page_num = None
        for s in d.get("spans", []):
            b = s.get("box")
            if b and b[1] >= 0.80:
                m = PAGE_FOOTER.fullmatch(s.get("text", ""))
                if m:
                    page_num = int(m.group(1))
                    break
        candidates.append((idx, d, page_num, clauses))

    # 切分连续索引（允许中间最多隔 1 份，且至少 3 份以上才构成多页拍照合同组）
    groups = []
    cur = []
    for entry in candidates:
        if cur and entry[0] - cur[-1][0] > 2:
            if len(cur) >= 3:
                groups.append(cur)
            cur = []
        cur.append(entry)
    if len(cur) >= 3:
        groups.append(cur)

    out = []
    for g_idx, grp in enumerate(groups, 1):
        doc_ids = [x[1]["id"] for x in grp]
        nums = [x[2] for x in grp if x[2] is not None]
        clauses = [c for x in grp for c in x[3]]
        title_hint = "劳动合同" if any("劳动合同" in "\n".join(x[1].get("text") or []) for x in grp) else "多页合同"
        out.append(
            dict(
                id=f"G-CONTRACT-{g_idx}",
                kind="photo_contract",
                title=title_hint,
                docs=doc_ids,
                page_numbers=nums,
                clause_count=len(clauses),
                reversible=True,
            )
        )
    case["doc_groups"] = out
    return out


def _audit_multipage_roles(case, idx=None):
    idx = idx or doc_refs.build_index(case)
    findings = []
    foreign_roles = {"快递底单", "明细统计表", "银行回单", "发票", "收据", "医疗文书", "考勤记录"}
    for d in case.get("docs", []):
        if d.get("pages", 1) >= 2 and not d.get("profile"):
            if not d.get("page_roles"):
                enrich_multipage_doc(d)
            roles = d.get("page_roles") or []
            substantive = [r["role"] for r in roles if r["role"] not in ("空白页", "通用页面")]
            distinct = list(dict.fromkeys(substantive))
            if len(distinct) < 2:
                continue
            # 多页合同正文（如 12 页拍照劳动合同）偶有一页条款被误判为「通知正文」，仅当混入真正异质附页（快递底单/统计表/回单等）时才提示
            contract_pages = sum(1 for r in roles if r["role"] == "合同正文")
            if len(roles) >= 4 and contract_pages >= len(roles) * 0.45:
                if not any(role in foreign_roles for role in distinct):
                    continue
            parts = []
            targets = []
            d_label = idx.doc_label(d)
            for r in roles:
                if r["role"] == "空白页":
                    continue
                extra = f"（单号 {r['tracking_no']}）" if r.get("tracking_no") else ""
                parts.append(f"第{r['page'] + 1}页 {r['role']}{extra}")
                t = _target(
                    d,
                    page=r["page"],
                    idx=idx,
                    role=r["role"],
                    snippet=r.get("tracking_no") or "",
                    strict_page=True,
                )
                if t:
                    targets.append(t)
            if targets:
                role_set = set(distinct)
                if "快递底单" in role_set and "明细统计表" in role_set:
                    advice = "审查时请注意分别核对送达凭证与附表备注。"
                elif "快递底单" in role_set:
                    advice = "审查时请注意分别核对正文内容与送达凭证。"
                elif "明细统计表" in role_set:
                    advice = "审查时请注意分别核对正文内容与附表备注。"
                else:
                    advice = "审查时请注意按各页文书性质分别核对。"
                body_text = f"本文件含 {len(distinct)} 类页面：{'、'.join(parts)}。{advice}"
                findings.append(
                    dict(
                        rule_id="multipage_heterogeneous",
                        topic_base="多页异构材料",
                        topic=f"多页异构材料 · {d_label}",
                        text=body_text,
                        semantic_basis=dict(roles=distinct, parts=parts),
                        legacy_v1=dict(topic=f"多页异构材料 · {d['id']}", text=body_text),
                        targets=targets,
                    )
                )
    return findings


def _audit_same_day_timestamps(case, idx=None):
    """同日精确时刻对照（考勤进出场 HH:MM vs 医疗报告时间 HH:MM），仅作中性待核提示。"""
    idx = idx or doc_refs.build_index(case)
    att_by_day = defaultdict(list)
    rep_by_day = defaultdict(list)
    for d in case.get("docs", []):
        if d.get("profile") == "attendance":
            for it in d.get("items", []):
                if it.get("status") == "doubtful":
                    continue
                vals = it.get("values") or {}
                if str(it.get("code", "")).startswith("punch:") and vals.get("date") and vals.get("events"):
                    att_by_day[vals["date"]].append((d, it, vals["events"]))
        elif d.get("profile") == "report":
            for it in d.get("items", []):
                if it.get("status") == "doubtful":
                    continue
                vals = it.get("values") or {}
                if it.get("code") == "reported" and vals.get("date") and vals.get("time"):
                    rep_by_day[vals["date"]].append((d, it, vals["time"]))

    findings = []
    for day_str, reps in rep_by_day.items():
        atts = att_by_day.get(day_str) or []
        for ad, ait, events in atts:
            ins = sorted(t for t, act in events if act in ("进场", "签到"))
            outs = sorted(t for t, act in events if act in ("出场", "签退"))
            if not outs:
                continue
            out_t = outs[-1]
            in_t = ins[0] if ins else ""
            for rd, rit, rep_t in reps:
                if rep_t[:5] < out_t[:5] and (not in_t or rep_t[:5] > in_t[:5]):
                    t1 = _target(ad, ait, idx=idx, role="考勤出场", snippet=out_t[:5])
                    t2 = _target(rd, rit, idx=idx, role="检查报告", snippet=rep_t[:5])
                    if t1 and t2:
                        in_note = f"（当日进场 {in_t[:5]}）" if in_t else ""
                        topic = f"同日时刻待核 · {day_str}"
                        text = (
                            f"检查报告时间为 {rep_t[:5]}，早于当日考勤出场时间 {out_t[:5]}{in_note}。"
                            "报告时间、到院时间与考勤打卡时间含义各自独立，请结合就医与离场经过核实。"
                        )
                        findings.append(
                            dict(
                                rule_id="same_day_timestamp",
                                topic_base=topic,
                                topic=topic,
                                text=text,
                                semantic_basis=dict(day=day_str, rep_t=rep_t[:5], out_t=out_t[:5], in_t=in_t[:5]),
                                legacy_v1=dict(topic=topic, text=text),
                                targets=[t1, t2],
                            )
                        )
    return findings


def _audit_bank_project_echo(case, idx=None):
    """缺对方户名的银行流水详情 vs 同案他笔专户/考勤项目代号候选呼应。"""
    idx = idx or doc_refs.build_index(case)
    missing_cp = []
    project_refs = []
    for d in case.get("docs", []):
        if d.get("profile") == "bank":
            cp_item = next((x for x in d.get("items", []) if x.get("code") == "counterparty" and x.get("status") != "doubtful"), None)
            det_item = next((x for x in d.get("items", []) if x.get("code") == "details" and x.get("status") != "doubtful"), None)
            if cp_item:
                cp_txt = (cp_item.get("values") or {}).get("counterparty") or cp_item.get("text", "")
                codes = {c.upper() for c in PROJ_CODE_RE.findall(cp_txt) if c.upper() not in COMMON_ASCII_STOP}
                if codes:
                    project_refs.append((d, cp_item, codes, cp_txt))
            elif det_item:
                det_txt = (det_item.get("values") or {}).get("details") or det_item.get("text", "")
                codes = {c.upper() for c in PROJ_CODE_RE.findall(det_txt) if c.upper() not in COMMON_ASCII_STOP}
                if codes:
                    missing_cp.append((d, det_item, codes, det_txt))
        elif d.get("profile") == "attendance":
            team_item = next((x for x in d.get("items", []) if x.get("code") == "team" and x.get("status") != "doubtful"), None)
            if team_item:
                proj = (team_item.get("values") or {}).get("project") or team_item.get("text", "")
                codes = {c.upper() for c in PROJ_CODE_RE.findall(proj) if c.upper() not in COMMON_ASCII_STOP}
                if codes:
                    project_refs.append((d, team_item, codes, proj))

    findings = []
    for md, mit, mcodes, mtxt in missing_cp:
        matched_refs = []
        shared = set()
        for rd, rit, rcodes, _ in project_refs:
            inter = mcodes & rcodes
            if inter:
                shared |= inter
                t = _target(rd, rit, idx=idx, role="呼应材料")
                if t and not any(x["doc"] == t["doc"] for x in matched_refs):
                    matched_refs.append(t)
        if matched_refs and shared:
            mt = _target(md, mit, idx=idx, role="缺户名流水")
            if mt:
                code_str = "、".join(sorted(shared))
                m_lbl = idx.doc_label(md, book=True)
                legacy_text = (
                    f"{md['title']} 缺对方户名，但详情栏含代号“{code_str}”（{mtxt}），"
                    "与同卷他份材料项目名称呼应。仅作核查线索，付款主体仍需完整银行回单核实。"
                )
                findings.append(
                    dict(
                        rule_id="bank_project_echo",
                        topic_base="项目代号候选呼应",
                        topic="项目代号候选呼应",
                        text=(
                            f"{m_lbl} 缺对方户名，但详情栏含代号“{code_str}”（{mtxt}），"
                            "与同卷他份材料项目名称呼应。仅作核查线索，付款主体仍需完整银行回单核实。"
                        ),
                        semantic_basis=dict(codes=sorted(shared), detail=mtxt),
                        legacy_v1=dict(topic="项目代号候选呼应", text=legacy_text),
                        targets=[mt] + matched_refs,
                    )
                )
    return findings


def _audit_salary_delta(case, idx=None):
    """不同文书间月薪标准差异待核（如合同约定基本工资 vs 单方调岗通知薪酬标准）。"""
    idx = idx or doc_refs.build_index(case)
    found = []
    for d in case.get("docs", []):
        if d.get("profile") == "chat":
            continue
        hits = _find_page_match(d, SALARY_RE)
        if not hits:
            continue
        pg, m = hits[0]
        raw_amt = m.group(1).replace(",", "")
        try:
            amt = float(raw_amt)
        except ValueError:
            continue
        if amt < 500 or amt > 500000:
            continue
        full_head = "\n".join(d.get("text") or [])[:120]
        is_notice = bool(re.search(r"通知书|调整|调岗", d.get("title", "") + full_head))
        nature = "单方通知" if is_notice else "合同约定"
        t = _target(
            d,
            page=pg,
            keyword=re.escape(m.group(1)),
            idx=idx,
            role=nature,
            snippet=m.group(0),
            strict_page=True,
        )
        if t:
            found.append((d, amt, m.group(0), nature, t))

    if len(found) < 2:
        return []
    distinct_amts = {round(x[1], 2) for x in found}
    if len(distinct_amts) < 2:
        return []
    # 只在存在不同性质文书或显著差异（>= 15%）时提示
    hi = max(found, key=lambda x: x[1])
    lo = min(found, key=lambda x: x[1])
    if hi[0]["id"] == lo[0]["id"] or (hi[1] - lo[1]) / max(hi[1], 1) < 0.15:
        return []
    # 保留全部涉薪资材料作为跳转目标（高低两份居前）
    targets = [hi[4], lo[4]]
    seen_dids = {hi[0]["id"], lo[0]["id"]}
    for item in found:
        if item[0]["id"] not in seen_dids:
            seen_dids.add(item[0]["id"])
            targets.append(item[4])
    hi_lbl = idx.doc_label(hi[0], book=True)
    lo_lbl = idx.doc_label(lo[0], book=True)
    return [
        dict(
            rule_id="salary_standard_delta",
            topic_base="薪资标准差异待核",
            topic="薪资标准差异待核",
            text=(
                f"{hi_lbl}（{hi[3]}）记载“{hi[2]}”，"
                f"{lo_lbl}（{lo[3]}）记载“{lo[2]}”。"
                "两份文书性质、计薪口径及实际发放情况各自独立，请对照工资流水与签收情况核实。"
            ),
            semantic_basis=dict(
                hi_amt=round(hi[1], 2),
                lo_amt=round(lo[1], 2),
                hi_snippet=hi[2],
                lo_snippet=lo[2],
            ),
            legacy_v1=dict(
                topic="薪资标准差异待核",
                text=(
                    f"{hi[0]['id']}（{hi[3]}）记载“{hi[2]}”，"
                    f"{lo[0]['id']}（{lo[3]}）记载“{lo[2]}”。"
                    "两份文书性质、计薪口径及实际发放情况各自独立，请对照工资流水与签收情况核实。"
                ),
            ),
            targets=targets,
        )
    ]


def _audit_id_ocr_anomalies(case, idx=None):
    """同案证件号疑似手写/扫描 OCR 错读双出处提示（绝不自动覆写原值）。"""
    idx = idx or doc_refs.build_index(case)
    valid_ids = []
    bad_ids = []
    for d in case.get("docs", []):
        if d.get("profile") == "chat":
            continue
        for pg, m in _find_page_match(d, NEAR_ID_RE):
            raw = m.group(1)
            is_ok = _valid_id(raw)
            t = _target(
                d,
                page=pg,
                keyword=re.escape(raw[:8]),
                idx=idx,
                role="清晰对照页" if is_ok else "异常识别页",
                snippet=raw.upper() if is_ok else raw,
                strict_page=True,
            )
            if not t:
                continue
            if is_ok:
                valid_ids.append((d, raw.upper(), t))
            else:
                bad_ids.append((d, raw, t))
    if not valid_ids or not bad_ids:
        return []
    findings = []
    for bd, braw, bt in bad_ids:
        # 仅当与同案清晰证件号共享前 6 位行政区划码（高度疑似同一主体）时提示
        peers = [v for v in valid_ids if v[0]["id"] != bd["id"] and v[1][:6] == braw[:6]]
        if not peers:
            continue
        peer_targets = []
        peer_entries = []
        seen_docs = set()
        for pd, clean_val, pt in peers:
            if pd["id"] not in seen_docs:
                seen_docs.add(pd["id"])
                peer_targets.append(pt)
                peer_entries.append((pd, clean_val))
        distinct_clean = list(dict.fromkeys(cv for _, cv in peer_entries))
        bd_lbl = idx.doc_label(bd)
        bd_book = idx.doc_label(bd, book=True)
        peer_books = "、".join(idx.doc_label(pd, book=True) for pd, _ in peer_entries[:3])
        if len(peer_entries) > 3:
            peer_books += f" 等 {len(peer_entries)} 份材料"
        if len(distinct_clean) == 1:
            peer_desc = f"同卷 {peer_books} 记载清晰证件号 {distinct_clean[0]}。"
        else:
            peer_desc = (
                "同卷 "
                + "、".join(f"{idx.doc_label(pd, book=True)}（{cv}）" for pd, cv in peer_entries[:3])
                + " 记载了不同清晰证件号，请分别对照核实。"
            )
        legacy_text = (
            f"{bd['id']} 身份证号栏识别为“{braw}”（位数或校验位异常，疑似手写/扫描错读）；"
            f"同卷 {'、'.join(p['doc'] for p in peer_targets[:2])} 记载清晰证件号 {distinct_clean[0]}。"
            "系统不作自动替换，请对照原图核实是否为同一主体。"
        )
        findings.append(
            dict(
                rule_id="id_ocr_anomaly",
                topic_base="证件号 OCR 异常待核",
                topic=f"证件号 OCR 异常待核 · {bd_lbl}",
                text=(
                    f"{bd_book} 身份证号栏识别为“{braw}”（位数或校验位异常，疑似手写/扫描错读）；"
                    f"{peer_desc}"
                    "系统不作自动替换，请对照原图核实是否为同一主体。"
                ),
                semantic_basis=dict(bad_raw=braw, peer_ids=sorted(distinct_clean)),
                legacy_v1=dict(topic=f"证件号 OCR 异常待核 · {bd['id']}", text=legacy_text),
                targets=[bt] + peer_targets,
            )
        )
    return findings


def _audit_period_chat_overlap(case, idx=None):
    """非聊天通知/统计表所涉日期区间 × 微信/短信正文时间标记的同日重合线索。"""
    idx = idx or doc_refs.build_index(case)
    periods = []
    for d in case.get("docs", []):
        if d.get("profile") == "chat":
            continue
        for pg, m in _find_page_match(d, DATE_RANGE):
            y1, m1, d1, y2, m2, d2 = m.groups()
            y2 = y2 or y1
            try:
                s_dt = date(int(y1), int(m1), int(d1))
                e_dt = date(int(y2), int(m2), int(d2))
            except ValueError:
                continue
            # 聚焦 15 天至 180 天内的涉争议期间（排除 3 年期合同期限）
            if 15 <= (e_dt - s_dt).days <= 180:
                t = _target(
                    d,
                    page=pg,
                    keyword=f"{y1}年{m1}月{d1}日",
                    idx=idx,
                    role="期间主文书",
                    snippet=f"{s_dt.isoformat()} 至 {e_dt.isoformat()}",
                    strict_page=True,
                )
                if t:
                    periods.append((d, s_dt, e_dt, t))
                    break
    if not periods:
        return []

    # 收集聊天/短信中 OCR 正文明确可见的月日时间标记（只取真实 OCR time_label，不猜文件名）
    chat_dates = []
    for d in case.get("docs", []):
        if d.get("profile") != "chat":
            continue
        for it in d.get("items", []):
            if it.get("status") == "doubtful" or (it.get("values") or {}).get("meta_noise"):
                continue
            tl = (it.get("values") or {}).get("time_label") or ""
            m = MD_RE.search(tl)
            if not m:
                continue
            yr, mo, dy = m.groups()
            chat_dates.append((d, it, int(yr) if yr else None, int(mo), int(dy), f"{int(mo)}月{int(dy)}日"))

    findings = []
    for pd, s_dt, e_dt, pt in periods:
        matched_docs = {}
        matched_labels = []
        for cd, cit, yr, mo, dy, lbl in chat_dates:
            check_y = yr or s_dt.year
            try:
                cdt = date(check_y, mo, dy)
            except ValueError:
                continue
            if s_dt <= cdt <= e_dt:
                if cd["id"] not in matched_docs:
                    t = _target(cd, cit, idx=idx, role="同期沟通", snippet=lbl)
                    if t:
                        matched_docs[cd["id"]] = t
                if lbl not in matched_labels:
                    matched_labels.append(lbl)
        if len(matched_docs) >= 2:
            sample_days = "、".join(matched_labels[:5])
            pd_lbl = idx.doc_label(pd)
            pd_book = idx.doc_label(pd, book=True)
            legacy_text = (
                f"{pd['id']} 涉及期间 {s_dt.isoformat()} 至 {e_dt.isoformat()}，"
                f"卷内共有 {len(matched_docs)} 份微信/短信截图正文时间标记落在该期间内（含 {sample_days} 等）。"
                "仅提示时间重合，具体内容及是否系履行职务需逐条核对原件。"
            )
            findings.append(
                dict(
                    rule_id="period_chat_overlap",
                    topic_base="同期沟通记录线索",
                    topic=f"同期沟通记录线索 · {pd_lbl}",
                    text=(
                        f"{pd_book} 涉及期间 {s_dt.isoformat()} 至 {e_dt.isoformat()}，"
                        f"卷内共有 {len(matched_docs)} 份微信/短信截图正文时间标记落在该期间内（含 {sample_days} 等）。"
                        "仅提示时间重合，具体内容及是否系履行职务需逐条核对原件。"
                    ),
                    semantic_basis=dict(
                        start=s_dt.isoformat(),
                        end=e_dt.isoformat(),
                        chat_count=len(matched_docs),
                        days=matched_labels[:8],
                    ),
                    legacy_v1=dict(topic=f"同期沟通记录线索 · {pd['id']}", text=legacy_text),
                    targets=[pt] + list(matched_docs.values()),
                )
            )
    return findings


def _audit_photo_contract_groups(case, idx=None):
    idx = idx or doc_refs.build_index(case)
    groups = detect_photo_contract_groups(case)
    findings = []
    docs_by_id = {d["id"]: d for d in case.get("docs", [])}
    for g in groups:
        grp_docs = [docs_by_id[did] for did in g["docs"] if did in docs_by_id]
        targets = [
            t
            for k, d_obj in enumerate(grp_docs, 1)
            for t in (_target(d_obj, idx=idx, role=f"第{k}页"),)
            if t
        ]
        if not targets:
            continue
        pg_note = (
            f"、页码 {min(g['page_numbers'])}–{max(g['page_numbers'])}"
            if len(g["page_numbers"]) >= 2
            else ""
        )
        first_lbl = idx.doc_label(grp_docs[0], book=True)
        last_lbl = idx.doc_label(grp_docs[-1], book=True)
        legacy_text = (
            f"检测到 {len(g['docs'])} 份连续单页拍照材料（{g['docs'][0]} 至 {g['docs'][-1]}，"
            f"共见 {g['clause_count']} 处条款号{pg_note}），疑似同一份《{g['title']}》。"
            "已建立可撤销逻辑归组并保持原页与坐标独立，合并前请核对封面与骑缝。"
        )
        findings.append(
            dict(
                rule_id="photo_contract_group",
                topic_base="多页拍照合同归组建议",
                topic=f"多页拍照合同归组建议 · {g['title']}（{len(g['docs'])}页）",
                text=(
                    f"检测到 {len(g['docs'])} 份连续单页拍照材料（首份 {first_lbl} 至末份 {last_lbl}，"
                    f"共见 {g['clause_count']} 处条款号{pg_note}），疑似同一份《{g['title']}》。"
                    "已建立可撤销逻辑归组并保持原页与坐标独立，合并前请核对封面与骑缝。"
                ),
                semantic_basis=dict(title=g["title"], doc_count=len(g["docs"]), clause_count=g["clause_count"]),
                legacy_v1=dict(
                    topic=f"多页拍照合同归组建议 · {g['docs'][0]}–{g['docs'][-1]}",
                    text=legacy_text,
                ),
                targets=targets,
            )
        )
    return findings


def _doc_source_status(doc):
    p = doc.get("profile")
    full = "\n".join(doc.get("text") or [])[:200]
    if p in ("report", "certificate"):
        return "医疗记载(待核)"
    if p == "attendance":
        return "考勤记载(待核)"
    if p == "bank":
        return "流水记载(待核)"
    if p == "business":
        return "工商登记"
    if re.search(r"通知书|关于.+的通知|决定书|律师函", doc.get("title", "") + full):
        return "单方通知(待核)"
    if doc.get("category") == "合同材料" or re.search(r"合同|协议", doc.get("title", "")):
        return "合同约定(待核)"
    return "文书记载(待核)"


def _anchor_doc_score(doc):
    """挑选适合作为 Stage-1 检索线索源的高信息量非聊天文书。"""
    if doc.get("profile") == "chat":
        return -1
    txt = "\n".join(doc.get("text") or [])
    score = 0
    if re.search(r"解除|调岗|调整|通知书|决定书|律师函|工伤|骨折|退还", doc.get("title", "") + txt[:300]):
        score += 12
    if SALARY_RE.search(txt) or DATE_RANGE.search(txt):
        score += 8
    if doc.get("profile") in ("certificate", "report", "bank", "attendance"):
        score += 5
    if doc.get("pages", 1) >= 2:
        score += 3
    return score


def build_structured_cues(case, *, use_ai=False, model_dir=None):
    """构建带出处坐标与状态的 Stage-1 结构化检索线索（防自由文本幻觉级联）。

    1. 确定性线索：直接从核心非聊天文书及跨文档待核发现提取，100% 源自 OCR 原文；
    2. 可选 8B 精炼线索（use_ai=True）：只喂给高信息量核心文书（最多 4 份），
       对返回的 doc 与 keywords 逐字校验是否真实存在于该文书原文，状态由程序机械标注为“待核”，
       严禁出现“已证实/违约/违法”等升级词。
    """
    from folio.ai import runner as ai_runner

    UPGRADE_BAN = re.compile(r"已证实|证实|已认定|构成工伤|违约|违法|属实|必然|确系|已构成")
    docs = [d for d in case.get("docs", []) if not d.get("ignored")]
    by_id = {d["id"]: d for d in docs}
    cues = []
    seen = set()

    # 1) 确定性检索线索：从高信号文书提取日期区间、薪资/金额与关键事件
    ranked_anchors = sorted(
        [d for d in docs if _anchor_doc_score(d) >= 5],
        key=lambda d: (-_anchor_doc_score(d), d["id"]),
    )
    for d in ranked_anchors[:6]:
        full = "\n".join(d.get("text") or [])
        status = _doc_source_status(d)
        t_ref = _target(d)
        if not t_ref:
            continue
        snippets = []
        kws = []
        m_range = DATE_RANGE.search(full)
        if m_range:
            y1, m1, d1, y2, m2, d2 = m_range.groups()
            y2 = y2 or y1
            snippets.append(f"涉及期间 {y1}-{int(m1):02d}-{int(d1):02d} 至 {y2}-{int(m2):02d}-{int(d2):02d}")
            kws.extend([f"{int(m1)}月", f"{int(m2)}月"])
        m_sal = SALARY_RE.search(full)
        if m_sal:
            snippets.append(m_sal.group(0))
            kws.append(m_sal.group(1))
        for kw in ("解除劳动合同", "岗位调整", "脱岗", "缺勤", "退还", "开发报建", "企划专员", "工伤", "骨折", "工资", "加班"):
            if kw in full and kw not in kws:
                kws.append(kw)
        if not snippets and kws:
            snippets.append("涉及 " + "、".join(kws[:4]))
        if snippets:
            sig = (d["id"], snippets[0])
            if sig not in seen:
                seen.add(sig)
                cues.append(
                    dict(
                        doc=d["id"],
                        page=t_ref["page"],
                        item=t_ref["item"],
                        source_status=status,
                        cue=f"{d['title']}（{status}）：{'；'.join(snippets[:2])}",
                        keywords=kws[:6],
                        origin="deterministic",
                    )
                )

    # 2) 可选 8B 轻量 Stage-1 线索提炼（严格逐字回查校对）
    if use_ai and ranked_anchors and ai_runner.available(model_dir):
        ai_docs = ranked_anchors[:4]
        payload = {
            "任务": "线索提炼",
            "核心文书": [
                {
                    "doc": d["id"],
                    "标题": d.get("title", d["id"]),
                    "性质": _doc_source_status(d),
                    "重点原文": [
                        it["text"][:180]
                        for it in (d.get("items") or [])
                        if it.get("key")
                    ][:4]
                    or ["\n".join(d.get("text") or [])[:320]],
                }
                for d in ai_docs
            ],
        }
        ans_list = ai_runner.run_jobs([payload], per_job_timeout=30.0, load_grace=45.0, total_timeout=90.0, model_dir=model_dir)
        ans = ans_list[0] if ans_list and isinstance(ans_list[0], dict) else {}
        allowed_ids = {d["id"] for d in ai_docs}
        for raw in (ans.get("cues") or [])[:4]:
            if not isinstance(raw, dict):
                continue
            did = str(raw.get("doc") or "").strip()
            if did not in allowed_ids:
                continue
            d = by_id[did]
            full_norm = re.sub(r"\s+", "", "\n".join(d.get("text") or []))
            focus = re.sub(r"\s+", "", str(raw.get("focus") or "")).strip("：:。.")
            if not focus or len(focus) < 8 or len(focus) > 48 or UPGRADE_BAN.search(focus):
                continue
            # 关键词必须逐字存在于源文档 OCR 原文（防止幻觉关键词）
            raw_kws = raw.get("keywords") if isinstance(raw.get("keywords"), list) else []
            grounded_kws = [
                str(k).strip()
                for k in raw_kws
                if isinstance(k, str) and 2 <= len(k.strip()) <= 16 and re.sub(r"\s+", "", k) in full_norm
            ]
            if not grounded_kws:
                continue
            t_ref = _target(d, keyword=re.escape(grounded_kws[0]))
            if not t_ref:
                continue
            status = _doc_source_status(d)
            sig = (did, focus[:16])
            if sig in seen:
                continue
            seen.add(sig)
            cues.append(
                dict(
                    doc=did,
                    page=t_ref["page"],
                    item=t_ref["item"],
                    source_status=status,
                    cue=f"{d['title']}（{status}）：{focus}",
                    keywords=grounded_kws[:5],
                    origin="ai_verified",
                )
            )
    case["auto_cues"] = cues
    return cues


def audit(case):
    """汇总全部确定性跨文档核查线索（不修改原件、自动排除已忽略材料、全部双侧/多侧锚定）。"""
    active_case = dict(case, docs=[d for d in (case.get("docs") or []) if not d.get("ignored")])
    idx = doc_refs.build_index(active_case)
    out = []
    out.extend(_audit_multipage_roles(active_case, idx=idx))
    out.extend(_audit_same_day_timestamps(active_case, idx=idx))
    out.extend(_audit_bank_project_echo(active_case, idx=idx))
    out.extend(_audit_salary_delta(active_case, idx=idx))
    out.extend(_audit_id_ocr_anomalies(active_case, idx=idx))
    out.extend(_audit_period_chat_overlap(active_case, idx=idx))
    out.extend(_audit_photo_contract_groups(active_case, idx=idx))
    return out
