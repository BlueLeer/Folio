"""WP2 五层覆盖账本与「统一异常队列」（防假覆盖与静默漏证核心底盘）。

核心设计（依据 ADR-01 v2 第 3.1 节）：
1. 基础记录 + 派生状态（绝不把五层全持久化，避免重跑或改 OCR 后状态互相打架）：
   - L1 材料（imported / failed / missing）
   - L2 页面（readable / partial / unreadable / pending）
   - L3 区块（processed / pending / failed / excluded；允许“有坐标、无文字”的盲区入账）
   - L4 引用（support / counter / qualify / unlinked；追踪片断区间与邻行限定语）
   - L5 争点与核验（open / reviewed / unresolved / stale；绑定内容版本 reviewed_rev）
2. 三类确定性自动防假覆盖检查，全部收敛到一个「统一异常队列」：
   - 同段/邻行限定语未吸收（unabsorbed_qualifier）：如引用了“应付20万”，漏了同行“但须验收合格后方可付款”或邻行“其中3万已抵扣”；
   - OCR 盲区、双引擎剧烈分歧、低可读性页与截断材料（ocr_blind_region / ocr_divergence / ocr_low_confidence / page_unreadable / doc_truncated）；
   - 不依赖已知争点的未解释高风险材料（unexplained_material）：覆盖含通用文书（profile=None）在内的一切未引用高价值行。
3. 侧车存储（data/<cid>/coverage.json）仅保存律师显式人工处置与不可变审计流水，绝不改 case.json 字节：
   - 查看、滚动、展开原图切片绝不自动标已核；
   - 模型建议的“重复/无关”仅作待确认提示，绝不自动销账；
   - 底层 OCR 原文、双引擎读数或页面状态变动导致 content_rev 变化时，旧处置自动标为 stale 重新拉回待处理队列。
"""

import difflib
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from folio.core import doc_refs
from folio.facts import decisions

SCHEMA_VERSION = "coverage-actions/1"
VALID_ACTIONS = ("confirm_irrelevant", "link_issue", "keep_pending", "ocr_reviewed")

# 同段/邻行限定语、条件、否定、抵扣与例外触发词
QUALIFIER_RE = re.compile(
    r"(?:但(?:是)?|不过|除(?:外|非)?|其中|已付|已支付|已结清|抵扣|扣减|折抵|冲抵|退回|退款|"
    r"验收(?:合格)?后|前提|条件|不含|未含|不构成|违约金|暂缓|分期|另有约定|仅限|免除|驳回|异议|拒绝|未收到)"
)

# 不依赖已知争点的未解释高风险片段（金额、日期、关键法律/交易/反向陈述）
HIGH_RISK_UNEXPLAINED_RE = re.compile(
    r"(?:"
    r"(?:人民币|¥|￥)?\s*\d[\d,]*(?:\.\d{1,2})?\s*(?:万?元|块)"
    r"|20\d{2}\s*[年./-]\s*\d{1,2}\s*[月./-]\s*\d{1,2}日?"
    r"|尚欠|欠款|货款|已付|已支付|抵扣|扣减|违约金?|解除|退货|退款|异议|拒绝|确认|签收|承诺|赔偿|工伤|受伤|未收到|结算|对账"
    r")"
)

_DIGIT_TOKEN_RE = re.compile(r"\d[\d,.]*")
_NOISE_LINE_RE = re.compile(r"^(?:第?\s*\d+\s*页(?:/共?\s*\d+\s*页)?|\d{1,2}:\d{2}|[\W_]+)$")


def _short_hash(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _norm_compact(text):
    return re.sub(r"[\s,，。；;：:、\"'“”‘’（）()]+", "", str(text or "")).lower()


def _extract_digits(text):
    return [re.sub(r"[,，]", "", m) for m in _DIGIT_TOKEN_RE.findall(str(text or ""))]


_HIGH_STAKES_VISION_RE = re.compile(r"(?:\d|元|万|年|月|日|姓名|医院|公司|合同|金额|签收)")


def _is_low_conf_span(s):
    """按 OCR 引擎特性判定低置信度：Apple Vision 仅输出 1.0/0.5/0.3 三档分桶，0.5 属正常不得误报。"""
    if "original" in s:
        return False
    score = s.get("score")
    if score is None:
        return False
    stext = str(s.get("text") or "").strip()
    if len(stext) < 2 or _NOISE_LINE_RE.fullmatch(stext):
        return False
    eng = str(s.get("engine") or "").lower()
    fscore = float(score)
    if eng.startswith("apple-vision"):
        # Apple Vision 0.5 极其常见且清晰；仅在 0.3 档且含数字/日期/金额/主体关键项且未做二轮读数时告警
        return fscore <= 0.35 and not s.get("alternative") and bool(_HIGH_STAKES_VISION_RE.search(stext))
    return fscore < 0.65


def _is_severe_divergence(a, b):
    ta, tb = str(a or "").strip(), str(b or "").strip()
    if not ta or not tb or _norm_compact(ta) == _norm_compact(tb):
        return False
    # 数字/金额/日期任何不一致均视为高危分歧
    if _extract_digits(ta) != _extract_digits(tb):
        return True
    ratio = difflib.SequenceMatcher(None, _norm_compact(ta), _norm_compact(tb)).ratio()
    return ratio < 0.80


def _coverage_path(case_dir):
    return Path(case_dir) / "coverage.json"


def load_actions(case_dir):
    def _empty():
        return dict(
            schema=SCHEMA_VERSION,
            actions={},
            issue_links={},
            counter_checks={},
            row_verifications={},
            issue_overrides={},
            issue_slot_na={},
            history=[],
        )

    if not case_dir:
        return _empty()
    p = _coverage_path(case_dir)
    if not p.exists():
        return _empty()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return _empty()
        return dict(
            schema=data.get("schema") or SCHEMA_VERSION,
            actions=dict(data.get("actions") or {}),
            issue_links=dict(data.get("issue_links") or {}),
            counter_checks=dict(data.get("counter_checks") or {}),
            row_verifications=dict(data.get("row_verifications") or {}),
            issue_overrides=dict(data.get("issue_overrides") or {}),
            issue_slot_na=dict(data.get("issue_slot_na") or {}),
            history=list(data.get("history") or []),
        )
    except (OSError, ValueError):
        return _empty()


def save_actions(case_dir, data):
    if not case_dir:
        return
    p = _coverage_path(case_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _extract_qualifier_clause(text):
    """提取触发限定语的上下文子句，便于高亮给律师。"""
    t = str(text or "").strip()
    m = QUALIFIER_RE.search(t)
    if not m:
        return ""
    start = m.start()
    # 向前找到最近分句标点
    sep = max(t.rfind("，", 0, start), t.rfind("。", 0, start), t.rfind("；", 0, start), t.rfind(",", 0, start))
    clause_start = sep + 1 if sep >= 0 else start
    return t[clause_start:].strip()[:120]


def _unabsorbed_same_line_qualifier(span_text, rec_q, fact_title):
    """检测同行已引用句中未被命题/引语吸收的限定条件、否定词或抵扣金额。"""
    full = str(span_text or "").strip()
    if not full or not QUALIFIER_RE.search(full):
        return ""
    q = str(rec_q or "").strip()
    title = str(fact_title or "").strip()
    # 先判断完整句子里有哪些限定词
    full_hits = [m.group(0) for m in QUALIFIER_RE.finditer(full)]
    if not full_hits:
        return ""
    # 计算剩余未被引语 q 覆盖的片段
    remainder = full
    if q and q in full:
        remainder = (full.replace(q, " ", 1)).strip()
    elif q and _norm_compact(q) and _norm_compact(q) in _norm_compact(full):
        # 宽松匹配：仍检查限定词是否出现在 q 或 title 中
        remainder = full
    unabsorbed = [h for h in full_hits if h not in title and (not q or h not in q)]
    if not unabsorbed:
        # 即使标题含同一个词，若剩余片段里带有新的数字/金额且未在 q/title 中出现，也必须告警
        rem_digits = set(_extract_digits(remainder)) - set(_extract_digits(q)) - set(_extract_digits(title))
        if remainder != full and QUALIFIER_RE.search(remainder) and rem_digits:
            return _extract_qualifier_clause(remainder)
        return ""
    # 从首个未吸收限定词处截取子句
    first = unabsorbed[0]
    pos = full.find(first)
    sep = max(full.rfind("，", 0, pos), full.rfind("。", 0, pos), full.rfind("；", 0, pos), full.rfind(",", 0, pos))
    return full[sep + 1 if sep >= 0 else pos :].strip()[:120]


STRUCTURAL_KINDS = frozenset(
    {"page_unreadable", "doc_truncated", "ocr_blind_region", "ocr_divergence", "ocr_low_confidence"}
)
HEURISTIC_KINDS = frozenset({"unabsorbed_qualifier", "unexplained_material"})


def build_coverage_ledger(
    case,
    *,
    case_dir=None,
    actions_state=None,
    _dv=None,
    _ev=None,
    include_heuristics=True,
    max_heuristic_per_doc=15,
):
    """动态派生五层覆盖账本与统一异常队列（纯只读；明确拆分 structural 硬盲区与 heuristic 离线启发式线索）。"""
    docs = list(case.get("docs") or [])
    docs_by_id = {d["id"]: d for d in docs}
    sources = {s["id"]: s for s in (case.get("sources") or []) if isinstance(s, dict) and s.get("id")}
    cf = case.get("case_facts") if isinstance(case.get("case_facts"), dict) else {}
    facts = cf.get("facts") or []
    cov_pages = cf.get("covered_pages") or {}
    dv = _dv if _dv is not None else decisions.reconcile(case)

    if actions_state is None:
        actions_state = load_actions(case_dir)
    saved_actions = actions_state.get("actions") or {}
    saved_issue_links = actions_state.get("issue_links") or {}

    # 获取当前排除池文档（含目录显式忽略件；模型自动建议的重复件绝不自动销账）
    excluded_doc_ids = {d["id"] for d in docs if d.get("ignored")}
    if _ev is not None:
        for ex in _ev.get("excluded_pool") or []:
            excluded_doc_ids.add(ex["doc_id"])
        for row in _ev.get("rows") or []:
            if row.get("excluded"):
                excluded_doc_ids.update(row.get("docs") or [])
    else:
        for ex in case.get("evidence_excluded") or []:
            if isinstance(ex, dict) and ex.get("doc_id"):
                excluded_doc_ids.add(ex["doc_id"])

    # 收集已被 case_facts 引用的 (doc_id, sid) 与其关联 fact/rec
    fact_cited_sids = {}  # (doc_id, sid) -> list[(fact, rec)]
    fact_cited_docs = set()
    for f in facts:
        for r in f.get("recs") or []:
            did = r.get("d")
            if not did:
                continue
            fact_cited_docs.add(did)
            for sid in r.get("sids") or []:
                fact_cited_sids.setdefault((did, sid), []).append((f, r))

    # 收集单材料已确认条目覆盖的 (doc_id, sid)
    item_confirmed_sids = set()
    for d in docs:
        if d.get("ignored"):
            continue
        did = d["id"]
        for it in d.get("items") or []:
            if it.get("status") == "confirmed":
                for sid in it.get("sids") or ([it["sid"]] if it.get("sid") else []):
                    item_confirmed_sids.add((did, sid))

    # --- L1 材料层 & L2 页面层 & L3 区块层 ---
    l1_materials = []
    l2_pages = []
    l3_counts = {"processed": 0, "pending": 0, "failed": 0, "excluded": 0}
    l4_counts = {"support": 0, "counter": 0, "qualify": 0, "unlinked": 0}

    raw_exceptions = []
    seen_exc_keys = set()
    qualifier_flagged_spans = set()  # (doc_id, sid) 避免在 Check C 中重复告警
    heuristic_per_doc = {}
    truncated_heuristics_count = 0

    def _push_exc(key, kind, priority, doc_id, page, title, detail, *, content_rev, sid="", box=None, extra=None):
        nonlocal truncated_heuristics_count
        if key in seen_exc_keys:
            return
        layer = "heuristic" if kind in HEURISTIC_KINDS else "structural"
        if layer == "heuristic":
            if not include_heuristics:
                return
            cur_cnt = heuristic_per_doc.get(doc_id, 0)
            if max_heuristic_per_doc is not None and cur_cnt >= max_heuristic_per_doc:
                truncated_heuristics_count += 1
                return
            heuristic_per_doc[doc_id] = cur_cnt + 1
        seen_exc_keys.add(key)
        d_obj = docs_by_id.get(doc_id)
        pg_i = int(page or 0)
        src_ref = doc_refs.page_src_ref(d_obj, pg_i) if d_obj else None
        item = dict(
            key=key,
            kind=kind,
            source_layer=layer,
            priority=priority,
            doc=doc_id,
            doc_title=(d_obj or {}).get("title") or doc_id,
            page=pg_i,
            sid=sid,
            box=list(box) if box else [],
            title=title,
            detail=detail,
            content_rev=content_rev,
        )
        if src_ref:
            item["src"] = src_ref
        if extra:
            item.update(extra)
        raw_exceptions.append(item)

    for d in docs:
        if d.get("ignored"):
            continue
        did = d["id"]
        refs = d.get("refs") or []
        prs = d.get("page_records") or []
        spans = d.get("spans") or []
        blinds = d.get("blind_regions") or []
        is_excluded = did in excluded_doc_ids
        doc_cov = cov_pages.get(did) if isinstance(cov_pages.get(did), dict) else None
        is_truncated = bool(doc_cov and doc_cov.get("truncated"))

        # L1 状态
        missing_src = any(
            isinstance(ref, (list, tuple)) and len(ref) >= 1 and ref[0] not in sources
            for ref in refs
        )
        all_failed = bool(prs) and all(pr.get("status") == "failed" for pr in prs)
        l1_state = "missing" if missing_src else ("failed" if all_failed else "imported")
        l1_materials.append(dict(doc=did, title=d.get("title") or did, state=l1_state, pages=int(d.get("pages") or len(refs) or 1)))

        if is_truncated:
            _push_exc(
                f"TRUNC-{did}",
                "doc_truncated",
                "high",
                did,
                0,
                f"长材料《{d.get('title') or did}》曾被截断未读全",
                "该材料在全案精读时触发截断，后半部分内容尚未被模型读取，需增量补读或人工复核。",
                content_rev=_short_hash({"did": did, "cov": doc_cov, "spans": len(spans)}),
            )

        # 按页归集 spans 与 blind_regions
        page_count = max(int(d.get("pages") or len(refs) or 1), len(prs), 1)
        spans_by_page = {}
        for s in spans:
            spans_by_page.setdefault(int(s.get("page") or 0), []).append(s)
        blinds_by_page = {}
        for br in blinds:
            blinds_by_page.setdefault(int(br.get("page") or 0), []).append(br)

        for pg in range(page_count):
            pr = next((x for x in prs if int(x.get("page") or 0) == pg), None) or {}
            pg_spans = spans_by_page.get(pg, [])
            pg_blinds = blinds_by_page.get(pg, [])
            pg_text = (d.get("text") or [])[pg] if pg < len(d.get("text") or []) else ""
            pr_status = pr.get("status") or "parsed"

            pg_has_divergence = False
            pg_has_low_conf = False
            for s in pg_spans:
                if "original" in s:
                    continue
                alt = s.get("alternative")
                vtxt = s.get("vision_text")
                if (alt and _is_severe_divergence(s.get("text"), alt)) or (vtxt and _is_severe_divergence(s.get("text"), vtxt)):
                    pg_has_divergence = True
                if _is_low_conf_span(s):
                    pg_has_low_conf = True

            pg_src = doc_refs.page_src_ref(d, pg)
            rev_loc = {"src": pg_src} if pg_src else {"did": did, "pg": pg}
            if pr_status in ("failed", "blank") or (not pg_spans and not str(pg_text or "").strip()):
                readability = "unreadable"
                _push_exc(
                    f"PAGE-{did}-{pg}",
                    "page_unreadable",
                    "high",
                    did,
                    pg,
                    f"《{d.get('title') or did}》第 {pg + 1} 页未识出有效文字或清晰度不足",
                    pr.get("reason") or "页面空白、扫描过暗或 OCR 识别失败，请直接对照原件核查。",
                    content_rev=_short_hash({**rev_loc, "status": pr_status, "span_cnt": len(pg_spans), "text": pg_text}),
                )
            elif pr_status == "low_quality":
                readability = "partial"
                _push_exc(
                    f"PAGE-{did}-{pg}",
                    "page_unreadable",
                    "high",
                    did,
                    pg,
                    f"《{d.get('title') or did}》第 {pg + 1} 页清晰度偏低",
                    pr.get("reason") or "页面质量偏低，存在漏识风险，请展开原图核查。",
                    content_rev=_short_hash({**rev_loc, "status": pr_status, "span_cnt": len(pg_spans), "text": pg_text}),
                )
            elif pg_blinds or pg_has_divergence or pg_has_low_conf:
                readability = "partial"
            else:
                readability = "readable"

            l2_pages.append(
                dict(
                    doc=did,
                    page=pg,
                    readability=readability,
                    span_count=len(pg_spans),
                    blind_count=len(pg_blinds),
                )
            )

            # Check B1: 有坐标、无文字/低置信度的盲区入账（L3 = failed）
            for br in pg_blinds:
                l3_counts["failed"] += 1
                _push_exc(
                    f"BLIND-{did}-{br['id']}",
                    "ocr_blind_region",
                    "high",
                    did,
                    pg,
                    f"疑似未识出手写/模糊区域（第 {pg + 1} 页）",
                    br.get("reason") or "检测器发现疑似文字/手写区域但未识别出可靠文本，请展开原图局部核查。",
                    content_rev=_short_hash(br),
                    sid=br["id"],
                    box=br.get("box") or [],
                    extra=dict(raw_text=br.get("raw_text") or "", score=br.get("score", 0.0)),
                )

            # 遍历该页 spans：统计 L3/L4 并执行 Check B2（分歧/低置信度）
            for s in pg_spans:
                sid = s["id"]
                stext = str(s.get("text") or "").strip()
                cited_entries = fact_cited_sids.get((did, sid)) or []
                is_cited = bool(cited_entries)

                # L3 区块状态
                if is_excluded:
                    l3_counts["excluded"] += 1
                elif _is_low_conf_span(s):
                    l3_counts["failed"] += 1
                elif is_cited or (doc_cov and not is_truncated) or (did, sid) in item_confirmed_sids:
                    l3_counts["processed"] += 1
                else:
                    l3_counts["pending"] += 1

                # L4 引用状态
                if is_cited:
                    l4_counts["support"] += 1
                else:
                    l4_counts["unlinked"] += 1

                # Check B2: 双引擎剧烈分歧 / 低置信度（已人工修订 "original" in s 则不再告警）
                if "original" not in s:
                    alt = s.get("alternative")
                    vtxt = s.get("vision_text")
                    other_txt = alt if (alt and _is_severe_divergence(stext, alt)) else (vtxt if (vtxt and _is_severe_divergence(stext, vtxt)) else "")
                    if other_txt:
                        _push_exc(
                            f"DIV-{did}-{sid}",
                            "ocr_divergence",
                            "high",
                            did,
                            pg,
                            f"双引擎 OCR 读数存在实质分歧（第 {pg + 1} 页）",
                            f"当前文本「{stext[:60]}」与另一引擎「{other_txt[:60]}」不一致（含数字或关键字符差异），请展开原图确认。",
                            content_rev=_short_hash({"sid": sid, "text": stext, "other": other_txt}),
                            sid=sid,
                            box=s.get("box") or [],
                            extra=dict(current_text=stext, alternative_text=other_txt),
                        )
                    elif _is_low_conf_span(s):
                        _push_exc(
                            f"LOWC-{did}-{sid}",
                            "ocr_low_confidence",
                            "normal",
                            did,
                            pg,
                            f"OCR 识别置信度偏低（第 {pg + 1} 页）",
                            f"识别结果「{stext[:60]}」（score={float(s['score']):.2f}），建议核对原图。",
                            content_rev=_short_hash({"sid": sid, "text": stext, "score": s.get("score")}),
                            sid=sid,
                            box=s.get("box") or [],
                        )

            # Check A: 同段/同行 & 邻行限定语检查（防假覆盖核心！）
            sid_to_idx = {s["id"]: idx for idx, s in enumerate(pg_spans)}
            for idx, s in enumerate(pg_spans):
                sid = s["id"]
                cited_entries = fact_cited_sids.get((did, sid)) or []
                if not cited_entries:
                    continue
                stext = str(s.get("text") or "").strip()
                # A1: 同行未吸收限定语
                for f, r in cited_entries:
                    clause = _unabsorbed_same_line_qualifier(stext, r.get("q"), f.get("title"))
                    if clause:
                        l4_counts["qualify"] += 1
                        qualifier_flagged_spans.add((did, sid))
                        _push_exc(
                            f"QUAL-SAME-{did}-{sid}-{f['id']}",
                            "unabsorbed_qualifier",
                            "high",
                            did,
                            pg,
                            f"同句存在未被 {f['id']} 吸收的限定/条件表述",
                            f"命题「{f.get('title', '')}」引用了本行，但同句还包含限定/条件/抵扣内容：「{clause}」。",
                            content_rev=_short_hash({"sid": sid, "text": stext, "fact_id": f["id"], "title": f.get("title"), "q": r.get("q")}),
                            sid=sid,
                            box=s.get("box") or [],
                            extra=dict(fact_id=f["id"], qualifier_clause=clause, span_text=stext),
                        )
                # A2: 紧邻前后行（同页 idx-1 / idx+1）未被引用的限定/抵扣/例外句
                for nb_idx in (idx - 1, idx + 1):
                    if not (0 <= nb_idx < len(pg_spans)):
                        continue
                    nb = pg_spans[nb_idx]
                    nb_sid = nb["id"]
                    if (did, nb_sid) in fact_cited_sids:
                        continue
                    nb_text = str(nb.get("text") or "").strip()
                    if len(nb_text) < 4 or not QUALIFIER_RE.search(nb_text):
                        continue
                    f0 = cited_entries[0][0]
                    if nb_text in (f0.get("title") or ""):
                        continue
                    l4_counts["qualify"] += 1
                    qualifier_flagged_spans.add((did, nb_sid))
                    clause = _extract_qualifier_clause(nb_text)
                    _push_exc(
                        f"QUAL-ADJ-{did}-{nb_sid}-{f0['id']}",
                        "unabsorbed_qualifier",
                        "high",
                        did,
                        pg,
                        f"紧邻 {f0['id']} 引文旁存在未吸收限定/抵扣句",
                        f"与 {f0['id']}（「{f0.get('title', '')}」）相邻的第 {pg + 1} 页原文包含限定/抵扣表述：「{clause}」。",
                        content_rev=_short_hash({"nb_sid": nb_sid, "nb_text": nb_text, "fact_id": f0["id"], "title": f0.get("title")}),
                        sid=nb_sid,
                        box=nb.get("box") or [],
                        extra=dict(fact_id=f0["id"], qualifier_clause=clause, span_text=nb_text),
                    )

            # Check C: 不依赖已知争点的未解释高风险材料（涵盖 profile=None 通用文书）
            if not is_excluded:
                for s in pg_spans:
                    sid = s["id"]
                    if (did, sid) in fact_cited_sids or (did, sid) in qualifier_flagged_spans:
                        continue
                    # 已有确认且具备真实原文定位的摘录不重复列为「未摘录遗漏」
                    if (did, sid) in item_confirmed_sids:
                        continue
                    box = s.get("box")
                    if box and len(box) >= 2 and (box[1] < 0.06 or box[1] > 0.95):
                        continue
                    stext = str(s.get("text") or "").strip()
                    if len(stext) < 5 or _NOISE_LINE_RE.fullmatch(stext):
                        continue
                    if HIGH_RISK_UNEXPLAINED_RE.search(stext):
                        _push_exc(
                            f"UNEXP-{did}-{sid}",
                            "unexplained_material",
                            "high" if re.search(r"尚欠|欠款|抵扣|扣减|违约|解除|退货|拒绝|异议|工伤|未收到", stext) else "normal",
                            did,
                            pg,
                            f"未关联事实的高风险原文（《{d.get('title') or did}》第 {pg + 1} 页）",
                            f"该段尚未进入全案事实或核验记录：「{stext[:90]}」。",
                            content_rev=_short_hash({"sid": sid, "text": stext, "in_facts": False}),
                            sid=sid,
                            box=box or [],
                            extra=dict(span_text=stext),
                        )

    # --- 叠加人工处置与版本失效（关联争点 issue_links 独立于销账处置，绝不因关联争点就消掉未核异常）---
    by_src_action = {}
    for act_val in saved_actions.values():
        if isinstance(act_val, dict) and act_val.get("src") and act_val.get("kind") and act_val.get("reviewed_rev"):
            sk = (str(act_val["kind"]), tuple(act_val["src"]), str(act_val.get("sid") or ""))
            by_src_action[sk] = act_val
    by_src_link = {}
    for lnk_val in saved_issue_links.values():
        if isinstance(lnk_val, dict) and lnk_val.get("src") and lnk_val.get("kind") and lnk_val.get("issue_id"):
            sk = (str(lnk_val["kind"]), tuple(lnk_val["src"]), str(lnk_val.get("sid") or ""))
            by_src_link[sk] = lnk_val
    active_exceptions = []
    resolved_exceptions = []
    for item in raw_exceptions:
        act = saved_actions.get(item["key"])
        if act is None and item.get("src"):
            sk = (str(item["kind"]), tuple(item["src"]), str(item.get("sid") or ""))
            cand = by_src_action.get(sk)
            if isinstance(cand, dict) and cand.get("reviewed_rev") == item["content_rev"]:
                act = cand
        lnk = saved_issue_links.get(item["key"])
        if lnk is None and item.get("src"):
            sk = (str(item["kind"]), tuple(item["src"]), str(item.get("sid") or ""))
            lnk = by_src_link.get(sk)
        # 兼容历史版本将 link_issue 存在 actions 里的记录：提炼为 linked_issue_id，但绝不当作已完成核对销账
        linked_issue_id = str((lnk or {}).get("issue_id") or "").strip()
        if not linked_issue_id and isinstance(act, dict) and act.get("action") == "link_issue":
            linked_issue_id = str(act.get("issue_id") or "").strip()
        enriched_item = {**item, "linked_issue_id": linked_issue_id}
        if isinstance(act, dict) and act.get("action") in ("confirm_irrelevant", "ocr_reviewed"):
            if act.get("reviewed_rev") == item["content_rev"]:
                resolved_exceptions.append(
                    {
                        **enriched_item,
                        "status": "resolved",
                        "stale": False,
                        "disposition": act,
                    }
                )
            else:
                active_exceptions.append(
                    {
                        **enriched_item,
                        "status": "stale",
                        "stale": True,
                        "stale_reason": "底层 OCR 原文、识别读数或关联内容已变动，原人工处置已失效，请重新核对。",
                        "prior_disposition": act,
                    }
                )
        else:
            active_exceptions.append(
                {
                    **enriched_item,
                    "status": "pending",
                    "stale": False,
                    "disposition": act if isinstance(act, dict) else None,
                }
            )

    prio_rank = {"high": 0, "normal": 1}
    active_exceptions.sort(key=lambda x: (0 if x["stale"] else 1, prio_rank.get(x["priority"], 9), x["doc"], x["page"], x["key"]))

    # --- L5 争点与核验状态汇总 ---
    dec_prog = dv["progress"]
    l5_summary = dict(
        open=dec_prog["pending"] + sum(1 for x in active_exceptions if not x["stale"]),
        reviewed=dec_prog["decided"] + len(resolved_exceptions),
        unresolved=dec_prog["unmatched"],
        stale=dec_prog["stale"] + sum(1 for x in active_exceptions if x["stale"]),
    )

    by_kind = {}
    for x in active_exceptions:
        by_kind[x["kind"]] = by_kind.get(x["kind"], 0) + 1

    layers = dict(
        l1_materials=dict(
            total=len(l1_materials),
            imported=sum(1 for m in l1_materials if m["state"] == "imported"),
            failed=sum(1 for m in l1_materials if m["state"] == "failed"),
            missing=sum(1 for m in l1_materials if m["state"] == "missing"),
            items=l1_materials,
        ),
        l2_pages=dict(
            total=len(l2_pages),
            readable=sum(1 for p in l2_pages if p["readability"] == "readable"),
            partial=sum(1 for p in l2_pages if p["readability"] == "partial"),
            unreadable=sum(1 for p in l2_pages if p["readability"] == "unreadable"),
            items=l2_pages,
        ),
        l3_regions=l3_counts,
        l4_refs=l4_counts,
        l5_review=l5_summary,
    )

    return dict(
        schema="coverage-ledger/1",
        case_id=case["id"],
        case_version=int(case.get("version") or 1),
        layers=layers,
        queue_summary=dict(
            active_total=len(active_exceptions),
            structural_total=sum(1 for x in active_exceptions if x.get("source_layer") == "structural"),
            heuristic_total=sum(1 for x in active_exceptions if x.get("source_layer") == "heuristic"),
            truncated_heuristics_count=truncated_heuristics_count,
            high_priority=sum(1 for x in active_exceptions if x["priority"] == "high"),
            stale_total=sum(1 for x in active_exceptions if x["stale"]),
            resolved_total=len(resolved_exceptions),
            by_kind=by_kind,
        ),
        exceptions=active_exceptions,
        resolved=resolved_exceptions,
    )


def apply_coverage_action(case, body, *, case_dir=None, actions_state=None):
    """对统一异常队列中的条目写入律师显式处置，绑定当前 content_rev 并落盘至侧车 coverage.json。"""
    if not isinstance(body, dict):
        raise ValueError("异常处置请求格式无效")
    if body.get("op") == "row_verify":
        from folio.deliverables import drafts

        row_id = str(body.get("row_id") or "").strip()
        stage = str(body.get("stage") or "").strip()
        note = str(body.get("note") or "").strip()[:240]
        if not row_id:
            raise ValueError("缺少争点行编号")
        if stage not in ("source_verified", "adopted", "clear"):
            raise ValueError("不支持的核验层级操作")
        state = actions_state if actions_state is not None else load_actions(case_dir)
        rv_map = state.setdefault("row_verifications", {})
        now = datetime.now().isoformat(timespec="seconds")
        if stage == "clear":
            rv_map.pop(row_id, None)
            state.setdefault("history", []).append(dict(op="row_verify", row_id=row_id, stage="clear", at=now, actor="律师"))
            if case_dir:
                save_actions(case_dir, state)
            return build_coverage_ledger(case, case_dir=case_dir, actions_state=state)
        tbl = drafts.build_issue_table(case, case_dir=case_dir)
        target_row = next((r for r in tbl.get("rows") or [] if r.get("row_id") == row_id), None)
        if not target_row:
            raise ValueError(f"未找到争点行: {row_id}")
        if stage in ("source_verified", "adopted") and target_row.get("status") == "pending_dedup":
            raise ValueError("疑似重复凭证尚未完成归并裁决，不能跳过直接核定")
        if stage == "adopted" and target_row.get("status") == "pending_allocation":
            raise ValueError("款项尚未完成跨合同归属分配，不能直接标记为律师采信")
        if stage == "adopted" and target_row.get("fact_kind") == "stmt_only":
            raise ValueError("单方陈述仅支持标记「已核对原文」，严禁直接升级为客观「律师采信」")
        if stage == "adopted" and target_row.get("fact_kind") == "est":
            raise ValueError("试算推定值（est）须结合依据单独核定，不支持直接标为客观采信")
        if stage == "adopted" and not target_row.get("source_verified"):
            raise ValueError("请先核对原文并标记「已核对原文」，再升级为「律师采信」")
        rec = dict(
            row_id=row_id,
            stage=stage,
            content_rev=target_row.get("verification_rev") or "",
            source_scope=[
                dict(doc=sr.get("doc", ""), page=int(sr.get("page") or 0), sids=list(sr.get("sids") or []))
                for sr in (target_row.get("support_refs") or [])
            ],
            note=note,
            at=now,
            actor="律师",
        )
        rv_map[row_id] = rec
        state.setdefault("history", []).append(dict(op="row_verify", **rec))
        if case_dir:
            save_actions(case_dir, state)
        return build_coverage_ledger(case, case_dir=case_dir, actions_state=state)
    if body.get("op") == "reassign_issue":
        from folio.deliverables import drafts

        row_id = str(body.get("row_id") or "").strip()
        action = str(body.get("action") or "set").strip()
        target_issue_id = str(body.get("issue_id") or "").strip()
        raw_refs = body.get("ref_issue_ids")
        if not row_id:
            raise ValueError("缺少争点行编号")
        state = actions_state if actions_state is not None else load_actions(case_dir)
        overrides = state.setdefault("issue_overrides", {})
        tbl = drafts.build_issue_table(case, case_dir=case_dir)
        target_row = next((r for r in tbl.get("rows") or [] if r.get("row_id") == row_id), None)
        if not target_row:
            raise ValueError(f"未找到争点行: {row_id}")
        anchor_key = target_row.get("source_anchor_key") or row_id
        source_rev = target_row.get("source_text_rev") or target_row.get("verification_rev") or ""
        now = datetime.now().isoformat(timespec="seconds")
        if action == "revert" or not target_issue_id:
            overrides.pop(anchor_key, None)
            state.setdefault("history", []).append(
                dict(op="reassign_issue", action="revert", row_id=row_id, anchor_key=anchor_key, at=now, actor="律师")
            )
            if case_dir:
                save_actions(case_dir, state)
            return build_coverage_ledger(case, case_dir=case_dir, actions_state=state)
        valid_ids = {g["issue_id"] for g in tbl.get("issues") or []}
        if target_issue_id not in valid_ids:
            raise ValueError(f"目标争点不在当前目录中: {target_issue_id}")
        clean_refs = []
        if isinstance(raw_refs, list):
            for rx in raw_refs:
                rxs = str(rx or "").strip()
                if rxs and rxs != target_issue_id and rxs in valid_ids and rxs not in clean_refs:
                    clean_refs.append(rxs)
        rec = dict(
            anchor_key=anchor_key,
            row_id=row_id,
            issue_id=target_issue_id,
            ref_issue_ids=clean_refs,
            source_rev=source_rev,
            at=now,
            actor="律师",
        )
        overrides[anchor_key] = rec
        state.setdefault("history", []).append(dict(op="reassign_issue", action="set", **rec))
        if case_dir:
            save_actions(case_dir, state)
        return build_coverage_ledger(case, case_dir=case_dir, actions_state=state)
    if body.get("op") == "issue_slot_na":
        issue_id = str(body.get("issue_id") or "").strip()
        is_na = bool(body.get("na", True))
        reason = str(body.get("reason") or "").strip()[:240]
        if not issue_id:
            raise ValueError("缺少争点编号")
        if is_na and not reason:
            raise ValueError("标为不适用须填写简要理由")
        state = actions_state if actions_state is not None else load_actions(case_dir)
        na_map = state.setdefault("issue_slot_na", {})
        now = datetime.now().isoformat(timespec="seconds")
        if not is_na:
            na_map.pop(issue_id, None)
        else:
            na_map[issue_id] = dict(issue_id=issue_id, na=True, reason=reason, at=now, actor="律师")
        state.setdefault("history", []).append(
            dict(op="issue_slot_na", issue_id=issue_id, na=is_na, reason=reason, at=now, actor="律师")
        )
        if case_dir:
            save_actions(case_dir, state)
        return build_coverage_ledger(case, case_dir=case_dir, actions_state=state)
    if body.get("op") == "counter_check":
        from folio.deliverables import drafts

        row_id = str(body.get("row_id") or "").strip()
        if not row_id:
            raise ValueError("缺少争点行编号")
        status = str(body.get("status") or "checked_none").strip()
        note = str(body.get("note") or "").strip()[:300]
        actor = str(body.get("actor") or "律师").strip()[:40] or "律师"
        if status not in ("checked_none", "checked_qualified", "unchecked"):
            raise ValueError("不支持的反证核查状态")
        if status == "checked_qualified" and not note:
            raise ValueError("标为「已核查，有限定」须填写内部限定说明")
        state = actions_state if actions_state is not None else load_actions(case_dir)
        now = datetime.now().isoformat(timespec="seconds")
        cc = state.setdefault("counter_checks", {})
        if status == "unchecked":
            cc.pop(row_id, None)
        else:
            tbl = drafts.build_issue_table(case, case_dir=case_dir)
            target_row = next((r for r in tbl.get("rows") or [] if r.get("row_id") == row_id), None)
            cc[row_id] = dict(
                row_id=row_id,
                status=status,
                note=note if status == "checked_qualified" else "",
                content_rev=(target_row or {}).get("verification_rev") or "",
                anchor_key=(target_row or {}).get("source_anchor_key") or "",
                actor=actor,
                at=now,
            )
        state.setdefault("history", []).append(
            dict(op="counter_check", row_id=row_id, status=status, note=note, actor=actor, at=now)
        )
        if case_dir:
            save_actions(case_dir, state)
        return build_coverage_ledger(case, case_dir=case_dir, actions_state=state)
    key = str(body.get("key") or "").strip()
    action = str(body.get("action") or "").strip()
    reason = str(body.get("reason") or "").strip()[:240]
    issue_id = str(body.get("issue_id") or "").strip()[:64]
    if not key:
        raise ValueError("缺少异常项 key")
    if action not in VALID_ACTIONS:
        raise ValueError(f"不支持的异常处置动作: {action}")
    if action == "confirm_irrelevant" and not reason:
        raise ValueError("确认无关必须填写简要理由（防误销账）")

    state = actions_state if actions_state is not None else load_actions(case_dir)
    ledger = build_coverage_ledger(case, case_dir=case_dir, actions_state=state)
    target = next((x for x in ledger["exceptions"] + ledger["resolved"] if x["key"] == key), None)
    if not target:
        raise ValueError(f"未找到异常项: {key}")

    if action == "link_issue":
        from folio.deliverables import drafts
        tbl = drafts.build_issue_table(case, case_dir=case_dir)
        if not issue_id or issue_id not in {g["issue_id"] for g in tbl["issues"]}:
            raise ValueError("请选择本案已有的争点")
        now = datetime.now().isoformat(timespec="seconds")
        link_rec = dict(
            key=key,
            kind=target.get("kind") or "",
            sid=target.get("sid") or "",
            issue_id=issue_id,
            reason=reason or f"已关联争点 {issue_id}",
            at=now,
        )
        if target.get("src"):
            link_rec["src"] = list(target["src"])
        state.setdefault("issue_links", {})[key] = link_rec
        state.setdefault("history", []).append(dict(action="link_issue", **link_rec))
        if case_dir:
            save_actions(case_dir, state)
        return build_coverage_ledger(case, case_dir=case_dir, actions_state=state)
    if action == "ocr_reviewed" and target["kind"] not in {"ocr_divergence", "ocr_low_confidence", "ocr_blind_region"}:
        raise ValueError("仅识别差异、模糊字迹或盲区可标记已核原图")
    if body.get("expected_rev") and str(body.get("expected_rev")) != str(target["content_rev"]):
        raise ValueError("该异常对应的原文已变动，请刷新后再核对")
    now = datetime.now().isoformat(timespec="seconds")
    record = dict(
        key=key,
        kind=target.get("kind") or "",
        sid=target.get("sid") or "",
        action=action,
        reviewed_rev=target["content_rev"],
        reason=reason,
        issue_id=issue_id or target.get("linked_issue_id") or "",
        at=now,
    )
    if target.get("src"):
        record["src"] = list(target["src"])
    state.setdefault("actions", {})[key] = record
    state.setdefault("history", []).append(record)
    if case_dir:
        save_actions(case_dir, state)
    return build_coverage_ledger(case, case_dir=case_dir, actions_state=state)
