"""P1 交付底座：跨案由通用「分组式证据目录（拟对外）」与「内部核验底稿与补证清单（仅内部）」。

核心原则（符合中国大陆诉讼庭审实务与 BOUNDARIES.md）：
1. 按「证据组」编排，而非“1个文件=1条证据”：
   - 自动智能成组：身份证正反面合并、同对象微信/短信会话合并、多页拍照合同合并、银行流水合并、
     考勤记录合并、医疗诊断与检查记录合并；疑似重复拍摄照片自动检出并默认放入“未入目录（疑似重复）”池待律师确认；
   - 律师完全掌控：支持新建组、合并两组、将单件移入指定组、拆出单独成组、调整举证顺序、移出/恢复、
     编辑组名/证据形态/证明目的/对外备注，以及一键重置智能分组；新增材料自动补入不漏件。
2. 内外稿严格物理分离：
   - 对外《证据目录》绝不混入内部冲突分析、策略风险、批注与未入目录材料；
   - 内部《核验底稿与补证清单》首页醒目标注「仅限内部使用 · 严禁直接对外提交」，并完整记载未入目录材料原因。
3. 双档兼容与确定性过期联动：
   - 有/无 case_facts 均可完整生成；两份 A4 .docx 均字节级 SHA-256 可复现；
   - 任何事实、OCR、裁决或分组/证明目的改动立即触发对应内容指纹变化，工作台标明旧稿过期。
"""

import hashlib
import io
import json
import re
from datetime import datetime

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Mm, Pt

import chat_summary
import cross_audit
import decisions
import evidence
import facts_export
import reading

EVIDENCE_FORMS = (
    "原件",
    "复印件",
    "电子数据（原始载体待核）",
    "扫描件/照片（待核原件）",
    "公证书/官方调取件",
    "待核",
)

# 中国诉讼举证常见编排顺序：主体 → 合同 → 履行/考勤 → 收付款 → 沟通 → 医疗/损害 → 其他
_CAT_ORDER = {
    "主体材料": 10,
    "合同协议": 20,
    "履行交付": 30,
    "考勤记录": 35,
    "收付款记录": 40,
    "沟通记录": 50,
    "医疗记录": 60,
    "其他材料": 80,
}


def _default_form_for_docs(docs):
    profs = {d.get("profile") or "" for d in docs}
    if profs and profs.issubset({"chat", "sms", "bank", "attendance"}):
        return "电子数据（原始载体待核）"
    if profs & {"chat", "sms", "bank", "attendance"}:
        return "电子数据及扫描件（待核原件）"
    return "扫描件/照片（待核原件）"


def _source_summary_multi(case, docs):
    src_by_id = {s["id"]: s for s in case.get("sources") or []}
    grouped = []
    for doc in docs:
        for sid, pg in doc.get("refs") or []:
            fname = (src_by_id.get(sid) or {}).get("filename") or sid
            if grouped and grouped[-1][0] == fname:
                grouped[-1][1].append(pg + 1)
            else:
                grouped.append((fname, [pg + 1]))
    parts = []
    for fname, pgs in grouped:
        if len(pgs) == 1:
            parts.append(f"{fname}（第{pgs[0]}页）")
        elif pgs == list(range(pgs[0], pgs[-1] + 1)):
            parts.append(f"{fname}（第{pgs[0]}-{pgs[-1]}页）")
        else:
            parts.append(f"{fname}（第{','.join(str(x) for x in pgs[:6])}{'…' if len(pgs) > 6 else ''}页）")
    return parts or [d.get("filename") or d.get("id", "") for d in docs]


def _neutral_text(s, limit=120):
    """仅做空白规范化与长度截断，不再静默删字以免破坏“违约金/违约责任”等合法法律名词。"""
    t = re.sub(r"\s+", " ", str(s or "")).strip()
    return t[:limit]


def _doc_richness(doc):
    """在疑似重复拍摄的两张照片中，选择信息量更完整、更清晰的一张作为默认保留件。"""
    items = doc.get("items") or []
    txt_len = sum(len(t or "") for t in (doc.get("text") or []))
    key_cnt = sum(1 for it in items if it.get("key"))
    verify_cnt = sum(1 for it in items if it.get("verify"))
    edited_cnt = sum(1 for it in items if it.get("edited"))
    return (edited_cnt, len(items), key_cnt, -verify_cnt, txt_len, doc.get("id", ""))


def _detect_duplicate_exclusions(case, *, _audits=None):
    """基于 evidence.audit 中的“疑似重复”线索，自动挑出更完整件，返回 {dup_doc_id: reason}。"""
    docs_by_id = {d["id"]: d for d in case.get("docs") or []}
    dup_map = {}
    audits = _audits if _audits is not None else evidence.audit(case)
    for a in audits:
        topic = a.get("topic") or ""
        if "重复" not in topic:
            continue
        dids = []
        for tg in a.get("targets") or []:
            did = tg.get("doc")
            if did and did in docs_by_id and did not in dids:
                dids.append(did)
        if len(dids) < 2:
            continue
        # 保留信息最完整的一张，其余标为疑似重复建议剔除（用户可随时恢复）
        ranked = sorted(dids, key=lambda x: _doc_richness(docs_by_id[x]), reverse=True)
        keeper = ranked[0]
        for dup_id in ranked[1:]:
            if dup_id not in dup_map:
                dup_map[dup_id] = f"疑似与 {keeper}（{docs_by_id[keeper].get('title') or keeper}）重复拍摄，默认移出对外目录（可一键恢复）"
    return dup_map


def _clean_conv_title(raw_title):
    t = str(raw_title or "").strip()
    if not t or t.startswith("未命名") or len(t) <= 1:
        return ""
    # 过滤明显 OCR 乱码网名（含过多特殊符号或括号不成对）
    if re.search(r"[/\\|@#$%^&*<>]", t) or (t.count("（") != t.count("）")):
        return ""
    return t[:20]


def suggest_evidence_groups(case, *, _audits=None):
    """按中国诉讼庭审惯例自动将原始散件聚合成「证据组」，并把疑似重复照片放入待确认剔除池。"""
    docs = list(case.get("docs") or [])
    docs_by_id = {d["id"]: d for d in docs}
    dup_exclusions = _detect_duplicate_exclusions(case, _audits=_audits)
    assigned = set(dup_exclusions.keys())
    groups = []

    def _add_group(title, category, doc_ids, order_hint=None):
        clean_ids = [did for did in doc_ids if did in docs_by_id and did not in assigned]
        if not clean_ids:
            return
        assigned.update(clean_ids)
        gid = f"G{len(groups) + 1:02d}"
        groups.append(
            dict(
                gid=gid,
                title=title,
                category=category,
                docs=clean_ids,
                form="",
                purpose="",
                note="",
                excluded=False,
                _order=order_hint if order_hint is not None else _CAT_ORDER.get(category, 80),
            )
        )

    # 1) 身份证明（身份证正反面合并）
    id_docs = [d["id"] for d in docs if d.get("profile") in ("idfront", "idback") and d["id"] not in assigned]
    if id_docs:
        _add_group("身份证明材料（身份证）", "主体材料", id_docs, 10)

    # 2) 企业工商登记信息
    biz_docs = [d["id"] for d in docs if d.get("profile") == "business" and d["id"] not in assigned]
    if biz_docs:
        _add_group("工商登记信息", "主体材料", biz_docs, 12)

    # 3) 多页拍照合同/文件组（复用 cross_audit.detect_photo_contract_groups）
    photo_groups = case.get("doc_groups") or cross_audit.detect_photo_contract_groups(case)
    for pg in photo_groups or []:
        dids = [x for x in (pg.get("docs") or []) if x in docs_by_id and x not in assigned]
        if len(dids) >= 2:
            g_title = str(pg.get("title") or "多页拍照合同").strip()
            cat = docs_by_id[dids[0]].get("category") or "合同协议"
            _add_group(f"{g_title}（共 {len(dids)} 页）", cat, dids, 20)

    # 4) 考勤记录合并
    att_docs = [d["id"] for d in docs if d.get("profile") == "attendance" and d["id"] not in assigned]
    if att_docs:
        _add_group(f"考勤记录（共 {len(att_docs)} 页）" if len(att_docs) > 1 else docs_by_id[att_docs[0]].get("title", "考勤记录"), "考勤记录", att_docs, 35)

    # 5) 银行交易/收付款记录合并
    bank_docs = [d["id"] for d in docs if d.get("profile") == "bank" and d["id"] not in assigned]
    if bank_docs:
        _add_group(f"银行交易记录（共 {len(bank_docs)} 笔）" if len(bank_docs) > 1 else docs_by_id[bank_docs[0]].get("title", "银行交易记录"), "收付款记录", bank_docs, 40)

    # 6) 沟通记录（复用 chat_summary.group_conversations）
    chat_docs_set = {d["id"] for d in docs if d.get("profile") in ("chat", "sms") and d["id"] not in assigned}
    if chat_docs_set:
        convs = chat_summary.group_conversations(case)
        loose_chat_ids = []
        for cv in convs:
            c_dids = [did for did in (cv.get("docs") or []) if did in chat_docs_set and did not in assigned]
            if not c_dids:
                continue
            ctype = cv.get("type") or "direct"
            clean_name = _clean_conv_title(cv.get("title"))
            if len(c_dids) >= 2 or (ctype == "group" and clean_name):
                prefix = "短信记录" if ctype == "sms" else ("微信群聊记录" if ctype == "group" else "微信聊天记录")
                label = f"{prefix}（{clean_name}，共 {len(c_dids)} 页）" if clean_name else f"{prefix}（共 {len(c_dids)} 页）"
                _add_group(label, "沟通记录", c_dids, 50)
            else:
                loose_chat_ids.extend(c_dids)
        # 其余零散单张聊天截图（未归入多人会话或乱码网名）合并为一组，避免每张截图占一条证据
        rem_chat = [d["id"] for d in docs if d["id"] in chat_docs_set and d["id"] not in assigned]
        all_loose = list(dict.fromkeys([x for x in loose_chat_ids if x not in assigned] + rem_chat))
        if all_loose:
            title = f"微信沟通记录截图（共 {len(all_loose)} 页）" if len(all_loose) > 1 else (docs_by_id[all_loose[0]].get("title") or "微信沟通记录截图")
            _add_group(title, "沟通记录", all_loose, 52)

    # 7) 医疗诊断与检查记录合并（病情证明 + DR/影像检查报告）
    med_docs = [d["id"] for d in docs if d.get("profile") in ("certificate", "report") and d["id"] not in assigned]
    if med_docs:
        _add_group("医疗就诊与影像检查记录" if len(med_docs) > 1 else (docs_by_id[med_docs[0]].get("title") or "医疗记录"), "医疗记录", med_docs, 60)

    # 8) 其余独立文书（合同、通知书、送货单、发票、其他）保持各自独立成组
    for d in docs:
        if d["id"] in assigned:
            continue
        cat = d.get("category") or "其他材料"
        _add_group(d.get("title") or d["id"], cat, [d["id"]], _CAT_ORDER.get(cat, 25 if "合同" in (d.get("title") or "") else 70))

    groups.sort(key=lambda g: (g.pop("_order", 80), g["docs"][0]))
    for idx, g in enumerate(groups, 1):
        g["gid"] = f"G{idx:02d}"

    excluded = [
        dict(doc_id=did, reason=reason)
        for did, reason in sorted(dup_exclusions.items(), key=lambda kv: kv[0])
    ]
    return groups, excluded


def _resolve_groups_state(case, *, _audits=None):
    """返回当前生效的 (groups_spec, excluded_spec, is_custom)，确保新增材料永不静默丢失。"""
    docs_by_id = {d["id"]: d for d in case.get("docs") or []}
    custom_groups = case.get("evidence_groups")
    custom_excluded = case.get("evidence_excluded")
    if isinstance(custom_groups, list):
        groups = []
        seen = set()
        for idx, g in enumerate(custom_groups, 1):
            if not isinstance(g, dict):
                continue
            dids = [did for did in (g.get("docs") or []) if did in docs_by_id and did not in seen]
            if not dids:
                continue
            seen.update(dids)
            groups.append(
                dict(
                    gid=str(g.get("gid") or f"G{idx:02d}"),
                    title=str(g.get("title") or docs_by_id[dids[0]].get("title") or dids[0]).strip(),
                    category=str(g.get("category") or docs_by_id[dids[0]].get("category") or "其他材料").strip(),
                    docs=dids,
                    form=str(g.get("form") or "").strip(),
                    purpose=str(g.get("purpose") or "").strip(),
                    note=str(g.get("note") or "").strip(),
                    excluded=bool(g.get("excluded")),
                )
            )
        excluded = []
        for ex in (custom_excluded or []):
            if isinstance(ex, dict) and ex.get("doc_id") in docs_by_id and ex["doc_id"] not in seen:
                seen.add(ex["doc_id"])
                excluded.append(dict(doc_id=ex["doc_id"], reason=str(ex.get("reason") or "律师移出对外目录")))
        # 补入任何新导入但尚未归组的材料（完整性守恒：零静默漏件）
        for d in case.get("docs") or []:
            if d["id"] not in seen:
                seen.add(d["id"])
                groups.append(
                    dict(
                        gid=f"G{len(groups) + 1:02d}",
                        title=d.get("title") or d["id"],
                        category=d.get("category") or "其他材料",
                        docs=[d["id"]],
                        form="",
                        purpose="",
                        note="",
                        excluded=False,
                    )
                )
        return groups, excluded, True

    groups, excluded = suggest_evidence_groups(case, _audits=_audits)
    # 兼容旧版单件 evidence_meta（如曾对某单件编辑过形态/证明目的/剔除）
    meta_map = case.get("evidence_meta") if isinstance(case.get("evidence_meta"), dict) else {}
    if meta_map:
        excl_by_id = {e["doc_id"]: e for e in excluded}
        for did, ov in meta_map.items():
            if not isinstance(ov, dict) or did not in docs_by_id:
                continue
            if ov.get("excluded"):
                for g in groups:
                    if did in g["docs"]:
                        g["docs"].remove(did)
                if did not in excl_by_id:
                    excl_by_id[did] = dict(doc_id=did, reason=str(ov.get("note") or "律师移出对外目录"))
        groups = [g for g in groups if g["docs"]]
        excluded = list(excl_by_id.values())
        for g in groups:
            if len(g["docs"]) == 1:
                ov = meta_map.get(g["docs"][0]) or {}
                if ov.get("form"):
                    g["form"] = str(ov["form"])
                if ov.get("purpose"):
                    g["purpose"] = str(ov["purpose"])
                if ov.get("note"):
                    g["note"] = str(ov["note"])
    return groups, excluded, False


def _default_group_purpose(title, docs, linked_facts):
    """为整个证据组生成严格克制的拟证明事项初稿（绝不升级定性、不夹带法律评价词）。"""
    if linked_facts:
        titles = []
        all_stmt = True
        all_agr = True
        for lf in linked_facts:
            ft = _neutral_text(lf.get("title"), 30)
            if ft and ft not in titles:
                titles.append(ft)
            if not lf.get("stmt_only"):
                all_stmt = False
            if lf.get("state") != "agr":
                all_agr = False
        body = "；".join(titles[:4])
        if all_agr:
            return f"反映本组《{title}》中关于“{body}”的约定内容（合同/文件约定，实际履行另核）。"
        if all_stmt:
            return f"反映本组《{title}》中关于“{body}”的沟通/陈述记载（系单方或对话陈述，待结合其他证据核实）。"
        return f"反映本组《{title}》记载的{body}等相关事实。"

    # 无 case_facts 时的纯本地兜底
    profs = {d.get("profile") or "" for d in docs}
    if profs <= {"idfront", "idback"}:
        return "反映当事人的自然人身份信息（姓名、证件号码、住址等）。"
    if profs == {"business"}:
        return "反映相关企业的工商登记主体信息（名称、统一社会信用代码、法定代表人、住所等）。"
    if profs == {"attendance"}:
        return f"反映本组考勤页面（共 {len(docs)} 页）记载的进出场打卡及统计信息（统计口径以原件核对为准）。"
    if profs == {"bank"}:
        return f"反映本组银行交易截图（共 {len(docs)} 笔）记载的交易时间、户名及入账/转账金额（款项性质待核）。"
    if profs <= {"certificate", "report"}:
        return f"反映本组医疗文书（共 {len(docs)} 份）记载的就诊日期、检查情况、临床印象及处理建议。"
    if profs <= {"chat", "sms"}:
        return f"反映本组沟通记录（共 {len(docs)} 页）中双方往来陈述内容（发言人身份与事实真实性待结合其他证据核实）。"

    snippets = []
    for doc in docs:
        items = [it for it in (doc.get("items") or []) if not (it.get("values") or {}).get("meta_noise")]
        for it in ([x for x in items if x.get("key")][:2] or items[:1]):
            txt = _neutral_text(it.get("text"), 32)
            lbl = _neutral_text(it.get("title"), 16)
            piece = f"{lbl}（{txt}）" if (lbl and txt and lbl not in txt) else (txt or lbl)
            if piece and piece not in snippets:
                snippets.append(piece)
            if len(snippets) >= 3:
                break
        if len(snippets) >= 3:
            break
    if snippets:
        return f"反映《{title}》记载的{'；'.join(snippets)}。"
    return f"反映《{title}》原件记载内容（待律师核定具体证明目的）。"


def build_evidence_list(case, *, _dv=None, _audits=None):
    """构造新版「分组式通用证据目录」视图模型（兼容有/无 case_facts，支持律师自由编组）。"""
    docs_by_id = {d["id"]: d for d in case.get("docs") or []}
    cf = case.get("case_facts") if isinstance(case.get("case_facts"), dict) else {}
    facts_by_doc = {}
    for f in cf.get("facts") or []:
        for r in f.get("recs") or []:
            did = r.get("d")
            if not did:
                continue
            arr = facts_by_doc.setdefault(did, [])
            if not any(x["id"] == f["id"] for x in arr):
                arr.append(
                    dict(
                        id=f["id"],
                        title=f.get("title", ""),
                        state=f.get("state", "occ"),
                        state_label=f.get("state_label", "已发生"),
                        stmt_only=bool(f.get("stmt_only")),
                        doc=did,
                        page=r.get("page", 0),
                        item=r.get("item", ""),
                        sids=r.get("sids") or [],
                        regions=r.get("regions") or [],
                    )
                )

    dv = _dv if _dv is not None else decisions.reconcile(case)
    unresolved_docs = set()
    for t in dv["targets"]:
        dec = t.get("decision")
        if not (dec and dec.get("state") == "active"):
            for opt in t.get("options") or []:
                if opt.get("doc"):
                    unresolved_docs.add(opt["doc"])
            for tg in t.get("targets") or []:
                if tg.get("doc"):
                    unresolved_docs.add(tg["doc"])

    groups_spec, excluded_spec, is_custom = _resolve_groups_state(case, _audits=_audits)

    rows = []
    seq = 0
    pending_groups = 0
    total_included_docs = 0
    total_included_pages = 0

    for g in groups_spec:
        gdocs = [docs_by_id[did] for did in g["docs"] if did in docs_by_id]
        if not gdocs:
            continue
        linked = []
        seen_fids = set()
        for d in gdocs:
            for lf in facts_by_doc.get(d["id"], []):
                if lf["id"] not in seen_fids:
                    seen_fids.add(lf["id"])
                    linked.append(lf)

        verify_cnt = sum(sum(1 for it in (d.get("items") or []) if it.get("verify")) for d in gdocs)
        doubtful_cnt = sum(sum(1 for it in (d.get("items") or []) if it.get("status") == "doubtful") for d in gdocs)
        recheck_cnt = sum(sum(1 for it in (d.get("items") or []) if it.get("recheck")) for d in gdocs)
        all_checked = all(
            bool(d.get("checked")) and all(it.get("status") == "confirmed" for it in (d.get("items") or []))
            for d in gdocs
        )
        has_conflict = any(d["id"] in unresolved_docs for d in gdocs)

        review_reasons = []
        if verify_cnt:
            review_reasons.append(f"{verify_cnt} 项原件待辨")
        if doubtful_cnt:
            review_reasons.append(f"{doubtful_cnt} 项标记待核实")
        if recheck_cnt:
            review_reasons.append(f"{recheck_cnt} 项 OCR 修订待复核")
        if has_conflict:
            review_reasons.append("关联跨材料分歧待裁决")
        if not all_checked and not review_reasons:
            review_reasons.append("组内尚有材料未整件确认")

        pages = sum(int(d.get("pages") or len(d.get("refs") or []) or 1) for d in gdocs)
        form = g["form"] or _default_form_for_docs(gdocs)
        purpose = g["purpose"] or _default_group_purpose(g["title"], gdocs, linked)
        excluded = bool(g.get("excluded"))

        if excluded:
            row_seq = 0
            code = "未入"
        else:
            seq += 1
            row_seq = seq
            code = f"证据{seq}"
            total_included_docs += len(gdocs)
            total_included_pages += pages
            if review_reasons:
                pending_groups += 1

        rows.append(
            dict(
                gid=g["gid"],
                seq=row_seq,
                code=code,
                doc_id=gdocs[0]["id"],
                docs=[d["id"] for d in gdocs],
                doc_count=len(gdocs),
                doc_details=[
                    dict(
                        doc_id=d["id"],
                        title=d.get("title") or d["id"],
                        pages=int(d.get("pages") or len(d.get("refs") or []) or 1),
                        checked=bool(d.get("checked")) and all(it.get("status") == "confirmed" for it in (d.get("items") or [])),
                        verify_count=sum(1 for it in (d.get("items") or []) if it.get("verify")),
                        doubtful_count=sum(1 for it in (d.get("items") or []) if it.get("status") == "doubtful"),
                    )
                    for d in gdocs
                ],
                title=g["title"],
                category=g["category"],
                pages=pages,
                source_files=_source_summary_multi(case, gdocs),
                form=form,
                purpose=purpose,
                purpose_edited=bool(g["purpose"]),
                note=g["note"],
                excluded=excluded,
                checked=all_checked,
                needs_review=bool(review_reasons),
                review_reasons=review_reasons,
                linked_facts=linked,
                verify_count=verify_cnt,
                doubtful_count=doubtful_cnt,
            )
        )

    excluded_pool = []
    for ex in excluded_spec:
        d = docs_by_id.get(ex["doc_id"])
        if not d:
            continue
        excluded_pool.append(
            dict(
                doc_id=d["id"],
                title=d.get("title") or d["id"],
                category=d.get("category") or "其他材料",
                pages=int(d.get("pages") or len(d.get("refs") or []) or 1),
                reason=ex.get("reason") or "未纳入对外目录",
            )
        )

    return dict(
        case_id=case["id"],
        case_name=reading.name(case),
        case_version=int(case.get("version") or 1),
        has_case_facts=bool(cf.get("facts")),
        is_custom_groups=is_custom,
        total_raw_docs=len(docs_by_id),
        included_count=seq,
        included_docs_count=total_included_docs,
        included_pages=total_included_pages,
        excluded_count=len(excluded_pool) + sum(1 for r in rows if r["excluded"]),
        pending_docs=pending_groups,
        forms=list(EVIDENCE_FORMS),
        rows=rows,
        excluded_pool=excluded_pool,
    )


def _client_question_for_conflict(t):
    kind = t.get("kind") or ""
    topic = t.get("topic") or "分歧事项"
    if kind == "date_conflict":
        return f"关于「{topic}」，卷内不同材料记载的日期不一致（{t.get('text', '')[:90]}），请核实以哪份材料或哪个日期为准，并补充相关凭证。"
    if kind == "amount_conflict":
        return f"关于「{topic}」，不同材料记载的金额或口径存在差异（{t.get('text', '')[:90]}），请说明具体构成并提供对账、流水或收据佐证。"
    if kind == "arith_mismatch":
        return f"关于「{topic}」，材料载明金额与按算式试算存在差额（{t.get('text', '')[:90]}），请核实是否存在扣减、分段标准或笔误。"
    return f"请核实「{topic}」相关情况：{t.get('text', '')[:100]}"


def build_internal_brief(case, *, _ev=None, _dv=None, _audits=None):
    """构造「内部核验底稿与补证清单」（仅内部使用，绝不混入对外证据目录）。"""
    dv = _dv if _dv is not None else decisions.reconcile(case)
    ev = _ev if _ev is not None else build_evidence_list(case, _dv=dv)
    audits = _audits if _audits is not None else evidence.audit(case)
    cf = case.get("case_facts") if isinstance(case.get("case_facts"), dict) else {}
    gap_checks = case.get("gap_checks") if isinstance(case.get("gap_checks"), dict) else {}
    custom_gaps = case.get("custom_gaps") if isinstance(case.get("custom_gaps"), list) else []

    conflicts = []
    seen_topics = set()
    for t in dv["targets"]:
        dec = t.get("decision")
        state = (dec or {}).get("state") or "pending"
        conflicts.append(
            dict(
                id=t["target_key"],
                source="case_facts",
                kind=t.get("kind", ""),
                topic=t["topic"],
                text=t["text"],
                state=state,
                stale=bool(dec and dec.get("stale")),
                stale_reason=(dec or {}).get("stale_reason", ""),
                chosen_label=(dec or {}).get("chosen_label", ""),
                targets=t.get("targets") or [
                    dict(doc=o["doc"], item=o.get("item", ""), title=o.get("doc", ""), page=o.get("page", 0), sids=o.get("sids") or [], regions=o.get("regions") or [])
                    for o in (t.get("options") or [])
                ],
            )
        )
        seen_topics.add(t["topic"])

    for idx, a in enumerate(audits, 1):
        if a.get("source") == "case_facts" or a.get("topic") in seen_topics:
            continue
        conflicts.append(
            dict(
                id=f"AUD-{idx:02d}",
                source="audit",
                kind=a.get("kind") or "audit",
                topic=a.get("topic") or f"核查线索 {idx}",
                text=a.get("text") or "",
                state="pending",
                stale=False,
                stale_reason="",
                chosen_label="",
                targets=a.get("targets") or [],
            )
        )

    stmt_only_facts = []
    for f in cf.get("facts") or []:
        if f.get("stmt_only"):
            recs = f.get("recs") or []
            stmt_only_facts.append(
                dict(
                    id=f["id"],
                    title=f.get("title", ""),
                    cites=[f"{r['d']} 第{(r.get('page') or 0) + 1}页" for r in recs],
                    targets=[
                        dict(doc=r["d"], item=r.get("item", ""), title=r.get("doc_title") or r["d"], page=r.get("page", 0), sids=r.get("sids") or [], regions=r.get("regions") or [])
                        for r in recs[:4]
                    ],
                )
            )

    doc_issues = []
    for d in case.get("docs") or []:
        did = d["id"]
        dtitle = d.get("title") or did
        for it in d.get("items") or []:
            if it.get("verify") or it.get("status") == "doubtful" or it.get("recheck"):
                kind = "doubtful" if it.get("status") == "doubtful" else ("recheck" if it.get("recheck") else "verify")
                reason = it.get("verify") or ("律师标记为待核实" if kind == "doubtful" else "OCR 原文已修订，请复核提取内容")
                doc_issues.append(
                    dict(
                        key=f"DOC-{did}-{it['id']}",
                        doc=did,
                        doc_title=dtitle,
                        item=it["id"],
                        page=it.get("page", 0),
                        title=it.get("title") or "待核条目",
                        text=it.get("text") or "",
                        kind=kind,
                        reason=reason,
                        targets=[
                            dict(
                                doc=did,
                                item=it["id"],
                                title=dtitle,
                                page=it.get("page", 0),
                                sids=it.get("sids") or ([it["sid"]] if it.get("sid") else []),
                                regions=it.get("regions") or ([it["box"]] if it.get("box") else []),
                            )
                        ],
                    )
                )

    client_questions = []
    seen_q_keys = set()

    def _add_q(qkey, priority, category, question, why, targets, custom=False):
        if qkey in seen_q_keys:
            return
        seen_q_keys.add(qkey)
        st = gap_checks.get(qkey) if isinstance(gap_checks.get(qkey), dict) else {}
        client_questions.append(
            dict(
                key=qkey,
                priority=priority,
                category=category,
                question=question,
                why=why,
                targets=targets or [],
                done=bool(st.get("done")),
                note=str(st.get("note") or ""),
                custom=custom,
            )
        )

    for cf_item in conflicts:
        if cf_item["state"] != "active":
            prio = "high" if cf_item["stale"] or cf_item["source"] == "case_facts" else "normal"
            _add_q(
                f"Q-CF-{hashlib.sha1(cf_item['id'].encode('utf-8')).hexdigest()[:10]}",
                prio,
                "冲突核实",
                _client_question_for_conflict(cf_item),
                cf_item["stale_reason"] or cf_item["text"][:100],
                cf_item["targets"],
            )

    for sf in stmt_only_facts:
        cites_s = "、".join(sf["cites"][:3])
        _add_q(
            f"Q-STMT-{sf['id']}",
            "high",
            "单方陈述补证",
            f"目前关于「{sf['title']}」仅有单方沟通/陈述记载（{cites_s}），请补充书面确认、第三方凭证、完整记录或履行证据。",
            "单方陈述难以单独认定客观事实，需补强客观佐证。",
            sf["targets"],
        )

    for di in doc_issues:
        _add_q(
            f"Q-DOC-{di['doc']}-{di['item']}",
            "high" if di["kind"] == "doubtful" else "normal",
            "原件待辨",
            f"请核对《{di['doc_title']}》第 {di['page'] + 1} 页「{di['title']}」（{di['reason']}），如有更清晰的原件照片或完整扫描件请补发。",
            di["reason"],
            di["targets"],
        )

    for cg in custom_gaps:
        if isinstance(cg, dict) and str(cg.get("question") or "").strip():
            _add_q(
                str(cg.get("key") or f"Q-CUSTOM-{len(client_questions) + 1}"),
                str(cg.get("priority") or "normal"),
                str(cg.get("category") or "律师补问"),
                str(cg["question"]).strip(),
                str(cg.get("why") or "律师手动添加的核实事项"),
                [],
                custom=True,
            )

    excluded_docs = list(ev["excluded_pool"]) + [
        dict(doc_id=r["gid"], title=r["title"], pages=r["pages"], reason=r["note"] or "整组移出对外目录")
        for r in ev["rows"]
        if r["excluded"]
    ]
    conflicts_pending = sum(1 for x in conflicts if x["state"] != "active")

    return dict(
        case_id=case["id"],
        case_name=reading.name(case),
        case_version=int(case.get("version") or 1),
        summary=dict(
            conflicts_total=len(conflicts),
            conflicts_pending=conflicts_pending,
            decisions_stale=dv["progress"]["stale"],
            unmatched_decisions=dv["progress"]["unmatched"],
            verify_items=sum(1 for x in doc_issues if x["kind"] == "verify"),
            doubtful_items=sum(1 for x in doc_issues if x["kind"] == "doubtful"),
            stmt_only_facts=len(stmt_only_facts),
            questions_total=len(client_questions),
            questions_done=sum(1 for q in client_questions if q["done"]),
            excluded_docs=len(excluded_docs),
        ),
        conflicts=conflicts,
        unmatched_decisions=dv["unmatched"],
        stmt_only_facts=stmt_only_facts,
        doc_issues=doc_issues,
        client_questions=client_questions,
        excluded_docs=excluded_docs,
    )


def deliverable_fingerprint(case, kind, *, _base=None, case_dir=None):
    """计算新版《证据目录》《内部核验底稿》或《委托人补证清单》的确定性 16 位内容指纹（经由统一快照层）。"""
    import snapshot

    base = _base if _base is not None else snapshot.build_shared_base(case, case_dir=case_dir)
    if kind == "evidence":
        snap = snapshot.resolve_case_snapshot(case, audience="external", _base=base)
        ev_full = base["ev"]
        m = snap["evidence"]
        canonical = dict(
            case_name=m["case_name"],
            included_doc_revs=snap["included_doc_revs"],
            included_decision_states=snap["included_decision_states"],
            ledger_fp=snap["ledger_fp"],
            rows=[
                dict(
                    gid=r["gid"],
                    code=r["code"],
                    docs=r["docs"],
                    title=r["title"],
                    category=r["category"],
                    pages=r["pages"],
                    source_files=r["source_files"],
                    form=r["form"],
                    purpose=r["purpose"],
                    note=r["note"],
                    needs_review=r["needs_review"],
                )
                for r in m["rows"]
            ],
            excluded_pool=[e["doc_id"] for e in ev_full["excluded_pool"]],
        )
    elif kind == "internal":
        snap = snapshot.resolve_case_snapshot(case, audience="internal", _base=base)
        m = snap["internal_brief"]
        canonical = dict(
            case_name=m["case_name"],
            doc_revs=snap["doc_revs"],
            ledger_fp=snap["ledger"]["fingerprint"],
            summary=m["summary"],
            conflicts=[
                dict(id=x["id"], topic=x["topic"], text=x["text"], state=x["state"], stale=x["stale"], chosen=x["chosen_label"])
                for x in m["conflicts"]
            ],
            stmt_only=[dict(id=x["id"], title=x["title"], cites=x["cites"]) for x in m["stmt_only_facts"]],
            doc_issues=[dict(key=x["key"], text=x["text"], reason=x["reason"], kind=x["kind"]) for x in m["doc_issues"]],
            questions=[dict(key=q["key"], q=q["question"], done=q["done"], note=q["note"]) for q in m["client_questions"]],
            excluded=[r["doc_id"] for r in m["excluded_docs"]],
        )
    elif kind == "client_checklist":
        snap = snapshot.resolve_case_snapshot(case, audience="client_checklist", _base=base)
        canonical = dict(
            case_name=snap["case_name"],
            questions=[
                dict(
                    key=q["key"],
                    priority=q["priority"],
                    category=q["category"],
                    question=q["question"],
                    done=q["done"],
                )
                for q in snap["questions"]
            ],
        )
    else:
        raise ValueError(f"未知交付类型: {kind}")
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _new_a4_doc(title):
    doc = Document()
    for sec in doc.sections:
        sec.page_width = Mm(210)
        sec.page_height = Mm(297)
        sec.top_margin = Mm(25.4)
        sec.bottom_margin = Mm(25.4)
        sec.left_margin = Mm(22.0)
        sec.right_margin = Mm(22.0)
    fixed_dt = datetime(2020, 1, 1, 0, 0, 0)
    doc.core_properties.author = "理卷 · Folio"
    doc.core_properties.title = title
    doc.core_properties.created = fixed_dt
    doc.core_properties.modified = fixed_dt
    style = doc.styles["Normal"]
    style.font.name = "Songti SC"
    style.font.size = Pt(10.5)
    return doc


def _style_docx_table(tbl, col_widths_mm):
    """统一专业律所 Word 表格排版：显式 A4 列宽、墨绿浅底表头、跨页自动重复表头行与清晰字号。"""
    tbl.autofit = False
    # 表头行跨页自动重复（tblHeader）+ 墨绿浅底 #E8F3EF + 加粗
    tr_pr = tbl.rows[0]._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:tblHeader"))
    for r_idx, row in enumerate(tbl.rows):
        for c_idx, cell in enumerate(row.cells):
            if c_idx < len(col_widths_mm):
                cell.width = Mm(col_widths_mm[c_idx])
            if r_idx == 0:
                tc_pr = cell._tc.get_or_add_tcPr()
                tc_pr.append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="E8F3EF"/>'))
            for para in cell.paragraphs:
                for run in para.runs:
                    run.font.name = "Songti SC"
                    run.font.size = Pt(9.5)
                    if r_idx == 0:
                        run.bold = True


def export_evidence_docx(case, *, _base=None):
    """导出拟对外《证据目录》A4 Word 文档（经由 external 白名单快照，分组庭审格式，字节级可复现）。"""
    import snapshot

    base = _base if _base is not None else snapshot.build_shared_base(case)
    snap = snapshot.resolve_case_snapshot(case, audience="external", _base=base)
    m = snap["evidence"]
    fp = deliverable_fingerprint(case, "evidence", _base=base)
    included = m["rows"]
    if not included:
        raise ValueError("证据目录中暂无纳入证据组，请先保留至少一组证据")

    doc = _new_a4_doc(f"{m['case_name']} · 证据目录")
    doc.add_heading("证 据 目 录", level=1)
    doc.add_paragraph(
        f"案卷名称：{m['case_name']} ｜ 版本：v{m['case_version']} ｜ 内容指纹：{fp[:8]} ｜ 共 {len(included)} 组证据（合计 {m['included_pages']} 页）"
    )
    gate = snap["pending_gate"]
    if gate["has_pending_blockers"]:
        doc.add_paragraph(
            f"【签核前提示】当前仍有 {gate['pending_groups']} 组证据待核、{gate['unresolved_conflicts']} 项待裁决分歧、{gate['stale_decisions']} 项过期裁决，请在正式提交前由承办律师对照原件最终确认并删除本提示行。"
        )

    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    headers = ["证据编号", "证据名称", "页数及来源", "证据形态", "证明目的", "备注"]
    for idx, h in enumerate(headers):
        tbl.rows[0].cells[idx].text = h

    for r in included:
        row = tbl.add_row().cells
        row[0].text = r["code"]
        row[1].text = r["title"]
        src_preview = "；".join(r["source_files"][:3]) + (f" 等 {len(r['source_files'])} 份原件" if len(r["source_files"]) > 3 else "")
        row[2].text = f"共 {r['pages']} 页（含 {r['doc_count']} 件）\n{src_preview}"
        row[3].text = r["form"]
        row[4].text = r["purpose"]
        remark_bits = []
        if r["note"]:
            remark_bits.append(r["note"])
        if r["needs_review"] and not r["note"]:
            remark_bits.append("待律师核对原件")
        row[5].text = "；".join(remark_bits)

    _style_docx_table(tbl, [18, 30, 32, 24, 42, 20])
    doc.add_paragraph("")
    doc.add_paragraph("提交人：________________        日期：______年____月____日")
    doc.add_paragraph(
        "（本目录由「理卷 · Folio」按证据组辅助整理，仅作律师起草与核对初稿；脱离工作台后不自动同步更新，请以承办律师最终签核版本为准。）"
    )

    buf = io.BytesIO()
    doc.save(buf)
    return facts_export._normalize_docx_zip(buf.getvalue())


def export_internal_docx(case, *, _base=None):
    """导出《内部核验底稿与补证清单》A4 Word 文档（经由 internal 快照，与对外稿物理分离，字节级可复现）。"""
    import snapshot

    base = _base if _base is not None else snapshot.build_shared_base(case)
    snap = snapshot.resolve_case_snapshot(case, audience="internal", _base=base)
    m = snap["internal_brief"]
    fp = deliverable_fingerprint(case, "internal", _base=base)
    s = m["summary"]

    doc = _new_a4_doc(f"{m['case_name']} · 内部核验底稿与补证清单")
    doc.add_heading(f"{m['case_name']} · 内部核验底稿与补证清单", level=1)
    doc.add_paragraph("【内部工作底稿 · 仅限承办律师与团队复核使用，严禁直接对外提交】")
    doc.add_paragraph(
        f"案卷版本：v{m['case_version']} ｜ 内容指纹：{fp[:8]} ｜ "
        f"未决冲突 {s['conflicts_pending']}/{s['conflicts_total']} ｜ 过期裁决 {s['decisions_stale']} ｜ "
        f"原件待辨/存疑 {s['verify_items'] + s['doubtful_items']} ｜ 单方陈述 {s['stmt_only_facts']} ｜ 补证问题 {s['questions_total']}"
    )

    doc.add_heading("一、给委托人的补证核实清单", level=2)
    if not m["client_questions"]:
        doc.add_paragraph("当前暂未识别到需要向委托人补证核实的缺口。")
    else:
        for idx, q in enumerate(m["client_questions"], 1):
            mark = "【已完成】" if q["done"] else ("【优先】" if q["priority"] == "high" else "【常规】")
            line = f"{idx}. {mark}[{q['category']}] {q['question']}"
            if q["note"]:
                line += f"（律师备注：{q['note']}）"
            doc.add_paragraph(line)

    doc.add_heading("二、跨材料冲突、异常与律师裁决状态", level=2)
    if not m["conflicts"] and not m["unmatched_decisions"]:
        doc.add_paragraph("当前无跨材料日期、金额、算式冲突或核查异常。")
    else:
        for c_item in m["conflicts"]:
            if c_item["state"] == "active":
                st = f"已裁决（{c_item['chosen_label'] or '已确认'}）"
            elif c_item["stale"]:
                st = f"【原裁决过期需复核】{c_item['stale_reason']}"
            else:
                st = "【待律师裁决】"
            doc.add_paragraph(f"• {c_item['topic']}：{c_item['text']} —— {st}")
        for u in m["unmatched_decisions"]:
            doc.add_paragraph(f"• 【未匹配历史裁决】{u.get('topic', '')}：{u.get('stale_reason', '')}")

    doc.add_heading("三、仅有单方陈述的事实（需补强客观证据）", level=2)
    if not m["stmt_only_facts"]:
        doc.add_paragraph("当前无仅凭单方陈述支撑的事实条目。")
    else:
        for sf in m["stmt_only_facts"]:
            doc.add_paragraph(f"• {sf['id']} · {sf['title']}（来源：{'、'.join(sf['cites'])}）")

    doc.add_heading("四、逐件原件待辨、待核实与 OCR 修订复核项", level=2)
    if not m["doc_issues"]:
        doc.add_paragraph("当前无逐件待辨或存疑条目。")
    else:
        for di in m["doc_issues"]:
            doc.add_paragraph(
                f"• [{di['doc']} 第{di['page'] + 1}页] {di['doc_title']} · {di['title']}：{di['text'][:80]}（{di['reason']}）"
            )

    if m["excluded_docs"]:
        doc.add_heading("五、未纳入对外证据目录的材料记录（含疑似重复照片）", level=2)
        for ex in m["excluded_docs"]:
            doc.add_paragraph(
                f"• {ex['doc_id']} · {ex['title']}（{ex['pages']} 页）" + (f" — {ex['reason']}" if ex.get("reason") else "")
            )

    buf = io.BytesIO()
    doc.save(buf)
    return facts_export._normalize_docx_zip(buf.getvalue())


def export_client_checklist_docx(case, *, _base=None):
    """导出拟发委托人的《补证核实清单》A4 Word 文档（经由 client_checklist 白名单快照，严禁夹带律师内部备注与冲突策略）。"""
    import snapshot

    base = _base if _base is not None else snapshot.build_shared_base(case)
    snap = snapshot.resolve_case_snapshot(case, audience="client_checklist", _base=base)
    fp = deliverable_fingerprint(case, "client_checklist", _base=base)
    s = snap["summary"]

    doc = _new_a4_doc(f"{snap['case_name']} · 委托人补证核实清单")
    doc.add_heading("补证核实清单", level=1)
    doc.add_paragraph(
        f"案卷名称：{snap['case_name']} ｜ 版本：v{snap['case_version']} ｜ 内容指纹：{fp[:8]} ｜ 待核实 {s['pending']} 项（优先 {s['high_priority']} 项）"
    )
    doc.add_paragraph("请您协助核对以下事项，并尽量提供清晰原件照片、完整原始载体或补充说明：")

    if not snap["questions"]:
        doc.add_paragraph("当前暂无需补充核实的事项。")
    else:
        for idx, q in enumerate(snap["questions"], 1):
            mark = "【已核实】" if q["done"] else ("【优先】" if q["priority"] == "high" else "【常规】")
            doc.add_paragraph(f"{idx}. {mark}[{q['category']}] {q['question']}")

    doc.add_paragraph("")
    doc.add_paragraph("（本清单由承办律师根据现有材料整理，请按序回复或补充相应材料原件/清晰扫描件。）")

    buf = io.BytesIO()
    doc.save(buf)
    return facts_export._normalize_docx_zip(buf.getvalue())


def _materialize_groups(case):
    groups, excluded, _ = _resolve_groups_state(case)
    case["evidence_groups"] = groups
    case["evidence_excluded"] = excluded
    return groups, excluded


def _re_gid(groups):
    for i, g in enumerate(groups, 1):
        g["gid"] = f"G{i:02d}"


def apply_deliverable_op(case, body):
    """处理律师对分组证据目录与补证核实清单的编辑操作。"""
    op = str((body or {}).get("op") or "").strip()

    if op == "reset_groups":
        case.pop("evidence_groups", None)
        case.pop("evidence_excluded", None)
        case.pop("evidence_meta", None)
        return {"reset": True}

    if op == "group_edit":
        groups, _ = _materialize_groups(case)
        gid = str(body.get("gid") or "").strip()
        target = next((g for g in groups if g["gid"] == gid), None)
        if not target:
            raise ValueError("未找到指定证据组")
        if "title" in body and str(body.get("title") or "").strip():
            target["title"] = str(body["title"]).strip()[:120]
        if "form" in body:
            form = str(body.get("form") or "").strip()[:40]
            target["form"] = form
        if "purpose" in body:
            target["purpose"] = str(body.get("purpose") or "").strip()[:1000]
        if "note" in body:
            target["note"] = str(body.get("note") or "").strip()[:300]
        if "excluded" in body:
            target["excluded"] = bool(body.get("excluded"))
        return target

    if op == "group_move":
        groups, _ = _materialize_groups(case)
        gid = str(body.get("gid") or "").strip()
        delta = -1 if body.get("dir") == "up" else 1
        idx = next((i for i, g in enumerate(groups) if g["gid"] == gid), -1)
        if idx < 0:
            raise ValueError("未找到指定证据组")
        nxt = idx + delta
        if 0 <= nxt < len(groups):
            groups[idx], groups[nxt] = groups[nxt], groups[idx]
            _re_gid(groups)
        return {"moved": gid}

    if op == "group_merge":
        groups, _ = _materialize_groups(case)
        src_gid = str(body.get("src_gid") or "").strip()
        dst_gid = str(body.get("dst_gid") or "").strip()
        if src_gid == dst_gid:
            raise ValueError("不能将证据组合并到自身")
        src = next((g for g in groups if g["gid"] == src_gid), None)
        dst = next((g for g in groups if g["gid"] == dst_gid), None)
        if not src or not dst:
            raise ValueError("未找到要合并的证据组")
        for did in src["docs"]:
            if did not in dst["docs"]:
                dst["docs"].append(did)
        groups.remove(src)
        _re_gid(groups)
        return dst

    if op == "doc_move":
        """将单份材料移入指定组、拆出独立成组(dst_gid='__new__')、或移出对外目录(dst_gid='__exclude__')。"""
        groups, excluded = _materialize_groups(case)
        did = str(body.get("doc") or "").strip()
        dst_gid = str(body.get("dst_gid") or "").strip()
        docs_by_id = {d["id"]: d for d in case.get("docs") or []}
        if did not in docs_by_id:
            raise ValueError("未找到指定材料")
        # 先从原组或剔除池中移除
        for g in list(groups):
            if did in g["docs"]:
                g["docs"].remove(did)
                if not g["docs"]:
                    groups.remove(g)
        excluded[:] = [e for e in excluded if e["doc_id"] != did]

        if dst_gid == "__exclude__":
            excluded.append(dict(doc_id=did, reason=str(body.get("reason") or "律师移出对外目录")[:160]))
        elif dst_gid == "__new__":
            d = docs_by_id[did]
            groups.append(
                dict(
                    gid=f"G{len(groups) + 1:02d}",
                    title=d.get("title") or did,
                    category=d.get("category") or "其他材料",
                    docs=[did],
                    form="",
                    purpose="",
                    note="",
                    excluded=False,
                )
            )
        else:
            dst = next((g for g in groups if g["gid"] == dst_gid), None)
            if not dst:
                raise ValueError("目标证据组不存在")
            dst["docs"].append(did)
        _re_gid(groups)
        return {"doc": did, "dst_gid": dst_gid}

    # 兼容旧单件调用（映射到对应组或剔除池）
    if op == "evidence_meta":
        did = str(body.get("doc") or "").strip()
        if body.get("excluded") is True:
            return apply_deliverable_op(case, dict(op="doc_move", doc=did, dst_gid="__exclude__", reason=body.get("note") or "律师移出对外目录"))
        if body.get("excluded") is False:
            return apply_deliverable_op(case, dict(op="doc_move", doc=did, dst_gid="__new__"))
        groups, _ = _materialize_groups(case)
        target = next((g for g in groups if did in g["docs"]), None)
        if not target:
            raise ValueError("未找到指定材料所属证据组")
        return apply_deliverable_op(case, {**body, "op": "group_edit", "gid": target["gid"]})

    if op == "gap_check":
        key = str(body.get("key") or "").strip()
        if not key:
            raise ValueError("缺少核实项编号")
        checks = case.setdefault("gap_checks", {})
        cur = dict(checks.get(key) or {})
        if "done" in body:
            cur["done"] = bool(body.get("done"))
        if "note" in body:
            cur["note"] = str(body.get("note") or "").strip()[:500]
        checks[key] = cur
        return cur

    if op == "add_gap":
        q = str(body.get("question") or "").strip()[:400]
        if not q:
            raise ValueError("请填写要向委托人核实的问题")
        gaps = case.setdefault("custom_gaps", [])
        key = f"Q-CUSTOM-{hashlib.sha1((q + str(len(gaps))).encode('utf-8')).hexdigest()[:8]}"
        item = dict(
            key=key,
            priority="high" if body.get("priority") == "high" else "normal",
            category=str(body.get("category") or "律师补问").strip()[:20],
            question=q,
            why=str(body.get("why") or "律师手动添加的补证核实问题").strip()[:160],
        )
        gaps.append(item)
        return item

    if op == "remove_gap":
        key = str(body.get("key") or "").strip()
        gaps = case.get("custom_gaps") or []
        case["custom_gaps"] = [g for g in gaps if g.get("key") != key]
        if isinstance(case.get("gap_checks"), dict):
            case["gap_checks"].pop(key, None)
        return {"removed": key}

    raise ValueError(f"不支持的交付操作: {op}")
