"""P1 交付底座：跨案由通用「证据目录（拟对外）」与「内部核验底稿与补证清单（仅内部）」。

核心边界（严格遵循 BOUNDARIES.md）：
1. 物理分离：对外《证据目录》绝不混入内部冲突分析、策略风险、未决分歧详情、批注或已剔除的重复副本；
   内部《核验底稿与补证清单》首页醒目标注「仅限内部使用 · 严禁直接对外提交」。
2. 双档兼容：无论案卷是否已完成模式 A 全案精读（case_facts），均可基于 docs[].items + evidence.audit
   在纯本地断网环境下完整生成证据目录、内部核验底稿与给委托人的补证问题清单。
3. 严守克制表述：自动生成的「拟证明事项」仅客观反映材料记载或已绑定事实，绝不升级定性或夹带法律评价词；
   律师手工编辑的证明目的、证据形态与剔除状态保存在 case["evidence_meta"] 中，重新整理后完整继承。
4. 确定性与过期联动：两份 .docx 均显式设置 A4 页面（210×297mm）并固定 ZIP 时间戳确保同输入字节级 SHA-256 一致；
   每次事实、OCR、裁决或目录编辑变动，内容指纹即刻变化，工作台标明旧稿已过期。
"""

import hashlib
import io
import json
import re
from datetime import datetime

from docx import Document
from docx.shared import Mm, Pt

import case_facts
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

_LOADED_GUARD = re.compile(
    r"违约|恶意|拒不|故意|非法|欺诈|虚假|抵赖|狡辩|无理|已证实|构成工伤|必然|确系|违法解除|合法解除"
)


def _default_form(doc):
    prof = doc.get("profile") or ""
    if prof in ("chat", "sms", "bank", "attendance"):
        return "电子数据（原始载体待核）"
    return "扫描件/照片（待核原件）"


def _source_summary(case, doc):
    src_by_id = {s["id"]: s for s in case.get("sources") or []}
    grouped = []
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
            parts.append(f"{fname}（第{','.join(str(x) for x in pgs)}页）")
    return parts or [doc.get("filename") or doc.get("id", "")]


def _neutral_text(s, limit=120):
    t = re.sub(r"\s+", " ", str(s or "")).strip()
    t = _LOADED_GUARD.sub("", t).strip("，。；： ")
    return t[:limit]


def _default_purpose(doc, linked_facts):
    """生成严格克制的拟证明事项初稿（绝不升级定性、不编造法律结论）。"""
    title = doc.get("title") or doc.get("id") or "该材料"
    if linked_facts:
        titles = []
        all_stmt = True
        all_agr = True
        for lf in linked_facts:
            ft = _neutral_text(lf.get("title"), 32)
            if ft and ft not in titles:
                titles.append(ft)
            if not lf.get("stmt_only"):
                all_stmt = False
            if lf.get("state") != "agr":
                all_agr = False
        body = "；".join(titles[:4])
        if all_agr:
            return f"反映《{title}》中关于“{body}”的约定内容（合同/文件约定，实际履行另核）。"
        if all_stmt:
            return f"反映《{title}》中关于“{body}”的沟通/陈述记载（系单方或对话陈述，待结合其他证据核实）。"
        return f"反映《{title}》记载的{body}等相关事实。"

    # 纯本地离线兜底（尚无 case_facts）：从本件 key/非噪声 items 中提炼克制表述
    items = [
        it
        for it in (doc.get("items") or [])
        if not (it.get("values") or {}).get("meta_noise")
    ]
    chosen = [it for it in items if it.get("key")][:3] or items[:2]
    if not chosen:
        return f"反映《{title}》原件记载内容（待律师核定具体证明目的）。"
    snippets = []
    for it in chosen:
        lbl = _neutral_text(it.get("title"), 18)
        txt = _neutral_text(it.get("text"), 36)
        if lbl and txt and lbl not in txt:
            snippets.append(f"{lbl}（{txt}）")
        elif txt:
            snippets.append(txt)
        elif lbl:
            snippets.append(lbl)
    joined = "；".join(snippets[:3])
    if (doc.get("profile") or "") in ("chat", "sms"):
        return f"反映《{title}》中的相关对话记载：{joined}（发言人身份与事实真实性待核）。"
    return f"反映《{title}》记载的{joined}。"


def build_evidence_list(case):
    """构造新版跨案由通用「证据目录」视图模型（纯确定性，兼容有/无 case_facts）。"""
    meta_map = case.get("evidence_meta") if isinstance(case.get("evidence_meta"), dict) else {}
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
                        page=r.get("page", 0),
                        item=r.get("item", ""),
                        sids=r.get("sids") or [],
                        regions=r.get("regions") or [],
                    )
                )

    # 冲突提示按 doc 索引（仅用于内部提醒「本件含待核项」，绝不把冲突分析写入对外证明目的）
    dv = decisions.reconcile(case)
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

    rows = []
    seq = 0
    excluded_count = 0
    pending_docs = 0
    unverified_items = 0

    for d in case.get("docs") or []:
        did = d["id"]
        ov = meta_map.get(did) if isinstance(meta_map.get(did), dict) else {}
        excluded = bool(ov.get("excluded"))
        linked = facts_by_doc.get(did, [])
        items = d.get("items") or []
        verify_cnt = sum(1 for it in items if it.get("verify"))
        doubtful_cnt = sum(1 for it in items if it.get("status") == "doubtful")
        recheck_cnt = sum(1 for it in items if it.get("recheck"))
        checked = bool(d.get("checked")) and all(it.get("status") == "confirmed" for it in items)

        review_reasons = []
        if verify_cnt:
            review_reasons.append(f"{verify_cnt} 项原件待辨")
        if doubtful_cnt:
            review_reasons.append(f"{doubtful_cnt} 项标记待核实")
        if recheck_cnt:
            review_reasons.append(f"{recheck_cnt} 项 OCR 修订待复核")
        if did in unresolved_docs:
            review_reasons.append("关联跨材料分歧待裁决")
        if not checked and not review_reasons:
            review_reasons.append("尚未完成整件核对")

        form = str(ov.get("form") or "").strip() or _default_form(d)
        custom_purpose = str(ov.get("purpose") or "").strip()
        purpose = custom_purpose if custom_purpose else _default_purpose(d, linked)
        note = str(ov.get("note") or "").strip()

        if excluded:
            excluded_count += 1
            code = "未入"
            row_seq = 0
        else:
            seq += 1
            row_seq = seq
            code = f"证{seq}"
            if review_reasons:
                pending_docs += 1
            unverified_items += verify_cnt + doubtful_cnt + recheck_cnt

        rows.append(
            dict(
                seq=row_seq,
                code=code,
                doc_id=did,
                title=d.get("title") or did,
                category=d.get("category") or "其他材料",
                pages=int(d.get("pages") or len(d.get("refs") or []) or 1),
                source_files=_source_summary(case, d),
                form=form,
                purpose=purpose,
                purpose_edited=bool(custom_purpose),
                note=note,
                excluded=excluded,
                checked=checked,
                needs_review=bool(review_reasons),
                review_reasons=review_reasons,
                linked_facts=linked,
                key_items_count=sum(1 for it in items if it.get("key")),
                verify_count=verify_cnt,
                doubtful_count=doubtful_cnt,
            )
        )

    return dict(
        case_id=case["id"],
        case_name=reading.name(case),
        case_version=int(case.get("version") or 1),
        has_case_facts=bool(cf.get("facts")),
        included_count=seq,
        excluded_count=excluded_count,
        pending_docs=pending_docs,
        unverified_items=unverified_items,
        forms=list(EVIDENCE_FORMS),
        rows=rows,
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


def build_internal_brief(case):
    """构造「内部核验底稿与补证清单」（仅内部使用，绝不混入对外证据目录）。"""
    ev = build_evidence_list(case)
    dv = decisions.reconcile(case)
    audits = evidence.audit(case)
    cf = case.get("case_facts") if isinstance(case.get("case_facts"), dict) else {}
    gap_checks = case.get("gap_checks") if isinstance(case.get("gap_checks"), dict) else {}
    custom_gaps = case.get("custom_gaps") if isinstance(case.get("custom_gaps"), list) else []

    # 1) 冲突与裁决（模式 A 优先，补充规则核查中的非重复条目）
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

    # 2) 仅有单方陈述的事实（无法单独作为已证实事实）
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

    # 3) 逐件原件待辨 / 待核实 / OCR 修订冲突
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

    # 4) 自动生成「发给委托人的补证核实清单」（可勾选、可加备注、可追加自定义问题）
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

    excluded_docs = [r for r in ev["rows"] if r["excluded"]]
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


def deliverable_fingerprint(case, kind):
    """计算新版《证据目录》或《内部核验底稿》的确定性 16 位内容指纹。"""
    if kind == "evidence":
        m = build_evidence_list(case)
        canonical = dict(
            case_name=m["case_name"],
            rows=[
                dict(
                    code=r["code"],
                    doc_id=r["doc_id"],
                    title=r["title"],
                    category=r["category"],
                    pages=r["pages"],
                    source_files=r["source_files"],
                    form=r["form"],
                    purpose=r["purpose"],
                    note=r["note"],
                    excluded=r["excluded"],
                    needs_review=r["needs_review"],
                )
                for r in m["rows"]
            ],
        )
    elif kind == "internal":
        m = build_internal_brief(case)
        canonical = dict(
            case_name=m["case_name"],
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


def export_evidence_docx(case):
    """导出拟对外《证据目录》A4 Word 文档（字节级可复现；严格隔离内部策略、冲突详情与已剔除材料）。"""
    m = build_evidence_list(case)
    fp = deliverable_fingerprint(case, "evidence")
    included = [r for r in m["rows"] if not r["excluded"]]
    if not included:
        raise ValueError("证据目录中暂无纳入材料，请先保留至少一份证据")

    doc = _new_a4_doc(f"{m['case_name']} · 证据目录")
    doc.add_heading("证 据 目 录", level=1)
    doc.add_paragraph(
        f"案卷名称：{m['case_name']} ｜ 版本：v{m['case_version']} ｜ 内容指纹：{fp[:8]} ｜ 共 {len(included)} 份证据"
    )
    if m["pending_docs"] > 0:
        doc.add_paragraph(
            f"【签核前提示】当前仍有 {m['pending_docs']} 份证据存在未完成核对或待辨项，请在正式提交前由承办律师对照原件最终确认并删除本提示行。"
        )

    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    headers = ["编号", "证据名称", "来源及页数", "证据形态", "证明目的", "备注"]
    for idx, h in enumerate(headers):
        tbl.rows[0].cells[idx].text = h

    for r in included:
        row = tbl.add_row().cells
        row[0].text = r["code"]
        row[1].text = r["title"]
        row[2].text = f"共 {r['pages']} 页\n" + "；".join(r["source_files"][:3])
        row[3].text = r["form"]
        row[4].text = r["purpose"]
        # 对外备注严格只放律师手填备注或简洁“待核原件”提示，绝不泄漏内部冲突与策略
        remark_bits = []
        if r["note"]:
            remark_bits.append(r["note"])
        if r["needs_review"] and not r["note"]:
            remark_bits.append("待律师核对原件")
        row[5].text = "；".join(remark_bits)

    doc.add_paragraph("")
    doc.add_paragraph("提交人：________________        日期：______年____月____日")
    doc.add_paragraph(
        "（本目录由「理卷 · Folio」辅助整理，仅作律师起草与核对初稿；脱离工作台后不自动同步更新，请以承办律师最终签核版本为准。）"
    )

    buf = io.BytesIO()
    doc.save(buf)
    return facts_export._normalize_docx_zip(buf.getvalue())


def export_internal_docx(case):
    """导出《内部核验底稿与补证清单》A4 Word 文档（与对外稿物理分离，字节级可复现）。"""
    m = build_internal_brief(case)
    fp = deliverable_fingerprint(case, "internal")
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
        doc.add_heading("五、未纳入对外证据目录的材料记录", level=2)
        for ex in m["excluded_docs"]:
            doc.add_paragraph(
                f"• {ex['doc_id']} · {ex['title']}（{ex['pages']} 页）" + (f" — 备注：{ex['note']}" if ex.get("note") else "")
            )

    buf = io.BytesIO()
    doc.save(buf)
    return facts_export._normalize_docx_zip(buf.getvalue())


def apply_deliverable_op(case, body):
    """处理律师对证据目录元数据与补证核实清单的编辑操作。"""
    op = str((body or {}).get("op") or "").strip()
    if op == "evidence_meta":
        did = str(body.get("doc") or "").strip()
        if not any(d["id"] == did for d in case.get("docs") or []):
            raise ValueError("未找到指定材料")
        meta = case.setdefault("evidence_meta", {})
        cur = dict(meta.get(did) or {})
        if "form" in body:
            form = str(body.get("form") or "").strip()[:40]
            cur["form"] = form if form in EVIDENCE_FORMS else (form or "待核")
        if "purpose" in body:
            cur["purpose"] = str(body.get("purpose") or "").strip()[:1000]
        if "note" in body:
            cur["note"] = str(body.get("note") or "").strip()[:300]
        if "excluded" in body:
            cur["excluded"] = bool(body.get("excluded"))
        meta[did] = cur
        return cur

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
