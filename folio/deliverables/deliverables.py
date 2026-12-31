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
import json
import re
from datetime import datetime

from folio.reading import chat_summary
from folio.core import config as core
from folio.core import doc_refs
from folio.reading import cross_audit
from folio.facts import decisions
from folio.reading import evidence
from folio.reading import reading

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


def _is_duplicate_photo_audit(a):
    if not isinstance(a, dict):
        return False
    rid = str(a.get("rule_id") or "").strip()
    if rid:
        return rid == "duplicate_photo"
    topic = str(a.get("topic") or "").strip()
    return topic.startswith("疑似重复")


def _detect_duplicate_exclusions(case, *, _audits=None):
    """基于 evidence.audit 中的“疑似重复”线索，自动挑出更完整件，返回 {dup_doc_id: reason}。"""
    ref_idx = doc_refs.build_index(case)
    docs_by_id = ref_idx.docs_by_id
    dup_map = {}
    audits = _audits if _audits is not None else evidence.audit(case)
    for a in audits:
        if not _is_duplicate_photo_audit(a):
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
        keeper_book = ref_idx.doc_label(docs_by_id[keeper], book=True)
        for dup_id in ranked[1:]:
            if dup_id not in dup_map:
                dup_map[dup_id] = f"疑似与{keeper_book}重复拍摄，默认移出对外目录（可一键恢复）"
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
    """按中国诉讼庭审惯例自动将原始散件聚合成「证据组」，并把已忽略/疑似重复照片放入待确认剔除池。"""
    docs = list(case.get("docs") or [])
    docs_by_id = {d["id"]: d for d in docs}
    ignored_exclusions = {
        d["id"]: f"目录已忽略：{d.get('ignored_reason') or '无实质价值'}"
        for d in docs
        if d.get("ignored")
    }
    dup_exclusions = _detect_duplicate_exclusions(case, _audits=_audits)
    all_exclusions = {**dup_exclusions, **ignored_exclusions}
    assigned = set(all_exclusions.keys())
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
        att_pages = sum(int(docs_by_id[x].get("pages") or 1) for x in att_docs)
        _add_group(
            f"考勤记录（共 {att_pages} 页）" if att_pages > 1 else docs_by_id[att_docs[0]].get("title", "考勤记录"),
            "考勤记录",
            att_docs,
            35,
        )

    # 5) 银行交易/收付款记录合并
    bank_docs = [d["id"] for d in docs if d.get("profile") == "bank" and d["id"] not in assigned]
    if bank_docs:
        bank_pages = sum(int(docs_by_id[x].get("pages") or 1) for x in bank_docs)
        _add_group(
            f"银行交易记录（共 {bank_pages} 页）" if bank_pages > 1 else docs_by_id[bank_docs[0]].get("title", "银行交易记录"),
            "收付款记录",
            bank_docs,
            40,
        )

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
            c_pages = sum(int(docs_by_id[x].get("pages") or 1) for x in c_dids)
            if len(c_dids) >= 2 or c_pages >= 2 or (ctype == "group" and clean_name):
                prefix = "短信记录" if ctype == "sms" else ("微信群聊记录" if ctype == "group" else "微信聊天记录")
                label = f"{prefix}（{clean_name}，共 {c_pages} 页）" if clean_name else f"{prefix}（共 {c_pages} 页）"
                _add_group(label, "沟通记录", c_dids, 50)
            else:
                loose_chat_ids.extend(c_dids)
        # 其余零散单张聊天截图（未归入多人会话或乱码网名）合并为一组，避免每张截图占一条证据
        rem_chat = [d["id"] for d in docs if d["id"] in chat_docs_set and d["id"] not in assigned]
        all_loose = list(dict.fromkeys([x for x in loose_chat_ids if x not in assigned] + rem_chat))
        if all_loose:
            l_pages = sum(int(docs_by_id[x].get("pages") or 1) for x in all_loose)
            title = f"微信沟通记录截图（共 {l_pages} 页）" if l_pages > 1 else (docs_by_id[all_loose[0]].get("title") or "微信沟通记录截图")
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
        for did, reason in sorted(all_exclusions.items(), key=lambda kv: kv[0])
    ]
    return groups, excluded


def _next_gid(groups):
    max_n = 0
    for g in groups:
        m = re.fullmatch(r"G(\d+)", str(g.get("gid") or ""))
        if m:
            max_n = max(max_n, int(m.group(1)))
    return f"G{max_n + 1:02d}"


def _resolve_groups_state(case, *, _audits=None, preserve_ignored_groups=False):
    """返回当前生效的 (groups_spec, excluded_spec, is_custom)。

    关键不变量：
    1) 先在完整底层组集合上分配单调唯一 gid，再做展示层 ignored 过滤，确保展示与编辑始终使用同一 gid；
    2) 目录临时忽略（d["ignored"]）绝不自动污染持久化 evidence_excluded，也不抹除律师既有人工证据组。
    """
    docs_by_id = {d["id"]: d for d in case.get("docs") or []}
    ignored_ids = {d["id"] for d in (case.get("docs") or []) if d.get("ignored")}
    custom_groups = case.get("evidence_groups")
    custom_excluded = case.get("evidence_excluded")
    if isinstance(custom_groups, list):
        full_groups = []
        seen = set()
        used_gids = set()
        for g in custom_groups:
            if not isinstance(g, dict):
                continue
            dids = [did for did in (g.get("docs") or []) if did in docs_by_id and did not in seen]
            if not dids:
                continue
            seen.update(dids)
            raw_gid = str(g.get("gid") or "").strip()
            if not raw_gid or raw_gid in used_gids:
                raw_gid = _next_gid(full_groups)
            used_gids.add(raw_gid)
            full_groups.append(
                dict(
                    gid=raw_gid,
                    title=str(g.get("title") or docs_by_id[dids[0]].get("title") or dids[0]).strip(),
                    category=str(g.get("category") or docs_by_id[dids[0]].get("category") or "其他材料").strip(),
                    docs=dids,
                    form=str(g.get("form") or "").strip(),
                    purpose=str(g.get("purpose") or "").strip(),
                    note=str(g.get("note") or "").strip(),
                    excluded=bool(g.get("excluded")),
                )
            )
        persisted_excluded = []
        for ex in (custom_excluded or []):
            if isinstance(ex, dict) and ex.get("doc_id") in docs_by_id and ex["doc_id"] not in seen:
                seen.add(ex["doc_id"])
                persisted_excluded.append(
                    dict(doc_id=ex["doc_id"], reason=str(ex.get("reason") or "律师移出对外目录"))
                )
        # 补入所有新导入但尚未归组的材料（在完整集合上统一分配唯一 gid）
        for d in case.get("docs") or []:
            if d["id"] not in seen:
                seen.add(d["id"])
                ngid = _next_gid(full_groups)
                used_gids.add(ngid)
                full_groups.append(
                    dict(
                        gid=ngid,
                        title=d.get("title") or d["id"],
                        category=d.get("category") or "其他材料",
                        docs=[d["id"]],
                        form="",
                        purpose="",
                        note="",
                        excluded=False,
                    )
                )
        if preserve_ignored_groups:
            return full_groups, persisted_excluded, True

        # 展示/导出视角：只读投影，过滤掉目录已忽略成员并汇入展示排除池，保留原始稳定 gid
        vis_groups = []
        vis_excluded = []
        vis_excluded_ids = set()
        for g in full_groups:
            kept = [did for did in g["docs"] if did not in ignored_ids]
            if kept:
                vis_groups.append(dict(g, docs=kept))
        for ex in persisted_excluded:
            did = ex["doc_id"]
            vis_excluded_ids.add(did)
            reason = ex["reason"]
            if did in ignored_ids:
                d_ig = docs_by_id[did]
                reason = f"目录已忽略：{d_ig.get('ignored_reason') or '无实质价值'}"
            vis_excluded.append(dict(doc_id=did, reason=reason))
        for d in case.get("docs") or []:
            if d["id"] in ignored_ids and d["id"] not in vis_excluded_ids:
                vis_excluded_ids.add(d["id"])
                vis_excluded.append(
                    dict(doc_id=d["id"], reason=f"目录已忽略：{d.get('ignored_reason') or '无实质价值'}")
                )
        return vis_groups, vis_excluded, True

    # 尚未自定义编组时：统一在完整有效视图上先生成稳定 gid，展示视角再做只读 ignored 过滤，彻底消除首次编辑 gid 错位！
    unignored_case = dict(
        case,
        docs=[dict(d, ignored=False) for d in (case.get("docs") or [])],
    )
    base_groups, base_excluded = suggest_evidence_groups(unignored_case, _audits=_audits)
    if preserve_ignored_groups:
        groups, excluded = base_groups, base_excluded
    else:
        groups = []
        excluded = []
        excl_ids = set()
        for g in base_groups:
            kept = [did for did in g["docs"] if did not in ignored_ids]
            if kept:
                groups.append(dict(g, docs=kept))
        for ex in base_excluded:
            did = ex["doc_id"]
            excl_ids.add(did)
            reason = ex["reason"]
            if did in ignored_ids:
                d_ig = docs_by_id[did]
                reason = f"目录已忽略：{d_ig.get('ignored_reason') or '无实质价值'}"
            excluded.append(dict(doc_id=did, reason=reason))
        for d in case.get("docs") or []:
            if d["id"] in ignored_ids and d["id"] not in excl_ids:
                excl_ids.add(d["id"])
                excluded.append(
                    dict(doc_id=d["id"], reason=f"目录已忽略：{d.get('ignored_reason') or '无实质价值'}")
                )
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


def _strip_end_punct(s):
    return re.sub(r"[。；;，,\s]+$", "", str(s or "").strip())


def _default_group_purpose(title, docs, linked_facts):
    """为整个证据组生成严格克制的拟证明事项初稿（绝不升级定性、不机械拼凑、不产生重复句号）。"""
    if linked_facts:
        titles = []
        all_stmt = True
        all_agr = True
        for lf in linked_facts:
            ft = _strip_end_punct(_neutral_text(lf.get("title"), 30))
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
            return f"反映本组《{title}》中关于“{body}”的沟通往来记载（待律师按举证方向核定）。"
        return f"反映本组《{title}》记载的{body}等相关事实。"

    # 无 case_facts 时的纯本地兜底（统一按实际页数而非份数表述；无法可靠提炼时留待填写，避免机械拼凑）
    profs = {d.get("profile") or "" for d in docs}
    total_pages = sum(int(d.get("pages") or 1) for d in docs)
    if profs <= {"idfront", "idback"}:
        return "反映当事人的自然人身份信息（姓名、证件号码、住址等）。"
    if profs == {"business"}:
        return "反映相关企业的工商登记主体信息（名称、统一社会信用代码、法定代表人、住所等）。"
    if profs == {"attendance"}:
        return f"反映本组考勤页面（共 {total_pages} 页）记载的进出场打卡及统计信息。"
    if profs == {"bank"}:
        return f"反映本组银行交易材料（共 {total_pages} 页）记载的交易时间、户名及入账/转账金额。"
    if profs <= {"certificate", "report"}:
        return f"反映本组医疗文书（共 {total_pages} 页）记载的就诊日期、检查情况、临床印象及处理建议。"
    if profs <= {"chat", "sms"}:
        return f"待律师核填《{title}》的证明目的（本组沟通记录共 {total_pages} 页，拟反映相关工作及沟通往来情况）"

    return f"待律师核填《{title}》的证明目的"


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


def _doc_title_book(docs_by_id, doc_id):
    d = (docs_by_id or {}).get(doc_id)
    title = str((d or {}).get("title") or "").strip()
    if not title:
        return "相关材料"
    return title if title.startswith("《") else f"《{title}》"


def _replace_doc_codes(text, docs_by_id):
    """将内部材料编号（如 E01、E72）翻译为委托人可读的材料名称《…》。"""
    if not text or not docs_by_id:
        return str(text or "")

    def _sub(m):
        did = m.group(0)
        if did in docs_by_id:
            return _doc_title_book(docs_by_id, did)
        return did

    return re.sub(r"\bE\d+\b", _sub, str(text))


def _clip_at_sentence(text, limit=180):
    """按句/分句边界收敛长文本，避免在半句话或半个词处生硬截断。"""
    s = re.sub(r"\s+", " ", str(text or "").strip())
    if len(s) <= limit:
        return s
    head = s[:limit]
    for sep in ("。", "；", ";", "，", ","):
        pos = head.rfind(sep)
        if pos >= int(limit * 0.45):
            return head[:pos].rstrip("，,；; ") + "。"
    return head.rstrip("，,；; ") + "…"


def _client_question_for_conflict(t, docs_by_id=None, ref_idx=None):
    """将内部核查冲突翻译为委托人可读、完整自然的补证/核实问句（零系统编号、零内部诊断黑话、不断句）。"""
    kind = t.get("kind") or ""
    rule_id = str(t.get("rule_id") or "").strip()
    topic = str(t.get("topic") or "分歧事项").strip()
    raw_text = str(t.get("text") or "").strip()
    targets = t.get("targets") or []
    primary_doc = targets[0].get("doc") if targets and isinstance(targets[0], dict) else ""

    def _book(did):
        if ref_idx is not None:
            return ref_idx.doc_label(did, client_safe=True, book=True)
        return _doc_title_book(docs_by_id, did)

    doc_book = _book(primary_doc) if primary_doc else "相关材料"

    if rule_id == "salary_standard_delta" or topic.startswith("薪资标准差异"):
        clean_desc = _replace_doc_codes(raw_text, docs_by_id)
        first_sent = clean_desc.split("。")[0].strip()
        if first_sent:
            return f"卷内不同材料记载的薪资标准不一致（{first_sent}），请确认实际约定的薪酬标准与发放情况，并尽量提供近 12 个月银行工资流水、个税或社保明细及相关签收凭证。"
        return "卷内不同材料记载的薪资标准存在差异，请确认实际约定的薪酬标准与发放情况，并尽量提供近 12 个月银行工资流水及相关签收凭证。"

    if rule_id == "id_ocr_anomaly" or topic.startswith("证件号"):
        m_id = re.search(r"\b(E\d+)\b", topic)
        book = _book(primary_doc) if primary_doc else (_book(m_id.group(1)) if m_id else doc_book)
        return f"{book}中记载的身份证号码字迹较模糊、未能清晰辨认，请核对原件上的证件号码是否准确；如方便，请补拍该页清晰整页照片。"

    if rule_id == "period_chat_overlap" or topic.startswith("同期沟通记录线索"):
        m_doc = re.search(r"\b(E\d+)\b", topic)
        book = _book(primary_doc) if primary_doc else (_book(m_doc.group(1)) if m_doc else doc_book)
        m_per = re.search(r"涉及期间\s*([0-9\-年月日至\s]+?)(?:，|,)", raw_text)
        m_cnt = re.search(r"共有\s*(\d+)\s*份", raw_text)
        per_str = m_per.group(1).strip() if m_per else "争议"
        cnt_str = f"共有 {m_cnt.group(1)} 份" if m_cnt else "有多份"
        return f"{book}涉及 {per_str} 期间的履职或考勤情况，您提供的微信或短信截图中{cnt_str}落在该时间段内。请逐一确认这些沟通记录对应的工作事项及请假报备情况，并妥善保留手机原始载体。"

    if rule_id == "multipage_heterogeneous" or topic.startswith("多页异构材料"):
        m_doc = re.search(r"\b(E\d+)\b", topic)
        book = _book(primary_doc) if primary_doc else (_book(m_doc.group(1)) if m_doc else doc_book)
        has_courier = "快递底单" in raw_text
        has_table = "明细统计表" in raw_text
        if has_courier and has_table:
            return f"{book}同时包含了通知正文、快递底单与统计附表，请分别核实实际签收送达时间，以及附表各栏内容和备注是否属实。"
        if has_courier:
            return f"{book}同时包含了正文与快递底单，请协助核实实际送达与签收时间，并尽量提供清晰原件。"
        if has_table:
            return f"{book}同时包含了正文与明细附表，请逐项核实附表中的数据及备注内容是否属实。"
        return f"{book}包含多种不同性质的页面，请协助逐页核实原件内容是否完整准确。"

    clean_topic = re.sub(r"\s*·\s*E\d+\b", "", topic).strip()
    clean_text = _clip_at_sentence(_replace_doc_codes(raw_text, docs_by_id), 150)
    if kind == "date_conflict":
        return f"关于「{clean_topic}」，不同材料记载的日期不一致（{clean_text}），请核实以哪份材料或哪个日期为准，并补充相关凭证。"
    if kind == "amount_conflict":
        return f"关于「{clean_topic}」，不同材料记载的金额或计算口径存在差异（{clean_text}），请说明具体构成并提供银行流水、对账单或收据佐证。"
    if kind == "arith_mismatch":
        return f"关于「{clean_topic}」，材料载明金额与按算式试算存在差额（{clean_text}），请核实是否存在扣减项、分段计算标准或笔误。"
    if clean_text:
        return f"关于「{clean_topic}」，请协助核实：{clean_text}"
    return f"请协助核实「{clean_topic}」相关情况，并尽量补充清晰原件或书面说明。"


AUDIT_DISPOSITION_ACTIONS = ("verified", "to_gap", "keep_divergence", "defer", "revert")
_AUDIT_NOTICE_RULE_IDS = {"company_name_match", "bank_inflow_summary", "photo_contract_group"}
_AUDIT_IDENTITY_RULE_IDS = {"patient_name_check", "id_ocr_anomaly"}
_AUDIT_NOTICE_PREFIXES = ("企业名称相符", "入账核对", "多页拍照合同归组建议")
_AUDIT_STRIP_SUFFIX_PREFIXES = ("多页异构材料", "证件号 OCR 异常待核", "同期沟通记录线索", "多页拍照合同归组建议")
_IDENTITY_ANOMALY_RE = re.compile(r"姓名待核|姓名.{0,6}(差异|不一致)|证件号|身份证|身份差异|户名.{0,6}(差异|不一致)")


def _classify_audit_kind(topic, rule_id=""):
    rid = str(rule_id or "").strip()
    if rid in _AUDIT_NOTICE_RULE_IDS:
        return "notice"
    t = str(topic or "").strip()
    if any(t == p or t.startswith(p) for p in _AUDIT_NOTICE_PREFIXES):
        return "notice"
    return "reminder"


def _canonical_topic_base(a):
    tb = str(a.get("topic_base") or "").strip()
    if tb:
        return tb
    topic = str(a.get("topic") or "").strip()
    for pref in _AUDIT_STRIP_SUFFIX_PREFIXES:
        if topic == pref or topic.startswith(pref + " ·") or topic.startswith(pref + "·"):
            return pref
    return re.sub(r"\s*·\s*E\d+(?:[–\-]E\d+)?\b", "", topic).strip() or topic


def _audit_target_loc_and_live(case, tg, docs_by_id, src_by_id):
    did = str(tg.get("doc") or "").strip()
    pg_i = int(tg.get("page") or 0)
    d_obj = docs_by_id.get(did) or {}
    refs = d_obj.get("refs") or []
    src_sha = ""
    if 0 <= pg_i < len(refs) and isinstance(refs[pg_i], (list, tuple)) and len(refs[pg_i]) >= 2:
        src_id, src_pg = str(refs[pg_i][0]), int(refs[pg_i][1])
        loc_sig = f"{src_id}p{src_pg}"
        src_sha = str((src_by_id.get(src_id) or {}).get("sha") or "")[:16]
    else:
        loc_sig = f"{did}:{pg_i}"

    item_id = str(tg.get("item") or "").strip()
    it_obj = next((x for x in (d_obj.get("items") or []) if x.get("id") == item_id), None) if item_id else None
    sids = sorted(
        set(
            str(s)
            for s in (
                tg.get("sids")
                or ((it_obj.get("sids") or ([it_obj["sid"]] if it_obj.get("sid") else [])) if it_obj else [])
            )
            if s
        )
    )
    by_sid = {
        s.get("id"): re.sub(r"\s+", "", str(s.get("text") or ""))
        for s in (d_obj.get("spans") or [])
        if int(s.get("page") or 0) == pg_i
    }
    if sids:
        live_texts = [by_sid.get(sid, "") for sid in sids]
    else:
        pg_txt = (d_obj.get("text") or [])[pg_i] if pg_i < len(d_obj.get("text") or []) else ""
        live_texts = [re.sub(r"\s+", "", str(pg_txt))]

    item_code = str((it_obj or {}).get("code") or "")
    item_live = ""
    if it_obj:
        item_live = json.dumps(
            dict(
                text=re.sub(r"\s+", "", str(it_obj.get("text") or "")),
                status=it_obj.get("status") or "",
                values=it_obj.get("values") or {},
            ),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    # 同页可有多笔同类字段，优先使用原文位置区分，另保留旧版逐条 item 键。
    anchor_token = f"{loc_sig}:{item_code}:{','.join(sids) or item_id}"
    legacy_token = f"{loc_sig}:{item_id or (tg.get('sids') or [''])[0]}"
    live_entry = dict(
        loc=loc_sig,
        sha=src_sha,
        sids=sids,
        texts=live_texts,
        item_live=item_live,
        rot=int(d_obj.get("rotation") or 0),
    )
    return anchor_token, legacy_token, live_entry


def _audit_id_and_fingerprint(case, a, docs_by_id, src_by_id):
    """基于来源页映射、规则身份与底层原文依据生成稳定 audit_id、v2 解耦指纹与 v1 兼容指纹。"""
    topic = str(a.get("topic") or "").strip()
    text = str(a.get("text") or "").strip()
    rule_id = str(a.get("rule_id") or "").strip()
    topic_base = _canonical_topic_base(a)
    anchors = []
    legacy_anchors = []
    live_entries = []
    for tg in a.get("targets") or []:
        if not isinstance(tg, dict) or not tg.get("doc"):
            continue
        anc, legacy, live = _audit_target_loc_and_live(case, tg, docs_by_id, src_by_id)
        legacy_anchors.append(legacy)
        anchors.append(anc)
        live_entries.append(live)
    anchors_sorted = sorted(set(anchors))
    live_entries.sort(key=lambda x: (x["loc"], tuple(x["sids"])))
    id_seed = f"{topic_base}|{','.join(anchors_sorted)}"
    audit_id = "AUD-" + hashlib.sha256(id_seed.encode("utf-8")).hexdigest()[:12]

    leg = a.get("legacy_v1") if isinstance(a.get("legacy_v1"), dict) else {}
    leg_topic = str(leg.get("topic") or topic).strip()
    leg_text = str(leg.get("text") or text).strip()
    old_sha1 = hashlib.sha1(f"{leg_topic}|{','.join(sorted(set(legacy_anchors)))}".encode("utf-8")).hexdigest()[:10]

    # v2 指纹：彻底与易变材料标题/编号脱耦，只绑规则身份 + 语义依据 + 不可变物理源页实时原文
    fp_v2_payload = dict(
        v=2,
        rule_id=rule_id or topic_base,
        topic_base=re.sub(r"\s+", "", topic_base),
        semantic_basis=a.get("semantic_basis") if isinstance(a.get("semantic_basis"), dict) else None,
        targets=live_entries,
    )
    if fp_v2_payload["semantic_basis"] is None:
        fp_v2_payload["text_fallback"] = re.sub(r"\s+", "", text)
    fp_v2 = hashlib.sha256(
        json.dumps(fp_v2_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]

    # v1 兼容指纹：严格复现旧算法，仅用于校验存量未升级记录，绝不宽松放过原文修改
    fp_v1_payload = dict(
        topic=re.sub(r"\s+", "", leg_topic),
        text=re.sub(r"\s+", "", leg_text),
        targets=live_entries,
    )
    fp_v1 = hashlib.sha256(
        json.dumps(fp_v1_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]
    return audit_id, f"AUD-{old_sha1}", fp_v2, fp_v1


def _audit_gap_key(audit_id):
    return f"Q-CF-{hashlib.sha1(str(audit_id).encode('utf-8')).hexdigest()[:10]}"


def _find_existing_gap_for_audit(case, audit_id, legacy_ids=()):
    """查找该规则提醒是否已有对应补证问题（绝不重复造题，绝不覆写手编问题或历史）。"""
    gap_checks = case.get("gap_checks") if isinstance(case.get("gap_checks"), dict) else {}
    custom_gaps = case.get("custom_gaps") if isinstance(case.get("custom_gaps"), list) else []
    candidate_keys = [_audit_gap_key(audit_id)]
    for lid in legacy_ids:
        if lid:
            k = lid if lid.startswith("Q-") else _audit_gap_key(lid)
            if k not in candidate_keys:
                candidate_keys.append(k)
    for k in candidate_keys:
        if isinstance(gap_checks.get(k), dict):
            return k, gap_checks[k], False
    for cg in custom_gaps:
        if isinstance(cg, dict) and (cg.get("matter_key") == audit_id or cg.get("key") in candidate_keys):
            ck = str(cg.get("key") or "")
            return ck, gap_checks.get(ck) if isinstance(gap_checks.get(ck), dict) else {}, True
    return candidate_keys[0], None, False


def _gap_status_from_check(st):
    if not isinstance(st, dict):
        return "pending"
    raw = str(st.get("status") or "").strip()
    if raw in ("pending", "received", "verified"):
        return raw
    return "verified" if st.get("done") else "pending"


def reconcile_audit_checks(case, *, audits=None, seen_topics=None):
    """将规则型跨材料提醒与持久化 audit_dispositions 对齐，计算稳定指纹与原文变更重开状态。"""
    raw_audits = audits if audits is not None else evidence.audit(case)
    ref_idx = doc_refs.build_index(case)
    docs_by_id = ref_idx.docs_by_id
    src_by_id = {s["id"]: s for s in (case.get("sources") or []) if isinstance(s, dict) and s.get("id")}
    stored = case.get("audit_dispositions") if isinstance(case.get("audit_dispositions"), dict) else {}
    skip_topics = set(seen_topics or ())
    out = []
    seen_ids = set()

    for idx, a in enumerate(raw_audits, 1):
        topic = str(a.get("topic") or "").strip()
        rule_id = str(a.get("rule_id") or "").strip()
        if a.get("source") == "case_facts" or topic in skip_topics:
            continue
        if rule_id == "chat_claim" or topic.startswith("聊天陈述 ·"):
            continue
        audit_id, old_sha1_id, fp_v2, fp_v1 = _audit_id_and_fingerprint(case, a, docs_by_id, src_by_id)
        if audit_id in seen_ids:
            continue
        seen_ids.add(audit_id)
        legacy_idx_id = f"AUD-{idx:02d}"
        audit_kind = _classify_audit_kind(topic, rule_id=rule_id)
        is_conflict = audit_kind != "notice"

        # 严格优先检查新键（含 reverted 状态，绝不因回退旧键复活已撤销处置）
        saved = stored.get(audit_id) if isinstance(stored.get(audit_id), dict) else None
        if saved is None and isinstance(stored.get(old_sha1_id), dict):
            saved = stored.get(old_sha1_id)

        state = "pending"
        stale = False
        stale_reason = ""
        reason = ""
        actor = ""
        disposed_at = ""
        linked_gap_key = ""
        linked_gap_status = ""
        prior_disposition = None
        disposition = None

        if isinstance(saved, dict) and saved.get("status") not in (None, "", "reverted"):
            saved_status = str(saved.get("status") or "")
            saved_fp = str(saved.get("fingerprint") or "")
            fp_ver = int(saved.get("fp_version") or 1)
            fp_matched = (saved_fp == fp_v2) if fp_ver >= 2 else (saved_fp == fp_v1 or saved_fp == fp_v2)
            if fp_matched:
                state = saved_status
                reason = str(saved.get("reason") or "")
                actor = str(saved.get("actor") or "律师")
                disposed_at = str(saved.get("at") or "")
                linked_gap_key = str(saved.get("linked_gap_key") or "")
                disposition = dict(saved)
            else:
                state = "stale"
                stale = True
                stale_reason = "关联材料原文、页码或核查依据已变动，原处理已重开，请复核"
                prior_disposition = dict(saved)

        if state == "to_gap":
            gkey, gst, _ = _find_existing_gap_for_audit(
                case,
                audit_id,
                legacy_ids=[old_sha1_id, legacy_idx_id] + ([linked_gap_key] if linked_gap_key else []),
            )
            linked_gap_key = linked_gap_key or gkey
            linked_gap_status = _gap_status_from_check(gst)

        is_unhandled = bool(
            stale
            or (is_conflict and state in ("pending", "deferred"))
        )

        projected_targets = doc_refs.project_targets(ref_idx, a.get("targets") or [])
        is_id_anom = (rule_id in _AUDIT_IDENTITY_RULE_IDS) or bool(_IDENTITY_ANOMALY_RE.search(topic))

        out.append(
            dict(
                id=audit_id,
                rule_id=rule_id,
                legacy_id=legacy_idx_id,
                legacy_sha1_id=old_sha1_id,
                source="audit",
                kind=a.get("kind") or "audit",
                audit_kind=audit_kind,
                is_conflict=is_conflict or stale,
                is_identity_anomaly=is_id_anom,
                topic=topic or f"核查线索 {idx}",
                text=a.get("text") or "",
                fingerprint=fp_v2,
                fp_version=2,
                state=state,
                stale=stale,
                stale_reason=stale_reason,
                reason=reason,
                actor=actor,
                disposed_at=disposed_at,
                linked_gap_key=linked_gap_key,
                linked_gap_status=linked_gap_status,
                disposition=disposition,
                prior_disposition=prior_disposition,
                is_unhandled=is_unhandled,
                chosen_label="",
                targets=projected_targets,
            )
        )
    return out


def apply_audit_disposition(case, body):
    """持久化处置规则型跨材料提醒（严格独立于 case.decisions，绝不升级事实采信，不覆写手编补证问题）。"""
    if not isinstance(body, dict):
        raise ValueError("提醒处置请求格式无效")
    audit_id = str(body.get("audit_id") or "").strip()
    action = str(body.get("action") or "").strip()
    reason = str(body.get("reason") or "").strip()[:300]
    question = str(body.get("question") or "").strip()[:400]
    actor = str(body.get("actor") or "律师").strip()[:40] or "律师"
    req_fp = str(body.get("fingerprint") or "").strip()

    if not audit_id:
        raise ValueError("缺少规则提醒编号")
    if action not in AUDIT_DISPOSITION_ACTIONS:
        raise ValueError(f"不支持的规则提醒处置动作: {action}")

    items = reconcile_audit_checks(case)
    target = next(
        (x for x in items if x["id"] == audit_id or x.get("legacy_sha1_id") == audit_id ),
        None,
    )
    disp_map = case.setdefault("audit_dispositions", {})
    changes_log = case.setdefault("audit_changes", [])
    now = datetime.now().isoformat(timespec="seconds")

    canon_id = target["id"] if target else audit_id
    existing = disp_map.get(canon_id) if isinstance(disp_map.get(canon_id), dict) else None
    if existing is None and target and target.get("legacy_sha1_id"):
        existing = disp_map.get(target["legacy_sha1_id"])

    if target and req_fp and req_fp != target["fingerprint"]:
        raise ValueError("提醒原文已变动，请刷新后重试")
    if action == "revert":
        if not existing or existing.get("status") == "reverted":
            raise ValueError("未找到可撤销的规则提醒处理记录")
        before_status = str(existing.get("status") or "")
        existing["status"] = "reverted"
        existing["reverted_at"] = now
        existing["reverted_by"] = actor
        disp_map[canon_id] = existing
        changes_log.append(
            dict(
                at=now,
                case_version=int(case.get("version") or 1),
                actor=actor,
                audit_id=canon_id,
                topic=(target or existing).get("topic", ""),
                action="revert",
                before_status=before_status,
                after_status="reverted",
                fingerprint=existing.get("fingerprint", ""),
                reason=reason,
                linked_gap_key=existing.get("linked_gap_key", ""),
            )
        )
        return existing

    if not target:
        raise ValueError("目标核查提醒已变化或不存在，请刷新后重试")

    if action in ("verified", "keep_divergence") and not reason:
        raise ValueError("请填写简要内部说明理由后再保存")
    if action == "to_gap" and not reason and not question:
        raise ValueError("转补证须填写内部说明或给委托人的补证问题")

    status_map = {
        "verified": "verified",
        "to_gap": "to_gap",
        "keep_divergence": "keep_divergence",
        "defer": "deferred",
    }
    new_status = status_map[action]
    before_status = str((existing or {}).get("status") or "pending")
    linked_gap_key = str((existing or {}).get("linked_gap_key") or "")

    if action == "to_gap":
        gkey, existing_st, is_custom = _find_existing_gap_for_audit(
            case,
            canon_id,
            legacy_ids=[target.get("legacy_sha1_id"), target.get("legacy_id"), linked_gap_key],
        )
        linked_gap_key = gkey
        gap_checks = case.setdefault("gap_checks", {})
        cur_gap = dict(existing_st or gap_checks.get(gkey) or {})
        # 绝不覆盖律师已经手编过的问题文本，也绝不覆写既有 received/verified 状态与关联材料历史
        if question and not str(cur_gap.get("question") or "").strip() and not is_custom:
            cur_gap["question"] = question
        if "status" not in cur_gap:
            cur_gap["status"] = "verified" if cur_gap.get("done") else "pending"
            cur_gap["done"] = cur_gap["status"] == "verified"
        gap_checks[gkey] = cur_gap
        if not reason:
            reason = "已转入委托人补证清单待核实"

    record = dict(
        audit_id=canon_id,
        rule_id=target.get("rule_id") or "",
        topic=target["topic"],
        audit_kind=target["audit_kind"],
        status=new_status,
        reason=reason,
        actor=actor,
        at=now,
        fingerprint=target["fingerprint"],
        fp_version=2,
        linked_gap_key=linked_gap_key,
        case_version=int(case.get("version") or 1),
    )
    disp_map[canon_id] = record
    changes_log.append(
        dict(
            at=now,
            case_version=int(case.get("version") or 1),
            actor=actor,
            audit_id=canon_id,
            topic=target["topic"],
            action=action,
            before_status=before_status,
            after_status=new_status,
            fingerprint=target["fingerprint"],
            reason=reason,
            linked_gap_key=linked_gap_key,
        )
    )
    return record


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
                audit_kind="case_facts",
                is_conflict=True,
                is_unhandled=state != "active",
                fact_id=t.get("fact_id", ""),
                topic=t["topic"],
                text=t["text"],
                fingerprint=t.get("fingerprint", ""),
                state=state,
                decision_status=(dec or {}).get("status") or "",
                stale=bool(dec and dec.get("stale")),
                stale_reason=(dec or {}).get("stale_reason", ""),
                reason=(dec or {}).get("note", ""),
                chosen_label=(dec or {}).get("chosen_label", ""),
                targets=t.get("targets") or [
                    dict(doc=o["doc"], item=o.get("item", ""), title=o.get("doc", ""), page=o.get("page", 0), sids=o.get("sids") or [], regions=o.get("regions") or [])
                    for o in (t.get("options") or [])
                ],
            )
        )
        seen_topics.add(t["topic"])

    docs_by_id = {d["id"]: d for d in (case.get("docs") or [])}
    ignored_ids = {d["id"] for d in (case.get("docs") or []) if d.get("ignored")}
    reconciled_audits = reconcile_audit_checks(case, audits=audits, seen_topics=seen_topics)
    conflicts.extend(reconciled_audits)

    stmt_only_facts = []
    for f in cf.get("facts") or []:
        if f.get("stmt_only"):
            recs = [r for r in (f.get("recs") or []) if r.get("d") not in ignored_ids]
            if not recs:
                continue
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
        if d.get("ignored"):
            continue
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

    def _add_q(qkey, priority, category, question, why, targets, custom=False, legacy_key=None):
        if qkey in seen_q_keys:
            return
        seen_q_keys.add(qkey)
        st = gap_checks.get(qkey) if isinstance(gap_checks.get(qkey), dict) else None
        if st is None and legacy_key and isinstance(gap_checks.get(legacy_key), dict):
            st = gap_checks.get(legacy_key)
        st = st or {}
        raw_status = str(st.get("status") or "").strip()
        if raw_status not in ("pending", "received", "verified"):
            raw_status = "verified" if st.get("done") else "pending"
        eff_done = raw_status == "verified"
        eff_question = str(st.get("question") or question).strip()
        linked_docs = [did for did in (st.get("linked_docs") or []) if did in docs_by_id]
        client_questions.append(
            dict(
                key=qkey,
                priority=priority,
                category=category,
                question=eff_question,
                why=why,
                targets=targets or [],
                status=raw_status,
                done=eff_done,
                linked_docs=linked_docs,
                note=str(st.get("note") or ""),
                custom=custom,
            )
        )

    for cf_item in conflicts:
        if cf_item["source"] == "case_facts":
            if cf_item["state"] != "active":
                prio = "high"
                _add_q(
                    _audit_gap_key(cf_item["id"]),
                    prio,
                    "冲突核实",
                    _client_question_for_conflict(cf_item, docs_by_id=docs_by_id),
                    cf_item["stale_reason"] or _clip_at_sentence(cf_item["text"], 140),
                    cf_item["targets"],
                )
        else:
            qkey, existing_st, is_custom_linked = _find_existing_gap_for_audit(
                case,
                cf_item["id"],
                legacy_ids=[cf_item.get("legacy_sha1_id"), cf_item.get("legacy_id"), cf_item.get("linked_gap_key")],
            )
            cf_item["gap_key"] = qkey
            cf_item["saved_question"] = str((existing_st or {}).get("question") or "")
            has_hand_history = bool(
                isinstance(existing_st, dict)
                and (
                    str(existing_st.get("question") or "").strip()
                    or existing_st.get("status") in ("received", "verified")
                    or existing_st.get("done")
                    or existing_st.get("linked_docs")
                    or str(existing_st.get("note") or "").strip()
                )
            )
            # 若已挂载到 custom_gaps，则由后续 custom_gaps 循环统一加入，避免重复造题
            if is_custom_linked:
                continue
            should_include = False
            if cf_item["state"] == "to_gap" or has_hand_history:
                should_include = True
            elif cf_item.get("audit_kind") == "notice":
                should_include = False
            elif cf_item["state"] == "verified":
                should_include = False
            else:
                should_include = True
            if should_include:
                prio = "high" if cf_item["stale"] or cf_item["state"] == "to_gap" else "normal"
                leg_k = _audit_gap_key(cf_item["legacy_id"]) if cf_item.get("legacy_id") else None
                why_txt = cf_item["stale_reason"] or cf_item.get("reason") or _clip_at_sentence(cf_item["text"], 140)
                _add_q(
                    qkey,
                    prio,
                    "冲突核实",
                    _client_question_for_conflict(cf_item, docs_by_id=docs_by_id),
                    why_txt,
                    cf_item["targets"],
                    legacy_key=leg_k,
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
            proj_tgs = doc_refs.project_targets(case, list(cg.get("targets") or []))
            _add_q(
                str(cg.get("key") or f"Q-CUSTOM-{len(client_questions) + 1}"),
                str(cg.get("priority") or "normal"),
                str(cg.get("category") or "律师补问"),
                str(cg["question"]).strip(),
                str(cg.get("why") or "律师手动添加的核实事项"),
                proj_tgs,
                custom=True,
            )

    excluded_docs = list(ev["excluded_pool"]) + [
        dict(doc_id=r["gid"], title=r["title"], pages=r["pages"], reason=r["note"] or "整组移出对外目录")
        for r in ev["rows"]
        if r["excluded"]
    ]
    real_conflicts = [x for x in conflicts if x.get("is_conflict", True)]
    conflicts_pending = sum(1 for x in real_conflicts if x.get("is_unhandled", x["state"] != "active"))
    audit_verified = sum(1 for x in reconciled_audits if x["state"] == "verified")
    audit_to_gap = sum(1 for x in reconciled_audits if x["state"] == "to_gap")
    audit_kept_divergence = sum(1 for x in reconciled_audits if x["state"] == "keep_divergence")
    open_gap_keys = {q["key"] for q in client_questions if not q["done"]}
    audit_gap_pending = sum(
        1 for x in reconciled_audits if x["state"] == "to_gap" and x.get("gap_key") in open_gap_keys
    )
    audit_deferred = sum(1 for x in reconciled_audits if x["state"] == "deferred")
    audit_stale = sum(1 for x in reconciled_audits if x["stale"])
    audit_notices = sum(1 for x in reconciled_audits if x["audit_kind"] == "notice")
    identity_anomaly_count = sum(
        1 for x in reconciled_audits if x.get("is_identity_anomaly") and x["state"] != "verified"
    )
    # 在规则提醒以外，尚未核实的实名登记补证也需要在导出前提示。
    identity_anomaly_count += sum(
        1 for q in client_questions
        if q.get("custom") and not q.get("done")
        and re.search(r"核[实对查].{0,12}(?:登记姓名|姓名差异|姓名不一致|证件信息|证件号)|核名", q["category"] + q["question"])
    )
    q_pending = sum(1 for q in client_questions if q["status"] == "pending")
    q_received = sum(1 for q in client_questions if q["status"] == "received")
    q_verified = sum(1 for q in client_questions if q["status"] == "verified")

    return dict(
        case_id=case["id"],
        case_name=reading.name(case),
        case_version=int(case.get("version") or 1),
        summary=dict(
            conflicts_total=len(real_conflicts),
            conflicts_pending=conflicts_pending,
            audit_verified=audit_verified,
            audit_to_gap=audit_to_gap,
            audit_gap_pending=audit_gap_pending,
            audit_kept_divergence=audit_kept_divergence,
            audit_deferred=audit_deferred,
            audit_stale=audit_stale,
            audit_notices=audit_notices,
            identity_anomaly_count=identity_anomaly_count,
            decisions_stale=dv["progress"]["stale"],
            unmatched_decisions=dv["progress"]["unmatched"],
            verify_items=sum(1 for x in doc_issues if x["kind"] == "verify"),
            doubtful_items=sum(1 for x in doc_issues if x["kind"] == "doubtful"),
            stmt_only_facts=len(stmt_only_facts),
            questions_total=len(client_questions),
            questions_pending=q_pending,
            questions_received=q_received,
            questions_done=q_verified,
            excluded_docs=len(excluded_docs),
        ),
        conflicts=conflicts,
        audit_items=reconciled_audits,
        unmatched_decisions=dv.get("unmatched") or [],
        resolved_decisions=dv.get("resolved") or [],
        stmt_only_facts=stmt_only_facts,
        doc_issues=doc_issues,
        client_questions=client_questions,
        excluded_docs=excluded_docs,
    )


def deliverable_fingerprint(case, kind, *, _base=None, case_dir=None):
    """计算新版《证据目录》《内部核验底稿》或《委托人补证清单》的确定性 16 位内容指纹（经由统一快照层）。"""
    from folio.trust import snapshot

    base = _base if _base is not None else snapshot.build_shared_base(case, case_dir=case_dir)
    if kind == "evidence":
        snap = snapshot.resolve_case_snapshot(case, audience="external", _base=base)
        ev_full = base["ev"]
        m = snap["evidence"]
        canonical = dict(
            case_name=m["case_name"],
            draft_pending=snap["pending_gate"]["has_pending_blockers"],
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
                dict(
                    id=x["id"],
                    topic=x["topic"],
                    text=x["text"],
                    state=x["state"],
                    stale=x["stale"],
                    chosen=x["chosen_label"],
                    reason=x.get("reason", ""),
                    fp=x.get("fingerprint", ""),
                )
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


_new_a4_doc = core.new_a4_doc
_style_docx_table = core.style_docx_table


def export_evidence_docx(case, *, _base=None):
    """导出拟对外《证据目录》A4 Word 文档（经由 external 白名单快照，分组庭审格式，字节级可复现）。"""
    from folio.trust import snapshot

    base = _base if _base is not None else snapshot.build_shared_base(case)
    snap = snapshot.resolve_case_snapshot(case, audience="external", _base=base)
    m = snap["evidence"]
    fp = deliverable_fingerprint(case, "evidence", _base=base)
    included = m["rows"]
    if not included:
        raise ValueError("证据目录中暂无纳入证据组，请先保留至少一组证据")

    gate = snap["pending_gate"]
    is_draft_pending = bool(gate["has_pending_blockers"])
    heading_text = "证 据 目 录（待核草稿）" if is_draft_pending else "证 据 目 录"
    doc = _new_a4_doc(f"{m['case_name']} · {heading_text.replace(' ', '')}")
    doc.add_heading(heading_text, level=1)
    doc.add_paragraph(
        f"案卷名称：{m['case_name']} ｜ 版本：v{m['case_version']} ｜ 共 {len(included)} 组证据（合计 {m['included_pages']} 页）"
    )
    if is_draft_pending:
        doc.add_paragraph(
            "【待核草稿】本目录包含尚未核完的材料，请在工作台完成核对后重新生成正式稿，正式提交前请删除本提示行。"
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

    return core.save_docx_bytes(doc)


def export_internal_docx(case, *, _base=None):
    """导出《内部核验底稿与补证清单》A4 Word 文档（经由 internal 快照，与对外稿物理分离，字节级可复现）。"""
    from folio.trust import snapshot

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
        f"已核提醒 {s.get('audit_verified', 0)} ｜ 转补证 {s.get('audit_to_gap', 0)} ｜ 保留分歧 {s.get('audit_kept_divergence', 0)} ｜ "
        f"原件待辨/存疑 {s['verify_items'] + s['doubtful_items']} ｜ 单方陈述 {s['stmt_only_facts']} ｜ 补证问题 {s['questions_total']}"
    )
    if s.get("identity_anomaly_count", 0) > 0:
        doc.add_paragraph(
            f"【身份与主体差异提醒】卷内尚有 {s['identity_anomaly_count']} 项姓名/证件号/主体身份待核差异未办结，请在对外提交前逐一核对原件。"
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

    doc.add_heading("二、跨材料冲突、规则提醒与律师裁决状态", level=2)
    if not m["conflicts"] and not m["unmatched_decisions"]:
        doc.add_paragraph("当前无跨材料日期、金额、算式冲突或核查异常。")
    else:
        gap_st_lbl = {"pending": "待补", "received": "已收到待核", "verified": "补证已核实"}
        for c_item in m["conflicts"]:
            if c_item["source"] == "case_facts":
                if c_item["state"] == "active":
                    st = f"已裁决（{c_item['chosen_label'] or '已确认'}）"
                elif c_item["stale"]:
                    st = f"【原裁决过期需复核】{c_item['stale_reason']}"
                else:
                    st = "【待律师裁决】"
            else:
                reason_tail = f"：{c_item['reason']}" if c_item.get("reason") else ""
                actor_tail = f"（操作人：{c_item['actor']}）" if c_item.get("actor") else ""
                if c_item["state"] == "verified":
                    st = f"已核相符/说明{reason_tail}{actor_tail}"
                elif c_item["state"] == "to_gap":
                    gst = gap_st_lbl.get(c_item.get("linked_gap_status") or "pending", "待补")
                    st = f"已转补证（{gst}，未升级事实采信）{reason_tail}{actor_tail}"
                elif c_item["state"] == "keep_divergence":
                    st = f"【保留分歧】{c_item.get('reason') or '已登记留待进一步核证'}{actor_tail}"
                elif c_item["state"] == "deferred":
                    st = f"【暂不处理】{c_item.get('reason') or '暂留待核'}{actor_tail}"
                elif c_item["stale"]:
                    st = f"【原处理因原文变动已重开】{c_item['stale_reason']}"
                elif c_item.get("audit_kind") == "notice":
                    st = "【核对提示（非冲突）】"
                else:
                    st = "【待处理】"
            doc.add_paragraph(f"• {c_item['topic']}：{c_item['text']} —— {st}")
        for u in m["unmatched_decisions"]:
            doc.add_paragraph(f"• 【未匹配历史裁决】{u.get('topic', '')}：{u.get('stale_reason', '')}")
        for res in m.get("resolved_decisions") or []:
            doc.add_paragraph(f"• 【已留存历史裁决轨迹】{res.get('topic', '')}（原裁决：{res.get('chosen_label') or res.get('status') or ''}）")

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
                f"• [《{di['doc_title']}》第{di['page'] + 1}页] {di['title']}：{di['text'][:80]}（{di['reason']}）"
            )

    if m["excluded_docs"]:
        doc.add_heading("五、未纳入对外证据目录的材料记录（含疑似重复照片）", level=2)
        for ex in m["excluded_docs"]:
            doc.add_paragraph(
                f"• {ex['title']}（{ex['pages']} 页）" + (f" — {ex['reason']}" if ex.get("reason") else "")
            )

    return core.save_docx_bytes(doc)


def export_client_checklist_docx(case, *, _base=None):
    """导出拟发委托人的《补证核实清单》A4 Word 文档（经由 client_checklist 白名单快照，严禁夹带律师内部备注与冲突策略）。"""
    from folio.trust import snapshot

    base = _base if _base is not None else snapshot.build_shared_base(case)
    snap = snapshot.resolve_case_snapshot(case, audience="client_checklist", _base=base)
    fp = deliverable_fingerprint(case, "client_checklist", _base=base)
    s = snap["summary"]

    doc = _new_a4_doc(f"{snap['case_name']} · 委托人补证核实清单")
    doc.add_heading("补证核实清单", level=1)
    doc.add_paragraph(
        f"案卷名称：{snap['case_name']} ｜ 待核实 {s['pending']} 项"
    )
    doc.add_paragraph("以下事项烦请协助核对，并尽量提供清晰原件照片、完整原始载体或补充说明：")

    pending_qs = [q for q in snap["questions"] if not q["done"]]
    if not pending_qs:
        doc.add_paragraph("当前暂无需补充核实的事项。")
    else:
        for idx, q in enumerate(pending_qs, 1):
            mark = "【优先】" if q["priority"] == "high" else ""
            doc.add_paragraph(f"{idx}. {mark}{q['question']}")

    doc.add_paragraph("")
    doc.add_paragraph("（本清单由承办律师根据现有材料整理，请按序回复或补充相应材料原件/清晰扫描件。）")

    return core.save_docx_bytes(doc)


def _materialize_groups(case):
    groups, excluded, _ = _resolve_groups_state(case, preserve_ignored_groups=True)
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
        """将单份材料移入指定组、拆出独立成组(dst_gid='__new__')、移出对外目录(dst_gid='__exclude__')，
        或对目录忽略件仅恢复其原有自定义证据组归属(dst_gid='__restore__')。"""
        groups, excluded = _materialize_groups(case)
        did = str(body.get("doc") or "").strip()
        dst_gid = str(body.get("dst_gid") or "").strip()
        docs_by_id = {d["id"]: d for d in case.get("docs") or []}
        if did not in docs_by_id:
            raise ValueError("未找到指定材料")
        d_obj = docs_by_id[did]
        if dst_gid == "__restore__":
            if d_obj.get("ignored"):
                d_obj["ignored"] = False
                d_obj.pop("ignored_reason", None)
                d_obj.pop("ignored_at", None)
            excluded[:] = [e for e in excluded if e["doc_id"] != did]
            if not any(did in g["docs"] for g in groups):
                groups.append(
                    dict(
                        gid=_next_gid(groups),
                        title=d_obj.get("title") or did,
                        category=d_obj.get("category") or "其他材料",
                        docs=[did],
                        form="",
                        purpose="",
                        note="",
                        excluded=False,
                    )
                )
            return {"doc": did, "dst_gid": "__restore__"}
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
            was_ignored = bool(d.get("ignored"))
            if was_ignored:
                d["ignored"] = False
                d.pop("ignored_reason", None)
                d.pop("ignored_at", None)
            groups.append(
                dict(
                    gid=_next_gid(groups),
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
            d = docs_by_id[did]
            if d.get("ignored"):
                d["ignored"] = False
                d.pop("ignored_reason", None)
                d.pop("ignored_at", None)
            dst["docs"].append(did)
        _re_gid(groups)
        return {"doc": did, "dst_gid": dst_gid}

    # 兼容旧单件调用（映射到对应组或剔除池）
    if op == "evidence_meta":
        did = str(body.get("doc") or "").strip()
        if body.get("excluded") is True:
            return apply_deliverable_op(case, dict(op="doc_move", doc=did, dst_gid="__exclude__", reason=body.get("note") or "律师移出对外目录"))
        if body.get("excluded") is False:
            return apply_deliverable_op(case, dict(op="doc_move", doc=did, dst_gid="__restore__"))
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
        if "status" in body:
            st = str(body.get("status") or "").strip()
            if st not in ("pending", "received", "verified"):
                raise ValueError("不支持的补证状态")
            cur["status"] = st
            cur["done"] = st == "verified"
        elif "done" in body:
            is_done = bool(body.get("done"))
            cur["done"] = is_done
            cur["status"] = "verified" if is_done else "pending"
        if "question" in body:
            qtxt = str(body.get("question") or "").strip()[:400]
            if qtxt:
                cur["question"] = qtxt
                for g in case.get("custom_gaps") or []:
                    if isinstance(g, dict) and g.get("key") == key:
                        g["question"] = qtxt
        if "note" in body:
            cur["note"] = str(body.get("note") or "").strip()[:500]
        if "linked_doc" in body:
            did = str(body.get("linked_doc") or "").strip()
            if did and any(d.get("id") == did for d in (case.get("docs") or [])):
                linked = list(cur.get("linked_docs") or [])
                if did not in linked:
                    linked.append(did)
                cur["linked_docs"] = linked
                # 收到补证材料仅转为「已收到」，绝不自动标为「已核实」
                if cur.get("status", "pending") == "pending" and not cur.get("done"):
                    cur["status"] = "received"
                    cur["done"] = False
        if "unlink_doc" in body:
            did = str(body.get("unlink_doc") or "").strip()
            cur["linked_docs"] = [x for x in (cur.get("linked_docs") or []) if x != did]
        checks[key] = cur
        return cur

    if op == "add_gap":
        q = str(body.get("question") or "").strip()[:400]
        if not q:
            raise ValueError("请填写要向委托人核实的问题")
        gaps = case.setdefault("custom_gaps", [])
        matter_key = str(body.get("matter_key") or "").strip()[:48]
        raw_targets = body.get("targets") if isinstance(body.get("targets"), list) else []
        ref_idx = doc_refs.build_index(case)
        clean_targets = []
        for tg in raw_targets[:32]:
            if isinstance(tg, dict) and tg.get("doc"):
                d_obj = ref_idx.docs_by_id.get(str(tg.get("doc")))
                pg_i = int(tg.get("page") or 0)
                src = tg.get("src") or (doc_refs.page_src_ref(d_obj, pg_i) if d_obj else None)
                entry = dict(
                    doc=str(tg.get("doc")),
                    title=(ref_idx.doc_label(d_obj) if d_obj else str(tg.get("title") or "相关材料"))[:80],
                    page=pg_i,
                    item=str(tg.get("item") or ""),
                    sids=list(tg.get("sids") or []),
                    regions=list(tg.get("regions") or []),
                )
                if src:
                    entry["src"] = src
                if tg.get("role"):
                    entry["role"] = str(tg.get("role"))[:40]
                clean_targets.append(entry)
        why_txt = str(body.get("why") or "律师手动添加的补证核实问题").strip()[:240]
        # 仅当同一 matter_key 下已有「待补且问句实质相同」的条目时才合并来源，绝不静默吞掉第二条不同问句
        if matter_key:
            norm_new_q = re.sub(r"[\s，。；、？！?!,.]+", "", q).lower()
            existing = next(
                (
                    g
                    for g in gaps
                    if isinstance(g, dict)
                    and g.get("matter_key") == matter_key
                    and (case.get("gap_checks") or {}).get(g.get("key"), {}).get("status", "pending") == "pending"
                    and re.sub(r"[\s，。；、？！?!,.]+", "", str(g.get("question") or "")).lower() == norm_new_q
                ),
                None,
            )
            if existing:
                if body.get("priority") == "high":
                    existing["priority"] = "high"
                existing_why_list = list(existing.get("why_sources") or ([existing["why"]] if existing.get("why") else []))
                if why_txt and why_txt not in existing_why_list:
                    existing_why_list.append(why_txt)
                existing["why_sources"] = existing_why_list
                existing["why"] = "；".join(existing_why_list)[:480]
                cur_tgs = list(existing.get("targets") or [])
                seen_tg = {
                    (t.get("doc"), int(t.get("page") or 0), t.get("item") or "", tuple(t.get("sids") or ()))
                    for t in cur_tgs
                }
                for nt in clean_targets:
                    sig = (nt["doc"], nt["page"], nt["item"], tuple(nt.get("sids") or ()))
                    if sig not in seen_tg:
                        cur_tgs.append(nt)
                        seen_tg.add(sig)
                existing["targets"] = cur_tgs
                return existing
        key = f"Q-CUSTOM-{hashlib.sha1((matter_key + '|' + q + str(len(gaps))).encode('utf-8')).hexdigest()[:8]}"
        item = dict(
            key=key,
            matter_key=matter_key,
            priority="high" if body.get("priority") == "high" else "normal",
            category=str(body.get("category") or "补证事项").strip()[:20],
            question=q,
            why=why_txt,
            why_sources=[why_txt] if why_txt else [],
            targets=clean_targets,
        )
        gaps.append(item)
        return item

    if op == "audit_dispose":
        return apply_audit_disposition(case, body)

    if op == "remove_gap":
        key = str(body.get("key") or "").strip()
        gaps = case.get("custom_gaps") or []
        case["custom_gaps"] = [g for g in gaps if g.get("key") != key]
        if isinstance(case.get("gap_checks"), dict):
            case["gap_checks"].pop(key, None)
        return {"removed": key}

    raise ValueError(f"不支持的交付操作: {op}")
