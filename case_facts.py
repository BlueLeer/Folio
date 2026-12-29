"""模式 A 核心引擎：全案由通用事实表（facts → recs）+ 行号 ln / 原图 OCR 坐标验真 + 定点 redo + 增量更新。

核心边界（吸收 NLV V8 + GPT 架构评审守卫）：
1. 全案由通用（零案由业务正则），同一事实下多材料记载并列挂载，自动检出日期/金额/口径/算式冲突。
2. 支持行号 ln（同页单行或连续/补充行号 ln_end / qx_ln）与旧版逐字引语 q 双模式：
   - 提供 ln 时严格按该行号绑定 OCR 原文、页码与原图归一化坐标（sids + regions），绝不回退全文乱指；
   - 仅提供 ln 未写 q 时，由本地自动回填原句作为展示引语；
   - 金额采用严格数字边界匹配（防 100 误中 1000），日期 raw 与规范化日期 s 一致性校验，算式捕获 SyntaxError。
3. 局部退回重问（redo）：仅签发被拒收条目的修复票据，merge_redo_patch 只补入对应项，绝不改动已通过的事实。
4. 补传新材料增量更新（merge_incremental）：按文档实际已读页数与截断状态记录覆盖进度（covered_pages），
   旧事实编号永不回收（next_fact_num 单调递增），合并后自动重算 stmt_only、stats 与 conflicts。
"""

import ast
import copy
import operator
import re
from datetime import date

SCHEMA_VERSION = "case-facts/1"
EVENT_TYPES = {
    "comm": "沟通往来",
    "meeting": "会议会谈",
    "agree": "协议约定",
    "pay": "款项往来",
    "perf": "履行履职",
    "notice": "通知催告",
    "decision": "决定审批",
    "filing": "诉讼仲裁",
    "other": "其他事实",
}
FACT_STATES = {"occ": "已发生", "agr": "约定", "est": "推定"}
PRECISIONS = ("day", "month", "range", "approx", "arange", "none")
LOADED_WORDS = re.compile(
    r"违约|恶意|拒不|故意|非法|欺诈|虚假|抵赖|狡辩|无理|已证实|构成工伤|必然|确系|违法解除|合法解除"
)
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?$")
RAW_YMD_RE = re.compile(r"(?:(19|20)(\d{2}))?[^\d]{0,2}(\d{1,2})[月./-](\d{1,2})日?")


def _norm(s):
    if not s:
        return ""
    trans = str.maketrans(
        {
            "，": ",",
            "。": ".",
            "：": ":",
            "；": ";",
            "（": "(",
            "）": ")",
            "“": '"',
            "”": '"',
            "‘": "'",
            "’": "'",
            "！": "!",
            "？": "?",
            "－": "-",
            "—": "-",
            "–": "-",
            "￥": "¥",
        }
    )
    return re.sub(r"\s+", "", str(s).translate(trans)).lower()


def _valid_iso_date(s):
    if not isinstance(s, str) or not ISO_DATE_RE.match(s):
        return False
    try:
        if len(s) == 7:
            date(int(s[:4]), int(s[5:7]), 1)
        else:
            date(int(s[:4]), int(s[5:7]), int(s[8:10]))
        return True
    except ValueError:
        return False


def _raw_consistent_with_iso(raw, iso_s):
    """校验原文日期 raw 中的年月日数字与模型给出的规范日期 s 不矛盾（防止 raw=3月1日 却写 s=2025-09-09）。"""
    if not raw or not iso_s or not _valid_iso_date(iso_s):
        return True
    m = RAW_YMD_RE.search(str(raw))
    if not m:
        return True
    y_hi, y_lo, mo, dy = m.groups()
    iso_y = int(iso_s[:4])
    iso_m = int(iso_s[5:7])
    iso_d = int(iso_s[8:10]) if len(iso_s) >= 10 else None
    if y_hi and y_lo and int(y_hi + y_lo) != iso_y:
        return False
    if int(mo) != iso_m:
        return False
    if iso_d is not None and int(dy) != iso_d:
        return False
    return True


def _amount_in_text_strict(amt_val, text):
    """严格数字边界校验金额是否真实存在于目标文本中（防止 100 误匹配 1000 或 100.5）。"""
    if not text:
        return False
    compact = re.sub(r"[,，\s]", "", str(text))
    if abs(amt_val - round(amt_val)) < 1e-6:
        core = str(int(round(amt_val)))
        pat = rf"(?<!\d){re.escape(core)}(?:\.0{{1,2}})?(?!\d|\.\d)"
    else:
        core_2 = f"{amt_val:.2f}"
        core_trim = core_2.rstrip("0").rstrip(".")
        pat = rf"(?<!\d)(?:{re.escape(core_2)}|{re.escape(core_trim)})(?!\d)"
    return bool(re.search(pat, compact))


def _safe_eval_expr(expr):
    """严格白名单 AST 算术求值（捕获 SyntaxError，绝不使用 eval）。"""
    cleaned = re.sub(r"[,\s，]", "", str(expr or ""))
    if not cleaned or not re.fullmatch(r"[0-9.+\-*/()]+", cleaned):
        raise ValueError("算式仅允许数字与四则运算符")
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError as e:
        raise ValueError("算式语法不合法") from e
    ops = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.UAdd: operator.pos,
        ast.USub: operator.neg,
    }

    def _walk(node):
        if isinstance(node, ast.Expression):
            return _walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and type(node.op) in ops:
            return ops[type(node.op)](_walk(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            right = _walk(node.right)
            if isinstance(node.op, ast.Div) and abs(right) < 1e-12:
                raise ValueError("除数不能为零")
            return ops[type(node.op)](_walk(node.left), right)
        raise ValueError("算式包含不支持的语法")

    return _walk(tree)


def build_line_index(doc):
    """为单份材料构建确定性 1-based 行号索引（按页序与 span 顺序，与 export_ocr_packet 严格一致）。"""
    rows = {}
    ln = 0
    total_pages = max(1, int(doc.get("pages") or 1))
    for pg in range(total_pages):
        for s in doc.get("spans") or []:
            if s.get("page", 0) != pg:
                continue
            txt = (s.get("text") or "").strip()
            if not txt:
                continue
            ln += 1
            rows[ln] = dict(ln=ln, page=pg, sid=s["id"], box=s.get("box"), text=txt)
    return rows


def _find_item_for_sids(doc, pg, sids):
    sid_set = set(sids)
    for it in doc.get("items") or []:
        if it.get("page", 0) != pg:
            continue
        it_sids = set(it.get("sids") or ([it["sid"]] if it.get("sid") else []))
        if it_sids & sid_set:
            return it["id"]
    return ""


def locate_by_ln(doc, ln, *, ln_end=None, qx_ln=None, quote=""):
    """严格按行号 ln（及可选同页连续区间 ln_end / 补充行号 qx_ln）定位原文与原图坐标。

    不通过时直接返回 (None, reason)，绝不静默回退到全文模糊匹配！
    """
    index = build_line_index(doc)
    if not index:
        return None, "该材料无可用 OCR 行"
    if not isinstance(ln, int) or ln not in index:
        return None, f"行号 ln={ln} 越界（有效范围 1..{len(index)}）"

    chosen_lns = [ln]
    if ln_end is not None:
        if not isinstance(ln_end, int) or ln_end < ln or ln_end not in index:
            return None, f"结束行号 ln_end={ln_end} 非法（须 >= {ln} 且 <= {len(index)}）"
        if ln_end - ln > 12:
            return None, f"行号区间 {ln}..{ln_end} 超过 12 行上限"
        chosen_lns = list(range(ln, ln_end + 1))

    if qx_ln is not None:
        if not isinstance(qx_ln, list) or len(qx_ln) > 8:
            return None, "qx_ln 须为不超过 8 项的整数列表"
        for x in qx_ln:
            if not isinstance(x, int) or x not in index:
                return None, f"补充行号 qx_ln 含越界值 {x}（有效范围 1..{len(index)}）"
            if x not in chosen_lns:
                chosen_lns.append(x)

    chosen_lns.sort()
    rows = [index[k] for k in chosen_lns]
    pages = {r["page"] for r in rows}
    if len(pages) > 1:
        return None, f"行号 {chosen_lns} 跨越了不同页（{sorted(pages)}），首版只支持同页引用"

    pg = rows[0]["page"]
    verbatim = "".join(r["text"] for r in rows)
    # 若模型同时给了 q，必须校验 q 真实落在这几行中（防指鹿为马）
    if quote and _norm(quote):
        nq = _norm(quote).strip(".,;:!?\"'()")
        nv = _norm(verbatim)
        if len(nq) >= 3 and nq not in nv:
            return None, f"引语 q 与行号 {chosen_lns} 原文不匹配"

    sids = [r["sid"] for r in rows]
    regions = [r["box"] for r in rows if r.get("box")]
    return (
        dict(
            page=pg,
            lns=chosen_lns,
            sids=sids,
            regions=regions,
            item=_find_item_for_sids(doc, pg, sids),
            verbatim=verbatim,
        ),
        "",
    )


def _page_span_index(doc, page):
    spans = [s for s in (doc.get("spans") or []) if s.get("page", 0) == page and s.get("text")]
    buf = []
    owners = []
    pos = 0
    for s in spans:
        ns = _norm(s["text"])
        if not ns:
            continue
        buf.append(ns)
        owners.append((pos, pos + len(ns), s))
        pos += len(ns)
    return "".join(buf), owners


def locate_quote(doc, page, quote):
    """兼容旧版：按引语 q 在目标文档中逐字定位（仅在未传 ln 时启用）。"""
    nq = _norm(quote)
    if len(nq) < 2:
        return None
    total_pages = max(1, int(doc.get("pages") or 1))
    page_order = []
    if isinstance(page, int) and 0 <= page < total_pages:
        page_order.append(page)
    for pg in range(total_pages):
        if pg not in page_order:
            page_order.append(pg)

    for pg in page_order:
        joined, owners = _page_span_index(doc, pg)
        if not joined:
            continue
        idx = joined.find(nq)
        nq_use = nq
        if idx < 0:
            trimmed = nq.strip(".,;:!?\"'()")
            if len(trimmed) >= 4:
                idx = joined.find(trimmed)
                nq_use = trimmed
        if idx < 0:
            continue
        end = idx + len(nq_use)
        hit_spans = [s for a, b, s in owners if b > idx and a < end]
        if not hit_spans:
            continue
        sids = [s["id"] for s in hit_spans]
        regions = [s["box"] for s in hit_spans if s.get("box")]
        return dict(
            page=pg,
            lns=[],
            sids=sids,
            regions=regions,
            item=_find_item_for_sids(doc, pg, sids),
            verbatim="".join(s["text"] for s in hit_spans),
        )
    return None


def _resolve_entry_loc(doc, entry):
    """统一入口：传了 ln 则严格走 ln 定位（失败不回退 q）；未传 ln 才走旧版 q 定位。"""
    quote = str(entry.get("q") or "").strip()
    if entry.get("ln") is not None:
        return locate_by_ln(
            doc,
            entry.get("ln"),
            ln_end=entry.get("ln_end"),
            qx_ln=entry.get("qx_ln"),
            quote=quote,
        )
    pg_hint = entry.get("page") if isinstance(entry.get("page"), int) else 0
    hit = locate_quote(doc, pg_hint, quote)
    if not hit:
        return None, "引语无法在 OCR 原文中逐字回查"
    return hit, ""


def _has_loaded_word(title):
    bare = re.sub(r"「[^」]*」|“[^”]*”", "", title or "")
    return bool(LOADED_WORDS.search(bare))


def _raw_date_in_text(raw, quote, doc_text):
    if not raw:
        return True
    nr = _norm(raw)
    if not nr:
        return True
    if nr in _norm(quote) or nr in _norm(doc_text):
        return True
    parts = [p for p in re.split(r"至|到|-|~|—", str(raw)) if re.search(r"\d|[一二三四五六七八九十]", p)]
    if len(parts) >= 2:
        nd = _norm(doc_text)
        return all(_norm(p) in nd for p in parts)
    return False


def _validate_single_rec(doc, doc_full_text, rr, fid, warnings):
    """校验单条记载 rec，返回 (grounded_rec, reject_reason)。"""
    loc_hit, loc_err = _resolve_entry_loc(doc, rr)
    if not loc_hit:
        return None, loc_err

    did = doc["id"]
    display_q = str(rr.get("q") or "").strip() or loc_hit["verbatim"]
    # 校验日期：优先在命中行原文内查 raw（避免跨页拼假日期），退而查同页/同文档；且校验 raw 与 s 一致
    page_text = "\n".join(s.get("text", "") for s in (doc.get("spans") or []) if s.get("page", 0) == loc_hit["page"])
    raw_date = str(rr.get("raw") or "").strip()
    s_date = str(rr.get("s") or "").strip()
    e_date = str(rr.get("e") or "").strip()
    prec = str(rr.get("p") or ("day" if s_date else "none")).strip()

    if raw_date and not _raw_date_in_text(raw_date, loc_hit["verbatim"], page_text):
        warnings.append(f"{fid} ({did}): 日期原文“{raw_date}”未出现在第{loc_hit['page']+1}页原文中，已清空推算日期")
        raw_date, s_date, e_date, prec = "", "", "", "none"
    else:
        if prec not in PRECISIONS:
            prec = "day" if _valid_iso_date(s_date) else "none"
        if s_date and not _valid_iso_date(s_date):
            warnings.append(f"{fid} ({did}): 日期 {s_date} 格式非法，已清空")
            s_date, prec = "", "none"
        elif raw_date and s_date and not _raw_consistent_with_iso(raw_date, s_date):
            warnings.append(f"{fid} ({did}): 规范日期 {s_date} 与原文日期“{raw_date}”不一致，已清空")
            s_date, prec = "", "none"
        if e_date and not _valid_iso_date(e_date):
            e_date = ""

    # 严格边界校验金额：必须出现在命中行（或同页原文）中，防 100 误中 1000
    amt = None
    if rr.get("amt") is not None and str(rr.get("amt")).strip() != "":
        try:
            amt_val = float(str(rr["amt"]).replace(",", "").replace("，", "").strip())
            if _amount_in_text_strict(amt_val, loc_hit["verbatim"]) or _amount_in_text_strict(amt_val, page_text):
                amt = round(amt_val, 2)
            else:
                warnings.append(f"{fid} ({did}): 金额 {rr['amt']} 未在第{loc_hit['page']+1}页原文中精确出现，已剔除")
        except ValueError:
            warnings.append(f"{fid} ({did}): 金额 {rr['amt']} 非法，已剔除")

    is_stmt = rr.get("stmt")
    if is_stmt is None:
        is_stmt = doc.get("profile") == "chat"

    return (
        dict(
            d=did,
            doc_title=doc.get("title", did),
            page=loc_hit["page"],
            lns=loc_hit["lns"],
            item=loc_hit["item"],
            sids=loc_hit["sids"],
            regions=loc_hit["regions"],
            loc=str(rr.get("loc") or f"第{loc_hit['page'] + 1}页").strip()[:30],
            q=display_q,
            raw=raw_date,
            s=s_date,
            e=e_date,
            p=prec,
            amt=amt,
            nature=str(rr.get("nature") or "").strip()[:30],
            stmt=bool(is_stmt),
            loose=bool(rr.get("loose")),
        ),
        "",
    )


def _next_fact_number(facts):
    mx = 0
    for f in facts:
        m = re.search(r"(\d+)$", str(f.get("id") or ""))
        if m:
            mx = max(mx, int(m.group(1)))
    return max(mx + 1, len(facts) + 1)


def _build_covered_pages(case, doc_ids=None, truncated_docs=None):
    """按实际已读页数与 span 数记录覆盖进度（GPT 守卫：防长文档截断或并入新页被永久跳过）。"""
    truncated_docs = set(truncated_docs or ())
    cov = {}
    for d in case.get("docs", []):
        if doc_ids is not None and d["id"] not in doc_ids:
            continue
        cov[d["id"]] = dict(
            pages=int(d.get("pages") or 1),
            span_count=len(d.get("spans") or []),
            truncated=d["id"] in truncated_docs,
        )
    return cov


def verify_and_ground(case, raw_payload, *, engine="agent", covered_docs=None, truncated_docs=None):
    """对任意大脑提交的通用 facts JSON 执行本地硬核验、坐标绑定与结构化 redo 票据签发。"""
    if not isinstance(raw_payload, dict):
        raise ValueError("事实数据必须是 JSON 对象")

    docs_by_id = {d["id"]: d for d in case.get("docs", [])}
    doc_full_text = {d["id"]: "\n".join(d.get("text") or []) for d in case.get("docs", [])}
    line_counts = {d["id"]: len(build_line_index(d)) for d in case.get("docs", [])}
    errors = []
    warnings = []
    redo = []

    def add_redo(
        target_type,
        d_id,
        reason,
        raw_entry,
        *,
        fact_id="",
        fact_title="",
        fact_state="",
        fact_type="",
        fact_key=True,
        rec_idx=0,
    ):
        redo.append(
            dict(
                redo_id=f"R{len(redo) + 1:02d}",
                target_type=target_type,
                fact_id=fact_id,
                fact_title=fact_title,
                fact_state=fact_state,
                fact_type=fact_type,
                fact_key=fact_key,
                rec_idx=rec_idx,
                d=d_id,
                reason=reason,
                valid_ln_max=line_counts.get(d_id, 0),
                raw_entry=raw_entry,
            )
        )

    parties = []
    for p in raw_payload.get("parties") or []:
        if isinstance(p, dict) and str(p.get("name") or "").strip():
            parties.append(dict(name=str(p["name"]).strip()[:60], role=str(p.get("role") or "相关方").strip()[:30]))

    grounded_facts = []
    seen_fids = set()
    total_recs = 0
    rejected_recs = 0

    for idx, rf in enumerate(raw_payload.get("facts") or [], 1):
        if not isinstance(rf, dict):
            continue
        fid = str(rf.get("id") or f"F{idx:02d}").strip()
        if fid in seen_fids:
            fid = f"F{idx:02d}"
        seen_fids.add(fid)

        title = str(rf.get("title") or "").strip()
        if not title:
            errors.append(f"{fid}: 缺少事实标题，已跳过")
            continue
        if _has_loaded_word(title):
            warnings.append(f"{fid}: 标题“{title}”含评价性措辞，已自动加待核前缀")
            title = "待核：" + re.sub(LOADED_WORDS, "", title).strip("：: ")[:22]
        title = title[:36]

        ftype = str(rf.get("t") or "other").strip()
        if ftype not in EVENT_TYPES:
            ftype = "other"
        state = str(rf.get("state") or "occ").strip()
        if state not in FACT_STATES:
            state = "occ"

        recs_out = []
        for r_idx, rr in enumerate(rf.get("recs") or [], 1):
            if not isinstance(rr, dict):
                continue
            total_recs += 1
            did = str(rr.get("d") or "").strip()
            doc = docs_by_id.get(did)
            if not doc:
                rejected_recs += 1
                msg = f"材料编号 {did} 不存在"
                errors.append(f"{fid} 记载#{r_idx}: {msg}，已拒收")
                add_redo(
                    "rec",
                    did,
                    msg,
                    rr,
                    fact_id=fid,
                    fact_title=title,
                    fact_state=state,
                    fact_type=ftype,
                    fact_key=bool(rf.get("key")),
                    rec_idx=r_idx,
                )
                continue
            rec, rej = _validate_single_rec(doc, doc_full_text[did], rr, fid, warnings)
            if not rec:
                rejected_recs += 1
                errors.append(f"{fid} 记载#{r_idx} ({did}): {rej}，已拒收")
                add_redo(
                    "rec",
                    did,
                    rej,
                    rr,
                    fact_id=fid,
                    fact_title=title,
                    fact_state=state,
                    fact_type=ftype,
                    fact_key=bool(rf.get("key")),
                    rec_idx=r_idx,
                )
                continue
            recs_out.append(rec)

        if not recs_out:
            errors.append(f"{fid}（{title}）: 无任何通过 OCR 回查的记载，整条事实已拒收")
            continue

        grounded_facts.append(
            dict(
                id=fid,
                t=ftype,
                type_label=EVENT_TYPES[ftype],
                title=title,
                state=state,
                state_label=FACT_STATES[state],
                key=bool(rf.get("key")),
                stmt_only=all(r["stmt"] for r in recs_out),
                recs=recs_out,
            )
        )

    valid_fids = {f["id"] for f in grounded_facts}

    threads = []
    for t_idx, th in enumerate(raw_payload.get("threads") or [], 1):
        if not isinstance(th, dict):
            continue
        fids = [str(x) for x in (th.get("facts") or []) if str(x) in valid_fids]
        if fids:
            threads.append(dict(id=str(th.get("id") or f"T{t_idx}"), title=str(th.get("title") or f"线索 {t_idx}").strip()[:40], facts=fids))

    claims = []
    for cl in raw_payload.get("claims") or []:
        if not isinstance(cl, dict):
            continue
        did = str(cl.get("d") or "").strip()
        doc = docs_by_id.get(did)
        if not doc:
            add_redo("claim", did, f"材料编号 {did} 不存在", cl)
            continue
        loc_hit, err = _resolve_entry_loc(doc, cl)
        if not loc_hit:
            add_redo("claim", did, err, cl)
            continue
        claims.append(
            dict(
                who=str(cl.get("who") or "当事人").strip()[:30],
                title=str(cl.get("title") or "").strip()[:50],
                d=did,
                doc_title=doc.get("title", did),
                page=loc_hit["page"],
                lns=loc_hit["lns"],
                item=loc_hit["item"],
                sids=loc_hit["sids"],
                regions=loc_hit["regions"],
                q=str(cl.get("q") or "").strip() or loc_hit["verbatim"],
            )
        )

    attentions = []
    for att in raw_payload.get("attention") or []:
        if not isinstance(att, dict):
            continue
        did = str(att.get("d") or "").strip()
        doc = docs_by_id.get(did)
        if not doc:
            add_redo("attention", did, f"材料编号 {did} 不存在", att)
            continue
        loc_hit, err = _resolve_entry_loc(doc, att)
        if not loc_hit:
            add_redo("attention", did, err, att)
            continue
        attentions.append(
            dict(
                title=str(att.get("title") or "待核事项").strip()[:40],
                why=str(att.get("why") or "").strip()[:160],
                d=did,
                doc_title=doc.get("title", did),
                page=loc_hit["page"],
                lns=loc_hit["lns"],
                item=loc_hit["item"],
                sids=loc_hit["sids"],
                regions=loc_hit["regions"],
                q=str(att.get("q") or "").strip() or loc_hit["verbatim"],
            )
        )

    arith_mismatches = []
    for chk in raw_payload.get("checks") or []:
        if not isinstance(chk, dict):
            continue
        did = str(chk.get("d") or "").strip()
        doc = docs_by_id.get(did)
        if not doc:
            continue
        try:
            computed = _safe_eval_expr(chk.get("expr"))
            expected = float(str(chk.get("equals")).replace(",", "").replace("，", "").strip())
            tol = float(chk.get("tol") or 0.01)
        except (ValueError, TypeError) as e:
            warnings.append(f"算式核对({did})跳过：{e}")
            continue
        if abs(computed - expected) > tol:
            loc_hit, _ = _resolve_entry_loc(doc, chk)
            if loc_hit:
                arith_mismatches.append(
                    dict(
                        title=str(chk.get("title") or "算式核对不一致").strip()[:40],
                        expr=str(chk.get("expr")),
                        computed=round(computed, 2),
                        expected=round(expected, 2),
                        diff=round(computed - expected, 2),
                        d=did,
                        doc_title=doc.get("title", did),
                        page=loc_hit["page"],
                        lns=loc_hit["lns"],
                        item=loc_hit["item"],
                        sids=loc_hit["sids"],
                        regions=loc_hit["regions"],
                        q=str(chk.get("q") or "").strip() or loc_hit["verbatim"],
                    )
                )

    conflicts = detect_conflicts(grounded_facts, arith_mismatches)
    cov_map = _build_covered_pages(case, doc_ids=covered_docs, truncated_docs=truncated_docs)

    bundle = dict(
        schema=SCHEMA_VERSION,
        engine=engine,
        cause=str(raw_payload.get("cause") or "").strip()[:40],
        summary=str(raw_payload.get("summary") or "").strip()[:240],
        parties=parties,
        threads=threads,
        facts=grounded_facts,
        claims=claims,
        relations=[
            r for r in (raw_payload.get("relations") or []) if isinstance(r, list) and len(r) >= 3 and r[0] in valid_fids and r[1] in valid_fids
        ],
        attention=attentions,
        arith_mismatches=arith_mismatches,
        conflicts=conflicts,
        covered_pages=cov_map,
        next_fact_num=_next_fact_number(grounded_facts),
        stats=dict(
            facts_accepted=len(grounded_facts),
            recs_total=total_recs,
            recs_rejected=rejected_recs,
            conflicts_found=len(conflicts),
            attentions_accepted=len(attentions),
            redo_pending=len(redo),
        ),
    )
    report = dict(errors=errors, warnings=warnings, redo=redo, stats=bundle["stats"])
    return bundle, report


def _refresh_bundle_derived(bundle):
    for f in bundle["facts"]:
        f["stmt_only"] = all(r.get("stmt") for r in (f.get("recs") or []))
    bundle["conflicts"] = detect_conflicts(bundle["facts"], bundle.get("arith_mismatches") or [])
    bundle["next_fact_num"] = max(int(bundle.get("next_fact_num") or 1), _next_fact_number(bundle["facts"]))
    bundle["stats"] = dict(
        facts_accepted=len(bundle["facts"]),
        recs_total=sum(len(f.get("recs") or []) for f in bundle["facts"]),
        recs_rejected=bundle.get("stats", {}).get("recs_rejected", 0),
        conflicts_found=len(bundle["conflicts"]),
        attentions_accepted=len(bundle.get("attention") or []),
        redo_pending=bundle.get("stats", {}).get("redo_pending", 0),
    )
    return bundle


def merge_redo_patch(case, base_bundle, patch_raw, redo_tickets):
    """局部退回重问合并：只允许补入已签发 redo_tickets 对应的条目，绝不篡改已通过的事实与记载。"""
    if not isinstance(patch_raw, dict) or not redo_tickets:
        return copy.deepcopy(base_bundle), dict(fixed=0, still_failed=len(redo_tickets), warnings=[])

    merged = copy.deepcopy(base_bundle)
    docs_by_id = {d["id"]: d for d in case.get("docs", [])}
    doc_full_text = {d["id"]: "\n".join(d.get("text") or []) for d in case.get("docs", [])}
    tickets_by_id = {t["redo_id"]: t for t in redo_tickets}
    facts_by_id = {f["id"]: f for f in merged["facts"]}
    warnings = []
    fixed_ids = set()

    for item in patch_raw.get("fixes") or []:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("redo_id") or "").strip()
        ticket = tickets_by_id.get(rid)
        if not ticket or rid in fixed_ids:
            continue
        entry = item.get("entry") if isinstance(item.get("entry"), dict) else item
        did = str(entry.get("d") or ticket.get("d") or "").strip()
        doc = docs_by_id.get(did)
        if not doc:
            continue

        if ticket["target_type"] == "rec":
            fid = ticket["fact_id"]
            rec, rej = _validate_single_rec(doc, doc_full_text[did], entry, fid, warnings)
            if not rec:
                continue
            if fid in facts_by_id:
                existing_sigs = {(r["d"], r["page"], tuple(r.get("sids") or [])) for r in facts_by_id[fid]["recs"]}
                sig = (rec["d"], rec["page"], tuple(rec.get("sids") or []))
                if sig not in existing_sigs:
                    facts_by_id[fid]["recs"].append(rec)
            else:
                # 整条事实首轮因仅有 1 条坏记载被拒收时，按原票据保留原 state (occ/agr/est)、类型与标题补建
                st = str(ticket.get("fact_state") or "occ").strip()
                if st not in FACT_STATES:
                    st = "occ"
                ft = str(ticket.get("fact_type") or "other").strip()
                if ft not in EVENT_TYPES:
                    ft = "other"
                new_f = dict(
                    id=fid,
                    t=ft,
                    type_label=EVENT_TYPES[ft],
                    title=ticket.get("fact_title") or fid,
                    state=st,
                    state_label=FACT_STATES[st],
                    key=bool(ticket.get("fact_key", True)),
                    stmt_only=rec["stmt"],
                    recs=[rec],
                )
                merged["facts"].append(new_f)
                facts_by_id[fid] = new_f
            fixed_ids.add(rid)
        elif ticket["target_type"] == "claim":
            loc_hit, err = _resolve_entry_loc(doc, entry)
            if loc_hit:
                merged["claims"].append(
                    dict(
                        who=str(entry.get("who") or "当事人").strip()[:30],
                        title=str(entry.get("title") or "").strip()[:50],
                        d=did,
                        doc_title=doc.get("title", did),
                        page=loc_hit["page"],
                        lns=loc_hit["lns"],
                        item=loc_hit["item"],
                        sids=loc_hit["sids"],
                        regions=loc_hit["regions"],
                        q=str(entry.get("q") or "").strip() or loc_hit["verbatim"],
                    )
                )
                fixed_ids.add(rid)
        elif ticket["target_type"] == "attention":
            loc_hit, err = _resolve_entry_loc(doc, entry)
            if loc_hit:
                merged["attention"].append(
                    dict(
                        title=str(entry.get("title") or "待核事项").strip()[:40],
                        why=str(entry.get("why") or "").strip()[:160],
                        d=did,
                        doc_title=doc.get("title", did),
                        page=loc_hit["page"],
                        lns=loc_hit["lns"],
                        item=loc_hit["item"],
                        sids=loc_hit["sids"],
                        regions=loc_hit["regions"],
                        q=str(entry.get("q") or "").strip() or loc_hit["verbatim"],
                    )
                )
                fixed_ids.add(rid)

    remaining = len(redo_tickets) - len(fixed_ids)
    merged["stats"]["redo_pending"] = remaining
    merged["stats"]["recs_rejected"] = max(0, merged["stats"].get("recs_rejected", 0) - len(fixed_ids))
    _refresh_bundle_derived(merged)
    return merged, dict(fixed=len(fixed_ids), still_failed=remaining, warnings=warnings)


def uncovered_doc_ids(case, bundle):
    """返回尚未被 bundle 完整覆盖的材料 ID（含新增材料、上次被截断材料、或后来并入新页/改过 OCR 的材料）。"""
    cov = (bundle or {}).get("covered_pages") or {}
    out = []
    for d in case.get("docs", []):
        rec = cov.get(d["id"])
        if not rec:
            out.append(d["id"])
            continue
        if rec.get("truncated"):
            out.append(d["id"])
            continue
        if int(d.get("pages") or 1) != int(rec.get("pages") or 0) or len(d.get("spans") or []) != int(rec.get("span_count") or 0):
            out.append(d["id"])
    return out


def merge_incremental(case, existing_bundle, delta_raw, *, allowed_docs=None):
    """补传新材料增量合并：旧事实标题/旧记载只增不删，新事实单调递增编号，去重且重放幂等。"""
    if not isinstance(delta_raw, dict):
        raise ValueError("增量数据必须是 JSON 对象")
    merged = copy.deepcopy(existing_bundle)
    docs_by_id = {d["id"]: d for d in case.get("docs", [])}
    doc_full_text = {d["id"]: "\n".join(d.get("text") or []) for d in case.get("docs", [])}
    allow = set(allowed_docs) if allowed_docs is not None else set(uncovered_doc_ids(case, merged))
    facts_by_id = {f["id"]: f for f in merged["facts"]}
    next_num = max(int(merged.get("next_fact_num") or 1), _next_fact_number(merged["facts"]))

    warnings = []
    added_recs = 0
    added_facts = 0
    id_remap = {}

    # 1) 往已有事实追加新记载（只允许来自 allow 集合的新材料，绝不改旧标题或删旧记载）
    for item in delta_raw.get("append_recs") or []:
        if not isinstance(item, dict):
            continue
        fid = str(item.get("fact_id") or "").strip()
        target_f = facts_by_id.get(fid)
        if not target_f:
            continue
        existing_sigs = {(r["d"], r["page"], tuple(r.get("sids") or [])) for r in target_f["recs"]}
        for rr in item.get("recs") or []:
            if not isinstance(rr, dict):
                continue
            did = str(rr.get("d") or "").strip()
            if did not in allow or did not in docs_by_id:
                continue
            rec, _ = _validate_single_rec(docs_by_id[did], doc_full_text[did], rr, fid, warnings)
            if not rec:
                continue
            sig = (rec["d"], rec["page"], tuple(rec.get("sids") or []))
            if sig not in existing_sigs:
                target_f["recs"].append(rec)
                existing_sigs.add(sig)
                added_recs += 1

    # 2) 新增事实（也兼容模型把新增写在 facts 数组里；强制单调递增分配新 ID，永不回收/撞号）
    existing_fact_sigs = {
        (f["title"], tuple(sorted((r["d"], r["page"], tuple(r.get("sids") or [])) for r in f["recs"])))
        for f in merged["facts"]
    }
    raw_new_facts = list(delta_raw.get("new_facts") or []) + list(delta_raw.get("facts") or [])
    for rf in raw_new_facts:
        if not isinstance(rf, dict):
            continue
        orig_fid = str(rf.get("id") or "").strip()
        # 如果模型把已有事实 ID 放进 facts 里，自动按追加记载处理而不覆盖旧标题
        if orig_fid and orig_fid in facts_by_id:
            target_f = facts_by_id[orig_fid]
            existing_sigs = {(r["d"], r["page"], tuple(r.get("sids") or [])) for r in target_f["recs"]}
            for rr in rf.get("recs") or []:
                if not isinstance(rr, dict):
                    continue
                did = str(rr.get("d") or "").strip()
                if did not in allow or did not in docs_by_id:
                    continue
                rec, _ = _validate_single_rec(docs_by_id[did], doc_full_text[did], rr, orig_fid, warnings)
                if rec:
                    sig = (rec["d"], rec["page"], tuple(rec.get("sids") or []))
                    if sig not in existing_sigs:
                        target_f["recs"].append(rec)
                        existing_sigs.add(sig)
                        added_recs += 1
            continue

        title = str(rf.get("title") or "").strip()
        if not title:
            continue
        if _has_loaded_word(title):
            title = "待核：" + re.sub(LOADED_WORDS, "", title).strip("：: ")[:22]
        title = title[:36]

        recs_out = []
        for rr in rf.get("recs") or []:
            if not isinstance(rr, dict):
                continue
            did = str(rr.get("d") or "").strip()
            if did not in allow or did not in docs_by_id:
                continue
            rec, _ = _validate_single_rec(docs_by_id[did], doc_full_text[did], rr, f"F{next_num:02d}", warnings)
            if rec:
                recs_out.append(rec)
        if not recs_out:
            continue
        fsig = (title, tuple(sorted((r["d"], r["page"], tuple(r.get("sids") or [])) for r in recs_out)))
        if fsig in existing_fact_sigs:
            continue
        existing_fact_sigs.add(fsig)

        new_fid = f"F{next_num:02d}"
        next_num += 1
        if orig_fid:
            id_remap[orig_fid] = new_fid
        ftype = str(rf.get("t") or "other").strip()
        if ftype not in EVENT_TYPES:
            ftype = "other"
        state = str(rf.get("state") or "occ").strip()
        if state not in FACT_STATES:
            state = "occ"
        new_f = dict(
            id=new_fid,
            t=ftype,
            type_label=EVENT_TYPES[ftype],
            title=title,
            state=state,
            state_label=FACT_STATES[state],
            key=bool(rf.get("key")),
            stmt_only=all(r["stmt"] for r in recs_out),
            recs=recs_out,
        )
        merged["facts"].append(new_f)
        facts_by_id[new_fid] = new_f
        added_facts += 1
        added_recs += len(recs_out)

    # 3) 同步新增 attention（去重）
    seen_att = {(a["d"], a["page"], tuple(a.get("sids") or [])) for a in merged.get("attention") or []}
    for att in delta_raw.get("attention") or []:
        if not isinstance(att, dict):
            continue
        did = str(att.get("d") or "").strip()
        if did not in allow or did not in docs_by_id:
            continue
        loc_hit, _ = _resolve_entry_loc(docs_by_id[did], att)
        if not loc_hit:
            continue
        sig = (did, loc_hit["page"], tuple(loc_hit["sids"]))
        if sig not in seen_att:
            seen_att.add(sig)
            merged.setdefault("attention", []).append(
                dict(
                    title=str(att.get("title") or "待核事项").strip()[:40],
                    why=str(att.get("why") or "").strip()[:160],
                    d=did,
                    doc_title=docs_by_id[did].get("title", did),
                    page=loc_hit["page"],
                    lns=loc_hit["lns"],
                    item=loc_hit["item"],
                    sids=loc_hit["sids"],
                    regions=loc_hit["regions"],
                    q=str(att.get("q") or "").strip() or loc_hit["verbatim"],
                )
            )

    # 4) 更新覆盖进度与派生指标
    cov = merged.setdefault("covered_pages", {})
    cov.update(_build_covered_pages(case, doc_ids=allow))
    merged["next_fact_num"] = next_num
    _refresh_bundle_derived(merged)
    return merged, dict(added_facts=added_facts, added_recs=added_recs, id_remap=id_remap, warnings=warnings)


def detect_conflicts(facts, arith_mismatches=()):
    """全案由通用的确定性冲突检测：只比较同一事实下多条记载的日期、金额与性质口径，及算式核对。"""
    out = []
    for f in facts:
        recs = f.get("recs") or []
        day_recs = [r for r in recs if r.get("p") == "day" and r.get("s") and not r.get("loose")]
        distinct_days = sorted({r["s"] for r in day_recs})
        if len(distinct_days) >= 2:
            out.append(
                dict(
                    id=f"CF-DATE-{f['id']}",
                    kind="date_conflict",
                    fact_id=f["id"],
                    topic=f"日期分歧待核 · {f['title']}",
                    text=(
                        f"关于“{f['title']}”，不同材料记载的日期不一致："
                        + "；".join(f"{r['d']}（{r['doc_title']}）记为 {r['s']}" for r in day_recs[:4])
                        + "。请对照原件核实。"
                    ),
                    targets=[
                        dict(doc=r["d"], item=r["item"], title=r["doc_title"], page=r["page"], sids=r["sids"], regions=r["regions"])
                        for r in day_recs[:4]
                    ],
                )
            )
        amt_recs = [r for r in recs if r.get("amt") is not None]
        distinct_amts = sorted({r["amt"] for r in amt_recs})
        distinct_natures = sorted({r["nature"] for r in amt_recs if r.get("nature")})
        if len(distinct_amts) >= 2 or len(distinct_natures) >= 2:
            desc_parts = []
            for r in amt_recs[:4]:
                nat = f"（{r['nature']}）" if r.get("nature") else ""
                desc_parts.append(f"{r['d']}（{r['doc_title']}）记为 {r['amt']:,.2f}{nat}")
            out.append(
                dict(
                    id=f"CF-AMT-{f['id']}",
                    kind="amount_conflict",
                    fact_id=f["id"],
                    topic=f"金额/口径差异待核 · {f['title']}",
                    text=f"关于“{f['title']}”，不同材料记载存在差异：" + "；".join(desc_parts) + "。各自文书性质与实际履行需另核。",
                    targets=[
                        dict(doc=r["d"], item=r["item"], title=r["doc_title"], page=r["page"], sids=r["sids"], regions=r["regions"])
                        for r in amt_recs[:4]
                    ],
                )
            )
    for idx, m in enumerate(arith_mismatches, 1):
        out.append(
            dict(
                id=f"CF-ARITH-{m['d']}-{idx}",
                kind="arith_mismatch",
                fact_id="",
                expr=m["expr"],
                expected=m["expected"],
                computed=m["computed"],
                topic=f"算式核对不一致 · {m['title']}",
                text=f"{m['d']} 载明结果 {m['expected']:,.2f}，按算式 {m['expr']} 实算为 {m['computed']:,.2f}（差额 {m['diff']:+,.2f}）。请复核原件计算过程。",
                targets=[
                    dict(doc=m["d"], item=m["item"], title=m["doc_title"], page=m["page"], sids=m["sids"], regions=m["regions"])
                ],
            )
        )
    return out


def rebind_case_facts(case):
    """在重新整理、拆并页或 OCR 修订后，按原件页 refs 与 span IDs 重新绑定 case_facts 坐标、item 并重算冲突。"""
    bundle = case.get("case_facts")
    if not isinstance(bundle, dict) or not bundle.get("facts"):
        return bundle
    # 建立 sid → (doc, page, box) 全局索引，支持拆页/并页后仍能精准找到原件 span
    sid_index = {}
    for d in case.get("docs", []):
        for s in d.get("spans") or []:
            sid_index[s["id"]] = (d, s.get("page", 0), s.get("box"))

    def _rebind_entry(entry):
        sids = list(entry.get("sids") or [])
        hits = [sid_index[sid] for sid in sids if sid in sid_index]
        if hits:
            d0, pg0, _ = hits[0]
            entry["d"] = d0["id"]
            entry["doc_title"] = d0.get("title", d0["id"])
            entry["page"] = pg0
            entry["regions"] = [b for _, _, b in hits if b]
            entry["item"] = _find_item_for_sids(d0, pg0, sids)

    for f in bundle.get("facts") or []:
        for r in f.get("recs") or []:
            _rebind_entry(r)
    for cl in bundle.get("claims") or []:
        _rebind_entry(cl)
    for att in bundle.get("attention") or []:
        _rebind_entry(att)
    for m in bundle.get("arith_mismatches") or []:
        _rebind_entry(m)
    _refresh_bundle_derived(bundle)
    return bundle


def audit_entries(case):
    """将已通过本地坐标验真的 case_facts 冲突与待留意事项转换为材料核查面板条目。"""
    bundle = case.get("case_facts")
    if not isinstance(bundle, dict) or not bundle.get("facts"):
        return []
    out = []
    for c in bundle.get("conflicts") or []:
        out.append(dict(id=c.get("id", ""), kind=c.get("kind", ""), fact_id=c.get("fact_id", ""), topic=c["topic"], text=c["text"], targets=c["targets"], source="case_facts"))
    for idx, a in enumerate(bundle.get("attention") or [], 1):
        out.append(
            dict(
                id=f"ATT-{a['d']}-{idx}",
                kind="attention",
                fact_id="",
                topic=f"全案待核 · {a['title']}",
                text=f"{a['why']}（原文：“{a['q'][:80]}”）" if a.get("why") else f"原文：“{a['q'][:80]}”",
                targets=[
                    dict(doc=a["d"], item=a["item"], title=a["doc_title"], page=a["page"], sids=a["sids"], regions=a["regions"])
                ],
                source="case_facts",
            )
        )
    return out


def export_ocr_packet(case, *, max_chars_per_doc=2600, doc_ids=None, numbered=True):
    """导出带 1-based 行号 ln 的 OCR 案卷包（按完整行截断并显式标记 truncated，不再截在行中间）。"""
    allow = set(doc_ids) if doc_ids is not None else None
    docs_out = []
    truncated_docs = []
    for d in case.get("docs", []):
        if allow is not None and d["id"] not in allow:
            continue
        idx = build_line_index(d)
        lines_out = []
        used = 0
        truncated = False
        last_pg = -1
        for ln in sorted(idx):
            row = idx[ln]
            entry_str = f"{ln}|{row['text']}" if numbered else row["text"]
            if lines_out and used + len(entry_str) > max_chars_per_doc:
                truncated = True
                break
            if numbered and row["page"] != last_pg and int(d.get("pages") or 1) > 1:
                lines_out.append(f"#P{row['page'] + 1}")
                last_pg = row["page"]
            lines_out.append(entry_str)
            used += len(entry_str)
        if truncated:
            truncated_docs.append(d["id"])
        docs_out.append(
            dict(
                id=d["id"],
                filename=d.get("filename", ""),
                title=d.get("title", d["id"]),
                profile=d.get("profile") or "free",
                conversation=(d.get("conversation") or {}).get("title", ""),
                pages=int(d.get("pages") or 1),
                line_count=len(idx),
                truncated=truncated,
                lines=lines_out,
            )
        )
    return dict(
        schema=SCHEMA_VERSION,
        case_id=case["id"],
        name=case.get("name") or "",
        brief=case.get("brief") or "",
        numbered=numbered,
        docs_count=len(docs_out),
        truncated_docs=truncated_docs,
        docs=docs_out,
    )


def export_incremental_packet(case, existing_bundle, *, max_chars_per_doc=2600):
    """导出增量精读包：只含未覆盖材料（新上传/截断/变更页）+ 已有事实精简只读目录。"""
    pending_ids = uncovered_doc_ids(case, existing_bundle)
    pkt = export_ocr_packet(case, max_chars_per_doc=max_chars_per_doc, doc_ids=pending_ids, numbered=True)
    pkt["mode"] = "incremental"
    pkt["next_fact_num"] = max(int((existing_bundle or {}).get("next_fact_num") or 1), _next_fact_number((existing_bundle or {}).get("facts") or []))
    pkt["existing_facts"] = [
        dict(
            id=f["id"],
            title=f["title"],
            t=f["t"],
            state=f["state"],
            dates=sorted({r["s"] for r in f.get("recs") or [] if r.get("s")}),
        )
        for f in (existing_bundle or {}).get("facts") or []
    ]
    return pkt
