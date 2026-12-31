"""C 步：同一数据源的确定性多视图交付模型与一键导出（Word .docx / 单文件离线 .html / Markdown .md）。

设计原则（采纳 NLV V8 + GPT 架构评审）：
1. 单一权威来源：`build_delivery_model(case)` 消费 `case_facts` 与 `decisions.reconcile(case)`，
   网页 4 页签与 3 种导出文件共用完全相同的日期、金额、引注与裁决披露口径；
2. 严守法律边界：明确区分已发生(occ) / 约定(agr) / 推定(est) 与仅有单方陈述(stmt_only)；
   同一事实的日期裁决与金额裁决分别处理；任何未决、过期(stale)或未匹配(unmatched)分歧必完整披露，绝不静默择一；
3. 安全与可复现：离线 HTML 零外链、严格 `html.escape` 且无内联数据脚本注入面、A4 打印展开全部区块；
   Word `.docx` 固定核心属性与 ZIP 成员时间戳，确保同输入跨时间导出字节级 SHA-256 一致；
   导出全程只读，零模型调用、零 OCR 调用。
"""

import hashlib
import html
import json
import re
from datetime import datetime
from pathlib import Path

from folio.core import config as core
from folio.facts import decisions


def _sort_key_for_rec(r):
    p = r.get("p") or "none"
    s = r.get("s") or ""
    if not s or p == "none":
        return (1, "9999-99-99", 9)
    # exact day 排前于同月无日，range/approx 保持自然顺序
    norm_s = s if len(s) >= 10 else (s + "-00")
    prec_rank = {"day": 0, "range": 1, "month": 2, "approx": 3, "arange": 4}.get(p, 5)
    return (0, norm_s, prec_rank)


def _format_rec_date(r):
    p = r.get("p") or "none"
    s = r.get("s") or ""
    e = r.get("e") or ""
    raw = r.get("raw") or ""
    if not s or p == "none":
        return raw or "未载明日期"
    if p == "month":
        m = re.match(r"^(\d{4})-(\d{2})", s)
        return f"{m.group(1)}年{int(m.group(2))}月" if m else s
    if p == "range" and e:
        return f"{s} 至 {e}"
    if p in ("approx", "arange"):
        return f"约 {s}" + (f" 至 {e}" if e else "")
    return s


def _cite_tag(r):
    return f"[{r['d']} 第{(r.get('page') or 0) + 1}页]"


def _md_prose(s):
    """转义 Markdown 正文中的原始 HTML 标签（防 OCR 文本中的 <script>/<img> 在 Markdown 预览器中执行）。"""
    return re.sub(r"<(?=[A-Za-z/!?])", "&lt;", str(s or "")).replace("</", "&lt;/")


def _md_cell(s):
    return _md_prose(s).replace("|", "\\|").replace("\n", " ").strip()


def facts_fingerprint(case, *, _model=None, _doc_revs=None, _ledger_fp=None):
    """计算全案交付内容的确定性指纹（16位 hex）；任何事实、OCR/旋转/原件引用、交易对账或裁决变化都会触发指纹变化。"""
    m = _model if _model is not None else build_delivery_model(case)
    if not m:
        return ""
    if _doc_revs is None:
        from folio.trust import snapshot

        _, _doc_revs = snapshot.compute_material_revisions(case)
    dv = m["decision_view"]
    referenced_docs = sorted({r["d"] for fr in m["chronicle"] for r in fr["recs"] if r.get("d")})
    canonical = dict(
        case_name=m["case_name"],
        cause=m["cause"],
        summary=m["summary"],
        scope_notes=m["scope_notes"],
        doc_revs={did: _doc_revs.get(did, "") for did in referenced_docs},
        ledger_fp=_ledger_fp or "",
        chronicle=[
            dict(
                id=fr["id"],
                title=fr["title"],
                state=fr["state"],
                stmt_only=fr["stmt_only"],
                date_display=fr["date_display"],
                narrative_line=fr["narrative_line"],
                status_summary=fr["status_summary"],
                recs=[
                    dict(d=r["d"], page=r.get("page", 0), sids=r.get("sids") or [], q=r.get("q", ""), s=r.get("s", ""), amt=r.get("amt"))
                    for r in fr["recs"]
                ],
            )
            for fr in m["chronicle"]
        ],
        decisions=[
            dict(
                target_key=t["target_key"],
                fingerprint=t["fingerprint"],
                decision=(
                    dict(
                        state=(t.get("decision") or {}).get("state"),
                        status=(t.get("decision") or {}).get("status"),
                        chosen_option_sig=(t.get("decision") or {}).get("chosen_option_sig"),
                        stale=(t.get("decision") or {}).get("stale"),
                        note=(t.get("decision") or {}).get("note"),
                    )
                    if t.get("decision")
                    else None
                ),
            )
            for t in dv["targets"]
        ],
        unmatched=[u.get("decision_id") for u in dv["unmatched"]],
    )
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _pending_summary(dv):
    prog = (dv or {}).get("progress") or {}
    pending = max(0, int(prog.get("total", 0)) - int(prog.get("decided", 0)))
    stale = int(prog.get("stale", 0))
    unmatched = int(prog.get("unmatched", 0))
    bits = []
    if pending:
        bits.append(f"待裁决 {pending} 项")
    if stale:
        bits.append(f"原裁决过期需复核 {stale} 项")
    if unmatched:
        bits.append(f"未匹配历史裁决 {unmatched} 项")
    return " · ".join(bits) if bits else "当前无未决分歧"


def record_export(case_dir, case, fmt, filename, *, kind="facts", fp=None):
    """在独立侧车文件 exports.json 记录导出版本与指纹（绝不修改 case.json 字节）。"""
    eff_fp = fp if fp is not None else facts_fingerprint(case)
    dv = decisions.reconcile(case)
    prog = dv["progress"]
    entry = dict(
        kind=kind,
        fmt=fmt,
        filename=filename,
        version=int(case.get("version") or 1),
        facts_fp=eff_fp,
        exported_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        pending=max(0, prog["total"] - prog["decided"]),
        stale_decisions=prog["stale"],
    )
    p = Path(case_dir) / "exports.json"
    rows = []
    if p.exists():
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(rows, list):
                rows = []
        except Exception:
            rows = []
    rows.insert(0, entry)
    rows = rows[:60]
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    return entry


def export_status(case_dir, case, *, kind="facts", cur_fp=None):
    """计算指定交付类型（facts / evidence / internal）的导出历史及是否过期。"""
    eff_fp = cur_fp if cur_fp is not None else facts_fingerprint(case)
    cur_ver = int(case.get("version") or 1)
    p = Path(case_dir) / "exports.json"
    rows = []
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                rows = [r for r in raw if (r.get("kind") or "facts") == kind]
        except Exception:
            rows = []
    history = []
    for r in rows[:10]:
        rfp = str(r.get("facts_fp") or "")
        rver = int(r.get("version") or 0)
        stale = bool(eff_fp and rfp and rfp != eff_fp)
        reason = ""
        if stale:
            reason = f"导出时版本 v{rver}（指纹 {rfp[:8]}）之后，内容、OCR 或裁决已发生变化"
        history.append({**r, "kind": r.get("kind") or "facts", "stale": stale, "stale_reason": reason})
    latest = history[0] if history else None
    return dict(
        kind=kind,
        current_version=cur_ver,
        current_fp=eff_fp,
        has_exports=bool(history),
        latest=latest,
        is_stale=bool(latest and latest["stale"]),
        history=history,
    )


def build_delivery_model(case, *, _dv=None, _doc_revs=None):
    """构建网页四页签与三格式导出的唯一权威交付模型（纯确定性、只读）。"""
    bundle = case.get("case_facts")
    if not isinstance(bundle, dict) or not bundle.get("facts"):
        return None

    dv = _dv if _dv is not None else decisions.reconcile(case)
    targets_by_fact = {}
    for t in dv["targets"]:
        if t.get("fact_id"):
            targets_by_fact.setdefault(t["fact_id"], []).append(t)

    facts = bundle.get("facts") or []
    docs_by_id = {d["id"]: d for d in case.get("docs", [])}

    # 覆盖范围与风险披露（防止把部分精读误当全卷核完）
    cov = bundle.get("covered_pages") or {}
    active_docs_list = [d for d in (case.get("docs") or []) if not d.get("ignored")]
    active_ids = {d["id"] for d in active_docs_list}
    total_docs = len(active_docs_list)
    covered_count = len([k for k in cov if k in active_ids]) if cov else total_docs
    truncated_docs = sorted(did for did, meta in cov.items() if isinstance(meta, dict) and meta.get("truncated"))
    redo_pending = (bundle.get("stats") or {}).get("redo_pending", 0)
    scope_notes = [f"覆盖材料 {covered_count}/{total_docs} 份"]
    if truncated_docs:
        scope_notes.append(f"含截断长材料 {len(truncated_docs)} 份（{'、'.join(truncated_docs[:4])}）")
    if redo_pending:
        scope_notes.append(f"尚有 {redo_pending} 条被拒记载待复核")
    prog = dv["progress"]
    if prog["stale"]:
        scope_notes.append(f"有 {prog['stale']} 项既有裁决因证据变动需复核")
    if prog["unmatched"]:
        scope_notes.append(f"有 {prog['unmatched']} 项历史裁决未在新精读中匹配（未自动归档）")

    # 1) 逐条事实构建规范化视图（分别处理该事实的日期裁决与金额裁决）
    fact_rows = []
    involved_doc_ids = []
    for f in facts:
        recs = f.get("recs") or []
        for r in recs:
            if r["d"] not in involved_doc_ids:
                involved_doc_ids.append(r["d"])

        f_targets = targets_by_fact.get(f["id"]) or []
        date_t = next((t for t in f_targets if t["kind"] == "date_conflict"), None)
        amt_t = next((t for t in f_targets if t["kind"] == "amount_conflict"), None)

        date_dec = date_t.get("decision") if date_t else None
        amt_dec = amt_t.get("decision") if amt_t else None

        # 计算展示用日期：若存在有效日期采信裁决则用采信项，否则取首个带日期记载（有未决分歧时显式并列）
        dated_recs = sorted([r for r in recs if r.get("s") and r.get("p") != "none"], key=_sort_key_for_rec)
        if date_t and date_dec and date_dec.get("state") == "active" and date_dec.get("status") == "adopted":
            chosen_opt = next((o for o in date_t["options"] if o["sig"] == date_dec["chosen_option_sig"]), None)
            date_display = chosen_opt["s"] if chosen_opt and chosen_opt.get("s") else (_format_rec_date(dated_recs[0]) if dated_recs else "未载明日期")
            sort_key = (0, date_display if len(date_display) >= 10 else date_display + "-00", 0)
            date_note = f"（已采信 {chosen_opt['doc']}；另见他份材料不同日期）" if chosen_opt else ""
        elif date_t:
            distinct_d = list(dict.fromkeys(_format_rec_date(r) for r in dated_recs))
            date_display = " / ".join(distinct_d[:3]) if distinct_d else "未载明日期"
            sort_key = _sort_key_for_rec(dated_recs[0]) if dated_recs else (1, "9999-99-99", 9)
            stale_tag = "原裁决已过期，需复核" if (date_dec and date_dec.get("stale")) else "待核"
            date_note = f"【日期分歧·{stale_tag}：{' / '.join(distinct_d)}】"
        elif dated_recs:
            date_display = _format_rec_date(dated_recs[0])
            sort_key = _sort_key_for_rec(dated_recs[0])
            date_note = ""
        else:
            date_display = "未载明日期"
            sort_key = (1, "9999-99-99", 9)
            date_note = ""

        # 计算金额披露：分别处理金额裁决（不与日期裁决混淆）
        amt_recs = [r for r in recs if r.get("amt") is not None]
        if amt_t and amt_dec and amt_dec.get("state") == "active" and amt_dec.get("status") == "adopted":
            chosen_opt = next((o for o in amt_t["options"] if o["sig"] == amt_dec["chosen_option_sig"]), None)
            amt_note = (
                f"金额按律师采信 {chosen_opt['label']} 记（另见他份材料不同记载）"
                if chosen_opt
                else ""
            )
        elif amt_t:
            parts = [f"{r['d']}记{r['amt']:,.2f}元" + (f"（{r['nature']}）" if r.get("nature") else "") for r in amt_recs]
            stale_tag = "原裁决已过期，需复核" if (amt_dec and amt_dec.get("stale")) else "待核"
            amt_note = f"【金额/口径分歧·{stale_tag}：{'；'.join(parts)}】"
        elif amt_recs:
            r0 = amt_recs[0]
            amt_note = f"涉及金额 {r0['amt']:,.2f}元" + (f"（{r0['nature']}）" if r0.get("nature") else "")
        else:
            amt_note = ""

        # 生成严格合规的带引注叙述句
        cites = "、".join(dict.fromkeys(_cite_tag(r) for r in recs))
        state = f.get("state") or "occ"
        if state == "agr":
            lead = f"据{cites}约定：{f['title']}"
        elif state == "est":
            lead = f"据{cites}推定：{f['title']}"
        elif f.get("stmt_only"):
            lead = f"据{cites}单方陈述：{f['title']}"
        else:
            prefix = f"{date_display}，" if date_display != "未载明日期" else ""
            lead = f"{prefix}{f['title']}{cites}"
        extras = [x for x in (date_note, amt_note) if x]
        narrative_line = lead + ("。" + " ".join(extras) if extras else "。")

        # 核验与裁决状态摘要（单方陈述主标签只留「单方陈述」，绝不将机器定位误标为已核）
        eff_state_label = "单方陈述" if f.get("stmt_only") else (f.get("state_label") or state)
        status_bits = [eff_state_label]
        has_active_decision = False
        for t in f_targets:
            dec = t.get("decision")
            if dec and dec.get("state") == "active":
                has_active_decision = True
                dec_st = str(dec.get("status") or "")
                if dec_st == "adopted":
                    status_bits.append(f"律师已采信({dec.get('chosen_label') or dec_st})")
                elif dec_st == "confirmed":
                    status_bits.append("律师已核知晓")
                elif dec_st == "dismissed":
                    status_bits.append("律师已标暂忽略")
                else:
                    status_bits.append(f"已处置({dec.get('chosen_label') or dec_st})")
            elif dec and dec.get("stale"):
                status_bits.append("原选择过期需复核")
            else:
                status_bits.append("存在待核分歧")
        if not f_targets and not has_active_decision:
            status_bits.append("已定位，未人工核对")

        fact_rows.append(
            dict(
                id=f["id"],
                t=f["t"],
                type_label=f.get("type_label") or f["t"],
                title=f["title"],
                state=state,
                state_label=eff_state_label,
                stmt_only=bool(f.get("stmt_only")),
                key=bool(f.get("key")),
                date_display=date_display,
                has_date=date_display != "未载明日期",
                sort_key=list(sort_key),
                has_conflict=bool(f_targets),
                status_summary=" · ".join(status_bits),
                narrative_line=narrative_line,
                cites=cites,
                recs=recs,
            )
        )

    # 2) 时间线分组：已发生/推定按日期排主轴；约定(agr)单列；无日期单列（绝不把合同约定混成已发生事件）
    occurred_dated = sorted([r for r in fact_rows if r["state"] != "agr" and r["has_date"]], key=lambda x: (x["sort_key"], x["id"]))
    occurred_undated = [r for r in fact_rows if r["state"] != "agr" and not r["has_date"]]
    agreed_items = sorted([r for r in fact_rows if r["state"] == "agr"], key=lambda x: (x["sort_key"], x["id"]))

    # 3) 多材料对照矩阵（行=事实，列=参与材料）
    matrix_cols = [
        dict(id=did, title=(docs_by_id.get(did) or {}).get("title") or did)
        for did in involved_doc_ids
    ]
    matrix_rows = []
    for fr in fact_rows:
        cells = {}
        for r in fr["recs"]:
            cells.setdefault(r["d"], []).append(
                dict(
                    d=r["d"],
                    page=r.get("page", 0),
                    item=r.get("item", ""),
                    sids=r.get("sids") or [],
                    regions=r.get("regions") or [],
                    date=_format_rec_date(r) if r.get("s") else "",
                    amt=r.get("amt"),
                    nature=r.get("nature", ""),
                    q=r.get("q", ""),
                )
            )
        matrix_rows.append(
            dict(
                fact_id=fr["id"],
                title=fr["title"],
                state_label=fr["state_label"],
                has_conflict=fr["has_conflict"],
                status_summary=fr["status_summary"],
                cells=cells,
            )
        )

    return dict(
        case_id=case["id"],
        case_name=case.get("name") or "未命名案卷",
        case_version=case.get("version", 1),
        cause=bundle.get("cause") or "通用案件",
        engine=bundle.get("engine") or "agent",
        summary=bundle.get("summary") or "",
        parties=bundle.get("parties") or [],
        scope_notes=scope_notes,
        timeline=dict(
            occurred=occurred_dated,
            agreed=agreed_items,
            undated=occurred_undated,
        ),
        matrix=dict(cols=matrix_cols, rows=matrix_rows),
        chronicle=occurred_dated + agreed_items + occurred_undated,
        claims=bundle.get("claims") or [],
        decision_view=dv,
        changes=case.get("changes") or [],
    )


def export_md(case, *, _base=None):
    """导出纯 Markdown 大事记表、带引注事实经过与冲突裁决清单（转义原始 HTML 标签）。"""
    m = _base["dm"] if _base is not None else build_delivery_model(case)
    if not m:
        raise ValueError("当前案卷尚无全案事实表，请先执行「全案事实」精读")
    fp = facts_fingerprint(
        case,
        _model=m,
        _doc_revs=_base["doc_revs"] if _base is not None else None,
        _ledger_fp=_base["led"]["fingerprint"] if _base is not None and _base.get("led") else None,
    )
    dv = m["decision_view"]
    lines = [
        f"# {_md_prose(m['case_name'])} · 案件事实与核查交付稿",
        f"- 案由：{_md_prose(m['cause'])} | 案卷版本：v{m['case_version']} | 内容指纹：`{fp[:8]}` | 整理引擎：{_md_prose(m['engine'])}",
        f"- 取材与核验范围：{_md_prose('；'.join(m['scope_notes']))} | 待核状态：{_pending_summary(dv)}",
        "- 责任声明：本稿由「理卷 · Folio」按当前案卷版本生成，仅作律师阅卷底稿与起草参考，不构成法律结论；脱离工作台后不自动同步更新。",
        "",
    ]
    if m["summary"]:
        lines.extend(["## 一、案情概况", _md_prose(m["summary"]), ""])
    if m["parties"]:
        lines.append("## 二、相关主体")
        for p in m["parties"]:
            lines.append(f"- **{_md_prose(p['name'])}**（{_md_prose(p['role'])}）")
        lines.append("")

    lines.extend(
        [
            "## 三、案件大事记表",
            "| 编号 | 日期/期间 | 性质与类型 | 事实标题 | 依据材料与逐字引语 | 核验/裁决状态 |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for fr in m["chronicle"]:
        quotes = "；".join(f"{_cite_tag(r)}「{r.get('q', '')[:60]}」" for r in fr["recs"])
        lines.append(
            f"| {_md_cell(fr['id'])} | {_md_cell(fr['date_display'])} | {_md_cell(fr['state_label'] + '/' + fr['type_label'])} | "
            f"{_md_cell(fr['title'])} | {_md_cell(quotes)} | {_md_cell(fr['status_summary'])} |"
        )
    lines.append("")

    lines.append("## 四、带引注事实经过（可直接参考用于法律文书）")
    if m["timeline"]["occurred"]:
        lines.append("### （一）已发生事实经过")
        for fr in m["timeline"]["occurred"]:
            lines.append(f"- {_md_prose(fr['narrative_line'])}")
    if m["timeline"]["agreed"]:
        lines.append("### （二）合同/文件约定条款（不作已发生事实）")
        for fr in m["timeline"]["agreed"]:
            lines.append(f"- {_md_prose(fr['narrative_line'])}")
    if m["timeline"]["undated"]:
        lines.append("### （三）未载明具体日期的事实")
        for fr in m["timeline"]["undated"]:
            lines.append(f"- {_md_prose(fr['narrative_line'])}")
    lines.append("")

    if dv["targets"] or dv["unmatched"]:
        lines.append(f"## 五、跨文档冲突、待核项与律师裁决（已裁决 {dv['progress']['decided']}/{dv['progress']['total']}）")
        for t in dv["targets"]:
            dec = t.get("decision")
            if dec and dec.get("state") == "active":
                d_str = f"已裁决：{dec.get('chosen_label') or dec.get('status')}" + (f"（备注：{dec['note']}）" if dec.get("note") else "")
            elif dec and dec.get("stale"):
                d_str = f"【原裁决已过期需复核】{dec.get('stale_reason', '')}"
            else:
                d_str = "【待律师裁决】"
            lines.append(f"- **{_md_prose(t['topic'])}** — {_md_prose(t['text'])} → **{_md_prose(d_str)}**")
        for u in dv["unmatched"]:
            lines.append(f"- **【未匹配历史裁决】{_md_prose(u.get('topic', u.get('decision_id')))}** — {_md_prose(u.get('stale_reason', ''))}")
    return "\n".join(lines) + "\n"


_normalize_docx_zip = core.normalize_docx_zip


def export_docx(case, *, _base=None):
    """导出字节可复现的显式 A4 Word 交付文档（.docx）。"""
    m = _base["dm"] if _base is not None else build_delivery_model(case)
    if not m:
        raise ValueError("当前案卷尚无全案事实表，请先执行「全案事实」精读")
    fp = facts_fingerprint(
        case,
        _model=m,
        _doc_revs=_base["doc_revs"] if _base is not None else None,
        _ledger_fp=_base["led"]["fingerprint"] if _base is not None and _base.get("led") else None,
    )
    dv = m["decision_view"]

    doc = core.new_a4_doc(f"{m['case_name']} · 案件事实与核查交付稿", lr_mm=25.4, tb_mm=25.4)

    doc.add_heading(f"{m['case_name']} · 案件事实与核查交付稿", level=1)
    doc.add_paragraph(
        f"案由：{m['cause']} ｜ 案卷版本：v{m['case_version']} ｜ 内容指纹：{fp[:8]} ｜ 整理引擎：{m['engine']}"
    )
    doc.add_paragraph(
        f"取材与核验范围：{'；'.join(m['scope_notes'])} ｜ 待核状态：{_pending_summary(dv)}"
    )
    doc.add_paragraph("责任声明：本稿由「理卷 · Folio」生成，仅作律师阅卷底稿与起草参考，不构成法律结论；脱离工作台后不自动同步更新。")

    if m["summary"]:
        doc.add_heading("一、案情概况", level=2)
        doc.add_paragraph(m["summary"])

    doc.add_heading("二、案件大事记对照表", level=2)
    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    headers = ["编号", "日期/期间", "性质", "事实标题", "依据材料与原话", "核验/裁决状态"]
    for idx, h in enumerate(headers):
        tbl.rows[0].cells[idx].text = h
    for fr in m["chronicle"]:
        row = tbl.add_row().cells
        row[0].text = fr["id"]
        row[1].text = fr["date_display"]
        row[2].text = f"{fr['state_label']}/{fr['type_label']}"
        row[3].text = fr["title"]
        row[4].text = "\n".join(f"{_cite_tag(r)}「{r.get('q', '')[:80]}」" for r in fr["recs"])
        row[5].text = fr["status_summary"]

    doc.add_heading("三、带引注事实经过", level=2)
    if m["timeline"]["occurred"]:
        doc.add_heading("（一）已发生事实经过", level=3)
        for fr in m["timeline"]["occurred"]:
            doc.add_paragraph(fr["narrative_line"])
    if m["timeline"]["agreed"]:
        doc.add_heading("（二）合同/文件约定条款（不作已发生事实）", level=3)
        for fr in m["timeline"]["agreed"]:
            doc.add_paragraph(fr["narrative_line"])
    if m["timeline"]["undated"]:
        doc.add_heading("（三）未载明具体日期的事实", level=3)
        for fr in m["timeline"]["undated"]:
            doc.add_paragraph(fr["narrative_line"])

    dv = m["decision_view"]
    doc.add_heading(f"四、跨文档冲突、待核项与律师裁决（已裁决 {dv['progress']['decided']}/{dv['progress']['total']}）", level=2)
    if not dv["targets"] and not dv["unmatched"]:
        doc.add_paragraph("当前无跨文档日期/金额/算式冲突或待核异常。")
    else:
        for t in dv["targets"]:
            dec = t.get("decision")
            if dec and dec.get("state") == "active":
                d_str = f"已裁决：{dec.get('chosen_label') or dec.get('status')}" + (f"（备注：{dec['note']}）" if dec.get("note") else "")
            elif dec and dec.get("stale"):
                d_str = f"【原裁决过期需复核】{dec.get('stale_reason', '')}"
            else:
                d_str = "【待律师裁决】"
            doc.add_paragraph(f"• {t['topic']}：{t['text']} —— {d_str}")
        for u in dv["unmatched"]:
            doc.add_paragraph(f"• 【未匹配历史裁决】{u.get('topic', '')}：{u.get('stale_reason', '')}")

    return core.save_docx_bytes(doc)


def export_html(case, *, _base=None):
    """导出单文件零外链离线案件看板（严格 HTML 转义，无内联数据注入，A4 打印自动展开全页签）。"""
    m = _base["dm"] if _base is not None else build_delivery_model(case)
    if not m:
        raise ValueError("当前案卷尚无全案事实表，请先执行「全案事实」精读")
    fp = facts_fingerprint(
        case,
        _model=m,
        _doc_revs=_base["doc_revs"] if _base is not None else None,
        _ledger_fp=_base["led"]["fingerprint"] if _base is not None and _base.get("led") else None,
    )
    e = lambda s: html.escape(str(s or ""), quote=True)

    def render_tl_group(title, items):
        if not items:
            return ""
        cards = []
        for fr in items:
            recs_html = "".join(
                f"<div class='rec'><b>{e(_cite_tag(r))}</b> 「{e(r.get('q', ''))}」</div>" for r in fr["recs"]
            )
            if fr["stmt_only"]:
                badge = f"<span class='tag warn'>单方陈述</span><span class='tag'>{e(fr['type_label'])}</span>"
            else:
                badge = f"<span class='tag {e(fr['state'])}'>{e(fr['state_label'])}</span><span class='tag'>{e(fr['type_label'])}</span>"
            if fr["has_conflict"]:
                badge += "<span class='tag danger'>含待核分歧</span>"
            cards.append(
                f"<div class='tl-item'><div class='tl-date'>{e(fr['date_display'])}</div>"
                f"<div class='tl-body'><div class='tl-head'><b>{e(fr['id'])} · {e(fr['title'])}</b><div>{badge}</div></div>"
                f"{recs_html}</div></div>"
            )
        return f"<h3>{e(title)}</h3>" + "".join(cards)

    # 矩阵表
    cols = m["matrix"]["cols"]
    th_cols = "".join(f"<th>{e(col['id'])}<br><small>{e(col['title'][:12])}</small></th>" for col in cols)
    tr_rows = []
    for row in m["matrix"]["rows"]:
        tds = []
        for col in cols:
            entries = row["cells"].get(col["id"]) or []
            if not entries:
                tds.append("<td class='empty'>—</td>")
            else:
                parts = []
                for it in entries:
                    bits = [it["date"], f"{it['amt']:,.2f}元" if it["amt"] is not None else "", it["nature"]]
                    head = " · ".join(b for b in bits if b)
                    parts.append(f"<div>{(f'<b>{e(head)}</b><br>' if head else '')}<small>{e(it['q'][:45])}</small></div>")
                tds.append("<td>" + "<hr>".join(parts) + "</td>")
        cls = " class='conflict-row'" if row["has_conflict"] else ""
        tr_rows.append(
            f"<tr{cls}><td><b>{e(row['fact_id'])}</b> {e(row['title'])}<br><small>{e(row['status_summary'])}</small></td>{''.join(tds)}</tr>"
        )

    # 事实经过
    narr_blocks = []
    for sec_title, arr in (
        ("（一）已发生事实经过", m["timeline"]["occurred"]),
        ("（二）合同/文件约定条款（不作已发生事实）", m["timeline"]["agreed"]),
        ("（三）未载明具体日期的事实", m["timeline"]["undated"]),
    ):
        if arr:
            narr_blocks.append(f"<h3>{e(sec_title)}</h3><ul>" + "".join(f"<li>{e(fr['narrative_line'])}</li>" for fr in arr) + "</ul>")

    # 冲突与裁决
    dv = m["decision_view"]
    dec_cards = []
    for t in dv["targets"]:
        dec = t.get("decision")
        if dec and dec.get("state") == "active":
            st = f"<span class='tag ok'>已裁决：{e(dec.get('chosen_label') or dec.get('status'))}</span>"
        elif dec and dec.get("stale"):
            st = f"<span class='tag danger'>原裁决已过期需复核：{e(dec.get('stale_reason'))}</span>"
        else:
            st = "<span class='tag warn'>待律师裁决</span>"
        dec_cards.append(f"<div class='card'><div class='tl-head'><b>{e(t['topic'])}</b>{st}</div><p>{e(t['text'])}</p></div>")
    for u in dv["unmatched"]:
        dec_cards.append(
            f"<div class='card'><div class='tl-head'><b>【未匹配历史裁决】{e(u.get('topic', ''))}</b><span class='tag danger'>未自动归档</span></div><p>{e(u.get('stale_reason', ''))}</p></div>"
        )

    col = core.BRAND_COLORS
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(m['case_name'])} · 离线案件看板</title>
<style>
body{{font-family:"Inter",-apple-system,BlinkMacSystemFont,"PingFang SC","Helvetica Neue",sans-serif;margin:0;background:{col['surface']};color:{col['ink']};line-height:1.6}}
header{{background:#fff;border-bottom:1px solid {col['line']};padding:20px 28px}}
h1{{margin:0 0 6px;font-size:21px;letter-spacing:-0.02em}}
.meta{{color:{col['sub']};font-size:13px}}
nav{{display:flex;gap:8px;padding:12px 28px;background:#fff;border-bottom:1px solid {col['line']};flex-wrap:wrap}}
nav button{{padding:7px 16px;border:1px solid #C4C7D2;border-radius:999px;background:#fff;cursor:pointer;font-size:13px;color:{col['ink']}}}
nav button.on{{background:{col['accent']};color:#fff;border-color:{col['accent']}}}
main{{max-width:1120px;margin:20px auto;padding:0 24px 48px}}
.pane{{display:none;background:#fff;border:1px solid {col['line']};border-radius:20px;padding:22px 26px}}
.pane.on{{display:block}}
h2{{margin:0 0 12px;font-size:17px;border-left:4px solid {col['accent']};padding-left:10px}}
h3{{margin:16px 0 8px;font-size:14.5px;color:{col['ink']}}}
.tl-item{{display:grid;grid-template-columns:130px 1fr;gap:14px;padding:10px 0;border-bottom:1px solid #E8E9EE}}
.tl-date{{font-family:"JetBrains Mono",ui-monospace,monospace;font-variant-numeric:tabular-nums;font-weight:600;color:{col['ink']};font-size:13px}}
.tl-head{{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}}
.rec{{font-size:13px;color:{col['sub']};margin-top:4px}}
.tag{{display:inline-block;font-size:11.5px;padding:2px 9px;border-radius:999px;background:{col['tint']};color:{col['ink']};margin-left:4px}}
.tag.agr{{background:{col['agr_bg']};color:{col['agr_fg']}}}
.tag.est{{background:{col['est_bg']};color:{col['est_fg']}}}
.tag.warn{{background:{col['warn_bg']};color:{col['warn_fg']}}}
.tag.ok{{background:{col['ok_bg']};color:{col['ok_fg']}}}
.tag.danger{{background:{col['danger_bg']};color:{col['danger_fg']}}}
.table-wrap{{overflow-x:auto}}
table{{width:100%;border-collapse:collapse;font-size:12.5px}}
th,td{{border:1px solid {col['line']};padding:7px 8px;vertical-align:top;text-align:left}}
th{{background:{col['tint']};color:{col['ink']}}}
td.empty{{color:#60626B;text-align:center}}
tr.conflict-row td:first-child{{background:{col['warn_bg']}}}
.card{{padding:12px 0;border-bottom:1px solid #E8E9EE}}
@media print{{
  body{{background:#fff}}
  nav{{display:none}}
  .pane{{display:block!important;border:0;padding:8px 0;page-break-inside:avoid}}
  .table-wrap{{overflow:visible}}
}}
</style>
</head>
<body>
<header>
  <h1>{e(m['case_name'])} · 离线案件看板</h1>
  <div class="meta">案由：{e(m['cause'])} ｜ 案卷版本：v{e(m['case_version'])} ｜ 内容指纹：{e(fp[:8])} ｜ 整理引擎：{e(m['engine'])} ｜ 待核状态：{e(_pending_summary(dv))}</div>
  <div class="meta">取材范围：{'；'.join(e(x) for x in m['scope_notes'])} ｜ 仅作律师阅卷底稿，脱离工作台后不自动同步</div>
  {f"<p>{e(m['summary'])}</p>" if m['summary'] else ""}
</header>
<nav>
  <button type="button" class="on" data-t="tl">时间线</button>
  <button type="button" data-t="mx">多材料对照矩阵</button>
  <button type="button" data-t="nr">带引注事实经过</button>
  <button type="button" data-t="dc">冲突与律师裁决（{dv['progress']['decided']}/{dv['progress']['total']}）</button>
</nav>
<main>
  <section class="pane on" id="p-tl"><h2>时间线</h2>{render_tl_group('已发生事实主轴', m['timeline']['occurred'])}{render_tl_group('合同/文件约定条款（不作已发生事实）', m['timeline']['agreed'])}{render_tl_group('未载明具体日期的事实', m['timeline']['undated'])}</section>
  <section class="pane" id="p-mx"><h2>多材料对照矩阵</h2><div class="table-wrap"><table><thead><tr><th>事实</th>{th_cols}</tr></thead><tbody>{''.join(tr_rows)}</tbody></table></div></section>
  <section class="pane" id="p-nr"><h2>带引注事实经过</h2>{''.join(narr_blocks) or '<p>暂无事实经过。</p>'}</section>
  <section class="pane" id="p-dc"><h2>跨文档冲突与律师裁决</h2>{''.join(dec_cards) or '<p>当前无冲突或待核项。</p>'}</section>
</main>
<script>
document.querySelectorAll('nav button').forEach(function(b){{
  b.addEventListener('click',function(){{
    document.querySelectorAll('nav button').forEach(function(x){{x.classList.remove('on');}});
    document.querySelectorAll('.pane').forEach(function(x){{x.classList.remove('on');}});
    b.classList.add('on');
    var el=document.getElementById('p-'+b.getAttribute('data-t'));
    if(el) el.classList.add('on');
  }});
}});
</script>
</body>
</html>
"""
