"""WP3 多凭证防重复计费与跨合同款项分配引擎（确定性整数分资金账本）。

核心约束（依据 ADR-01 v2 第 3.3 节与 BOUNDARIES.md）：
1. 统一采用整数分（amount_fen）记账，绝不使用浮点加减；退款与冲正独立建事件并在净额中扣减。
2. 凭证（transaction_refs）与交易事件（transactions）物理分离：
   - 银行流水、电子回单、聊天截图各自保留为独立凭证记录；
   - 强匹配（银行参考号/流水号一致）建立同笔候选；弱匹配（仅日期/主体/金额一致）仅提示疑似重复，绝不自动合并；
   - 重复关系未由律师确认（same_tx / separate_tx）前，余额强制保持待核状态，禁止输出确定到期余额；
   - 律师确认同笔后共用一个交易事件，只计一次金额，同时保留全部凭证可追溯。
3. 跨合同款项分配总额守恒（allocations）：
   - 同一笔交易分配给多个合同/订单时，强制校验 sum(allocations) <= tx.amount_fen，超额直接拒收；
   - 未确认归属的到账款单列（unallocated_fen），试算余额诚实标注为 est（推定/试算）。
4. 单方陈述防火墙（stmt_only）：
   - 仅凭单方聊天或自述提及的付款严格隔离于 stmt_only_vouchers，绝不计入已确认实付总额。
5. 侧车存储（data/<cid>/ledger.json）仅保存律师归并/分摊裁决与不可变审计流水，绝不改 case.json 字节。
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from folio.reading import evidence

SCHEMA_VERSION = "ledger-state/1"
PAIR_DECISIONS = ("same_tx", "separate_tx", "pending")

_BANK_REF_RE = re.compile(
    r"(?:交易流水号|银行流水号|银行参考号|流水号|回单编号|凭证号|参考号)[：:\s]*([A-Za-z0-9][A-Za-z0-9_-]{5,31})"
)
_COUNTERPARTY_RE = re.compile(
    r"(?:对方账户|对方户名|交易户名|付款人|付款方|收款人|收款方)[：:\s]*([\u4e00-\u9fffA-Za-z0-9（()）]{2,24})"
)
_REFUND_RE = re.compile(r"退回|退款|冲正|退还|返还|撤销入账")
_OUT_RE = re.compile(r"支出|汇出|转出|付给|支付给")
_AMOUNT_STR_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d{1,2})?")


def to_fen(val):
    """将金额安全转换为整数分（基于 Decimal，绝不走浮点近似）。"""
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val * 100
    s = str(val).strip()
    s = re.sub(r"[¥￥,，\s元]", "", s)
    if not s:
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        m = _AMOUNT_STR_RE.search(s)
        if not m:
            return None
        try:
            d = Decimal(m.group(0).replace(",", ""))
        except InvalidOperation:
            return None
    return int((d * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_fen(fen):
    """将整数分格式化为千分位元字符串（如 5000000 -> '50,000.00'）。"""
    if fen is None:
        return "待核"
    sign = "-" if fen < 0 else ""
    abs_f = abs(int(fen))
    yuan, cents = divmod(abs_f, 100)
    return f"{sign}{yuan:,}.{cents:02d}"


def _short_hash(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _ledger_path(case_dir):
    return Path(case_dir) / "ledger.json"


def load_ledger_state(case_dir):
    if not case_dir:
        return dict(schema=SCHEMA_VERSION, pair_decisions={}, allocations=[], obligations_custom=[], history=[])
    p = _ledger_path(case_dir)
    if not p.exists():
        return dict(schema=SCHEMA_VERSION, pair_decisions={}, allocations=[], obligations_custom=[], history=[])
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return dict(schema=SCHEMA_VERSION, pair_decisions={}, allocations=[], obligations_custom=[], history=[])
        return dict(
            schema=data.get("schema") or SCHEMA_VERSION,
            pair_decisions=dict(data.get("pair_decisions") or {}),
            allocations=list(data.get("allocations") or []),
            obligations_custom=list(data.get("obligations_custom") or []),
            history=list(data.get("history") or []),
        )
    except (OSError, ValueError):
        return dict(schema=SCHEMA_VERSION, pair_decisions={}, allocations=[], obligations_custom=[], history=[])


def save_ledger_state(case_dir, state):
    if not case_dir:
        return
    p = _ledger_path(case_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _extract_span_meta(doc, sids, *, page=None):
    spans = doc.get("spans") or []
    by_id = {s["id"]: s for s in spans if isinstance(s, dict) and s.get("id")}
    req_sids = [sid for sid in (sids or []) if sid]
    matched = [by_id[sid] for sid in req_sids if sid in by_id]
    span_missing = bool(req_sids) and not matched
    text = " ".join(str(s.get("text") or "") for s in matched).strip()
    if not text and not req_sids:
        # 仅当调用方未提供具体 SID 时，允许限缩到单页文本（绝不跨页拼接整份材料以防他页“退款”字样反转金额）
        texts = doc.get("text") or []
        if page is not None and isinstance(page, int) and 0 <= page < len(texts):
            text = str(texts[page] or "").strip()
        elif len(texts) == 1:
            text = str(texts[0] or "").strip()
    m_ref = _BANK_REF_RE.search(text)
    m_cp = _COUNTERPARTY_RE.search(text)
    return dict(
        text=text,
        bank_reference=m_ref.group(1) if m_ref else "",
        counterparty=m_cp.group(1) if m_cp else "",
        span_missing=span_missing,
    )


def _infer_direction(title, nature, text, raw_amt=None):
    joined = f"{title} {nature} {text}"
    if _REFUND_RE.search(joined):
        return "refund"
    if isinstance(raw_amt, (int, float)) and raw_amt < 0:
        return "refund"
    if str(raw_amt or "").strip().startswith("-"):
        return "refund"
    if _OUT_RE.search(joined) and "转入" not in joined and "入账" not in joined and "收款" not in joined:
        return "out"
    return "in"


def extract_vouchers_and_obligations(case, state=None):
    """从案卷（优先模式 A case_facts，无则纯本地回退 docs[].items）提取原始凭证与合同义务。"""
    docs_by_id = {d["id"]: d for d in (case.get("docs") or [])}
    cf = case.get("case_facts") if isinstance(case.get("case_facts"), dict) else {}
    facts = cf.get("facts") or []

    obligations = []
    vouchers = []

    if facts:
        for f in facts:
            fid = f.get("id") or ""
            fstate = f.get("state") or "occ"
            ftype = f.get("t") or "other"
            ftitle = f.get("title") or ""
            f_stmt = bool(f.get("stmt_only"))
            recs = f.get("recs") or []

            # 约定条款（agr）带金额 → 合同/订单应付义务基线（排除目录已忽略材料与纯单方聊天陈述）
            if fstate == "agr":
                if f_stmt:
                    continue
                amt_recs = [
                    r for r in recs
                    if r.get("amt") is not None
                    and not r.get("stmt")
                    and not (docs_by_id.get(r.get("d") or "") or {}).get("ignored")
                ]
                if amt_recs:
                    r0 = amt_recs[0]
                    fen = abs(to_fen(r0.get("amt")) or 0)
                    if fen > 0:
                        obligations.append(
                            dict(
                                obligation_id=f"OB-{fid}",
                                fact_id=fid,
                                title=ftitle or f"约定款项（{fid}）",
                                agreed_fen=fen,
                                agreed_yuan=format_fen(fen),
                                source_refs=[
                                    dict(
                                        doc=r.get("d", ""),
                                        page=int(r.get("page") or 0),
                                        sids=list(r.get("sids") or []),
                                        regions=list(r.get("regions") or []),
                                    )
                                    for r in amt_recs
                                ],
                                custom=False,
                            )
                        )
                continue

            # 款项往来（t == "pay" 或 nature 含收/付/退款关键词且非 est）→ 独立凭证记录
            for ridx, r in enumerate(recs):
                if r.get("amt") is None:
                    continue
                if fstate == "est":
                    continue
                nature = str(r.get("nature") or "")
                is_pay = ftype == "pay" or bool(re.search(r"收款|付款|转入|入账|退回|退款|货款|已付|冲正", f"{ftitle} {nature}"))
                if not is_pay:
                    continue
                fen_signed = to_fen(r.get("amt"))
                if not fen_signed:
                    continue
                did = r.get("d") or ""
                doc = docs_by_id.get(did)
                if not doc or doc.get("ignored"):
                    continue
                pg_i = int(r.get("page") or 0)
                meta = _extract_span_meta(doc, r.get("sids") or [], page=pg_i)
                # 方向 2 模型结构化字段优先（跨多列表格流水），仅在模型未填写时退回正则提取
                model_ref = str(r.get("bank_ref") or r.get("bank_reference") or "").strip()
                model_cp = str(r.get("counterparty") or "").strip()
                model_dir = str(r.get("direction") or "").strip()
                eff_ref = model_ref or meta["bank_reference"]
                eff_cp = model_cp or meta["counterparty"]
                eff_dir = (
                    model_dir
                    if model_dir in ("in", "out", "refund")
                    else _infer_direction(ftitle, nature, meta["text"], r.get("amt"))
                )
                field_src = "model" if (model_ref or model_cp or model_dir in ("in", "out", "refund")) else "regex_fallback"
                stmt_only = bool(f_stmt or r.get("stmt"))
                vid = f"V-{fid}-{ridx + 1}"
                vouchers.append(
                    dict(
                        voucher_id=vid,
                        fact_id=fid,
                        doc=did,
                        doc_title=doc.get("title") or did,
                        page=int(r.get("page") or 0),
                        sids=list(r.get("sids") or []),
                        regions=list(r.get("regions") or []),
                        title=ftitle,
                        nature=nature,
                        occurred_at=str(r.get("s") or ""),
                        amount_fen=abs(fen_signed),
                        amount_yuan=format_fen(abs(fen_signed)),
                        currency="CNY",
                        direction=eff_dir,
                        bank_reference=eff_ref,
                        counterparty=eff_cp,
                        field_source=field_src,
                        stmt_only=stmt_only,
                        fact_state=fstate,
                        quote=str(r.get("q") or meta["text"][:80]),
                    )
                )
    else:
        # 纯本地离线回退（无 case_facts 时从银行类 items 抽出凭证，按原件页判断类型并保持拆并后凭证 ID 稳定）
        for d in case.get("docs") or []:
            if d.get("ignored"):
                continue
            did = d["id"]
            refs = d.get("refs") or []
            per_page_profiles = d.get("profiles") or {}
            for it in d.get("items") or []:
                vals = it.get("values") or {}
                raw_amt = vals.get("amount")
                fen_signed = to_fen(raw_amt)
                if not fen_signed:
                    continue
                pg_idx = int(it.get("page") or 0)
                sids = list(it.get("sids") or ([it["sid"]] if it.get("sid") else []))
                meta = _extract_span_meta(d, sids, page=pg_idx)
                direction = _infer_direction(it.get("title") or "", vals.get("direction") or "", meta["text"], raw_amt)
                ref_pair = (
                    refs[pg_idx]
                    if 0 <= pg_idx < len(refs) and isinstance(refs[pg_idx], (list, tuple)) and len(refs[pg_idx]) >= 2
                    else None
                )
                pg_prof = per_page_profiles.get(evidence.ref_key(ref_pair)) if ref_pair else None
                eff_prof = pg_prof if pg_prof is not None else d.get("profile")
                stmt_only = eff_prof in ("chat", "sms")
                stable_anchor = f"{ref_pair[0]}p{ref_pair[1]}" if ref_pair else did
                vouchers.append(
                    dict(
                        voucher_id=f"V-SRC-{stable_anchor}-{it['id']}",
                        legacy_voucher_id=f"V-DOC-{did}-{it['id']}",
                        item_id=str(it["id"]),
                        fact_id="",
                        doc=did,
                        doc_title=d.get("title") or did,
                        page=int(it.get("page") or 0),
                        sids=sids,
                        regions=list(it.get("regions") or ([it["box"]] if it.get("box") else [])),
                        title=it.get("title") or d.get("title") or did,
                        nature=vals.get("direction") or "",
                        occurred_at=str(vals.get("date") or ""),
                        amount_fen=abs(fen_signed),
                        amount_yuan=format_fen(abs(fen_signed)),
                        currency="CNY",
                        direction=direction,
                        bank_reference=meta["bank_reference"],
                        counterparty=vals.get("counterparty") or meta["counterparty"],
                        stmt_only=stmt_only,
                        fact_state="occ",
                        quote=str(it.get("text") or "")[:80],
                    )
                )

    # 合并律师手工补充的合同/订单义务（如跨合同分配目标“旧订单 C2”）
    if state:
        seen_ob = {o["obligation_id"] for o in obligations}
        for co in state.get("obligations_custom") or []:
            if not isinstance(co, dict):
                continue
            oid = str(co.get("obligation_id") or "").strip()
            fen = int(co.get("agreed_fen") or 0)
            if oid and oid not in seen_ob and fen > 0:
                seen_ob.add(oid)
                obligations.append(
                    dict(
                        obligation_id=oid,
                        fact_id="",
                        title=str(co.get("title") or oid),
                        agreed_fen=fen,
                        agreed_yuan=format_fen(fen),
                        source_refs=[],
                        custom=True,
                    )
                )
    return vouchers, obligations


def _pair_key(vid_a, vid_b):
    a, b = sorted([vid_a, vid_b])
    return f"PAIR-{_short_hash([a, b])[:10]}"


def _detect_duplicate_candidates(vouchers, pair_decisions):
    """检测强/弱重复凭证候选；弱匹配绝不自动合并，所有候选均须律师显式确认。"""
    eligible = [v for v in vouchers if not v["stmt_only"]]
    candidates = []
    for i in range(len(eligible)):
        for j in range(i + 1, len(eligible)):
            va, vb = eligible[i], eligible[j]
            if va["amount_fen"] != vb["amount_fen"] or va["direction"] != vb["direction"]:
                continue
            if va["doc"] == vb["doc"] and va["sids"] == vb["sids"]:
                continue
            ref_a, ref_b = va["bank_reference"], vb["bank_reference"]
            date_a, date_b = va["occurred_at"], vb["occurred_at"]
            cp_a, cp_b = va["counterparty"], vb["counterparty"]

            strength = ""
            reason = ""
            if ref_a and ref_b and ref_a == ref_b:
                if (not date_a or not date_b or date_a == date_b) and (not cp_a or not cp_b or cp_a == cp_b):
                    strength = "strong"
                    reason = f"银行参考号/流水号一致（{ref_a}），金额同为 {va['amount_yuan']} 元，高度疑似同一笔交易的不同凭证"
            elif ref_a and ref_b and ref_a != ref_b:
                # 银行参考号明确不同 → 两笔独立交易，不误报重复
                continue
            elif date_a and date_b and date_a == date_b and (not cp_a or not cp_b or cp_a == cp_b):
                strength = "weak"
                reason = f"同日（{date_a}）同金额（{va['amount_yuan']} 元）且无一致银行参考号，可能为同一笔交易的多份凭证，也可能是同日两笔独立转账，请律师核对后裁决"

            if not strength:
                continue
            pk = _pair_key(va["voucher_id"], vb["voucher_id"])
            dec = pair_decisions.get(pk) or {}
            status = dec.get("decision") if dec.get("decision") in PAIR_DECISIONS else "pending"
            candidates.append(
                dict(
                    pair_key=pk,
                    vouchers=sorted([va["voucher_id"], vb["voucher_id"]]),
                    docs=[va["doc"], vb["doc"]],
                    match_strength=strength,
                    reason=reason,
                    amount_fen=va["amount_fen"],
                    amount_yuan=va["amount_yuan"],
                    occurred_at=date_a or date_b,
                    bank_reference=ref_a or ref_b,
                    status=status,
                    decision_reason=dec.get("reason") or "",
                )
            )
    return candidates


def _resolve_legacy_voucher_id(raw_vid, legacy_to_new, item_to_new):
    if raw_vid in legacy_to_new:
        return legacy_to_new[raw_vid]
    m = re.match(r"^V-DOC-E\d+-(.+)$", str(raw_vid or ""))
    if m and m.group(1) in item_to_new:
        return item_to_new[m.group(1)]
    return raw_vid


def _build_tx_alias_maps(transactions, v_by_id, pair_decisions, legacy_to_new, item_to_new):
    """构建 old_tx_id -> canonical_tx_id 与 canonical_tx_id -> set(all_aliases)（覆盖旧 V-DOC-* 及拆并/忽略成员变动）。"""
    alias_to_canon = {}
    canon_to_aliases = {}

    def _reg(old_tid, canon_tid):
        if old_tid and old_tid != canon_tid:
            alias_to_canon.setdefault(old_tid, canon_tid)
            canon_to_aliases.setdefault(canon_tid, {canon_tid}).add(old_tid)

    for t in transactions:
        cid = t["transaction_id"]
        canon_to_aliases.setdefault(cid, {cid})
        m_objs = [v_by_id[vid] for vid in t["voucher_ids"] if vid in v_by_id]
        old_vids = sorted(v.get("legacy_voucher_id") or v["voucher_id"] for v in m_objs)
        _reg(f"TX-{_short_hash(old_vids)[:10]}", cid)
        for v in m_objs:
            for cand_vid in (v["voucher_id"], v.get("legacy_voucher_id")):
                if cand_vid:
                    _reg(f"TX-{_short_hash([cand_vid])[:10]}", cid)

    for dec in (pair_decisions or {}).values():
        if not isinstance(dec, dict) or dec.get("decision") != "same_tx":
            continue
        raw_vs = dec.get("vouchers") or []
        if len(raw_vs) < 2:
            continue
        mapped_active = [_resolve_legacy_voucher_id(x, legacy_to_new, item_to_new) for x in raw_vs]
        live_tids = {
            t["transaction_id"]
            for t in transactions
            if set(t["voucher_ids"]) & set(mapped_active)
        }
        if len(live_tids) == 1:
            canon_tid = next(iter(live_tids))
            _reg(f"TX-{_short_hash(sorted(raw_vs))[:10]}", canon_tid)
            _reg(f"TX-{_short_hash(sorted(mapped_active))[:10]}", canon_tid)
    return alias_to_canon, canon_to_aliases


def build_ledger(case, *, case_dir=None, ledger_state=None):
    """构建确定性多凭证交易账本与跨合同分配试算（纯只读，绝不修改 case）。"""
    state = ledger_state if ledger_state is not None else load_ledger_state(case_dir)
    raw_pair_decisions = state.get("pair_decisions") or {}
    pair_decisions = dict(raw_pair_decisions)
    raw_allocations = state.get("allocations") or []

    vouchers, obligations = extract_vouchers_and_obligations(case, state=state)
    legacy_to_new = {
        v["legacy_voucher_id"]: v["voucher_id"]
        for v in vouchers
        if v.get("legacy_voucher_id") and v["legacy_voucher_id"] != v["voucher_id"]
    }
    item_to_new = {v["item_id"]: v["voucher_id"] for v in vouchers if v.get("item_id")}
    if pair_decisions:
        migrated_pd = dict(pair_decisions)
        for pk, dec in pair_decisions.items():
            if not isinstance(dec, dict):
                continue
            raw_vs = dec.get("vouchers") or []
            if len(raw_vs) == 2:
                new_vs = [_resolve_legacy_voucher_id(x, legacy_to_new, item_to_new) for x in raw_vs]
                if new_vs != raw_vs:
                    new_pk = _pair_key(new_vs[0], new_vs[1])
                    migrated_pd.setdefault(new_pk, dict(dec, vouchers=sorted(new_vs)))
        pair_decisions = migrated_pd

    v_by_id = {v["voucher_id"]: v for v in vouchers}
    stmt_only_vouchers = [v for v in vouchers if v["stmt_only"]]
    eligible = [v for v in vouchers if not v["stmt_only"]]

    dup_candidates = _detect_duplicate_candidates(vouchers, pair_decisions)

    # Union-Find：仅合并律师显式裁决为 same_tx 的凭证对（弱匹配/待核绝不自动合并！）
    parent = {v["voucher_id"]: v["voucher_id"] for v in eligible}

    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a, b):
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    for cand in dup_candidates:
        if cand["status"] == "same_tx":
            va_id, vb_id = cand["vouchers"]
            if va_id in parent and vb_id in parent:
                _union(va_id, vb_id)

    # 按合并后的连通分量生成交易事件（transactions）与凭证映射（transaction_refs）
    groups = {}
    for v in eligible:
        root = _find(v["voucher_id"])
        groups.setdefault(root, []).append(v)

    transactions = []
    transaction_refs = []
    for root in sorted(groups.keys()):
        members = sorted(groups[root], key=lambda x: x["voucher_id"])
        v0 = members[0]
        tx_id = f"TX-{_short_hash([m['voucher_id'] for m in members])[:10]}"
        member_vids = {m["voucher_id"] for m in members}
        has_pending_dup = any(
            c["status"] == "pending" and (member_vids & set(c["vouchers"]))
            for c in dup_candidates
        )
        tx_status = "pending_dedup" if has_pending_dup else ("merged" if len(members) > 1 else "confirmed")
        bank_ref = next((m["bank_reference"] for m in members if m["bank_reference"]), "")
        cp = next((m["counterparty"] for m in members if m["counterparty"]), "")
        occ = next((m["occurred_at"] for m in members if m["occurred_at"]), "")
        transactions.append(
            dict(
                transaction_id=tx_id,
                voucher_ids=[m["voucher_id"] for m in members],
                docs=list(dict.fromkeys(m["doc"] for m in members)),
                fact_ids=list(dict.fromkeys(m["fact_id"] for m in members if m["fact_id"])),
                amount_fen=v0["amount_fen"],
                amount_yuan=format_fen(v0["amount_fen"]),
                currency=v0["currency"],
                direction=v0["direction"],
                occurred_at=occ,
                bank_reference=bank_ref,
                counterparty=cp,
                voucher_count=len(members),
                status=tx_status,
                allocated_fen=0,
                unallocated_fen=0,
            )
        )
        for m in members:
            transaction_refs.append(
                dict(
                    transaction_id=tx_id,
                    voucher_id=m["voucher_id"],
                    fact_id=m["fact_id"],
                    doc=m["doc"],
                    doc_title=m["doc_title"],
                    page=m["page"],
                    sids=m["sids"],
                    regions=m["regions"],
                    quote=m["quote"],
                )
            )

    tx_by_id = {t["transaction_id"]: t for t in transactions}
    legacy_tx_map, canon_to_aliases = _build_tx_alias_maps(
        transactions, v_by_id, raw_pair_decisions, legacy_to_new, item_to_new
    )
    ob_by_id = {o["obligation_id"]: o for o in obligations}

    # 校验并装载有效款项分配（仅对当前仍存在的 tx & obligation 生效，严格守恒）
    valid_allocations = []
    orphaned_allocations = []
    alloc_by_tx = {}
    alloc_by_ob = {}
    for al in raw_allocations:
        if not isinstance(al, dict):
            continue
        raw_tid = al.get("transaction_id")
        tid = raw_tid if raw_tid in tx_by_id else legacy_tx_map.get(raw_tid, raw_tid)
        oid = al.get("obligation_id")
        fen = int(al.get("amount_fen") or 0)
        tx = tx_by_id.get(tid)
        if not tx or oid not in ob_by_id or fen <= 0 or tx["direction"] == "refund":
            if raw_tid and fen > 0:
                orphaned_allocations.append(dict(transaction_id=raw_tid, obligation_id=oid, amount_fen=fen))
            continue
        used = alloc_by_tx.get(tid, 0)
        if used + fen > tx["amount_fen"]:
            # 防御性守恒兜底：历史脏数据绝不突破总额守恒
            continue
        alloc_by_tx[tid] = used + fen
        alloc_by_ob[oid] = alloc_by_ob.get(oid, 0) + fen
        valid_allocations.append(
            dict(
                allocation_id=al.get("allocation_id") or f"AL-{_short_hash([tid, oid, fen])[:8]}",
                transaction_id=tid,
                obligation_id=oid,
                obligation_title=ob_by_id[oid]["title"],
                amount_fen=fen,
                amount_yuan=format_fen(fen),
                note=str(al.get("note") or ""),
                at=str(al.get("at") or ""),
            )
        )

    for tx in transactions:
        if tx["direction"] == "refund":
            tx["allocated_fen"] = 0
            tx["unallocated_fen"] = 0
        else:
            used = alloc_by_tx.get(tx["transaction_id"], 0)
            tx["allocated_fen"] = used
            tx["unallocated_fen"] = tx["amount_fen"] - used

    # 确定性汇总（绝不混入 stmt_only）
    pending_dups = [c for c in dup_candidates if c["status"] == "pending"]
    has_pending_dups = len(pending_dups) > 0

    confirmed_in_fen = sum(t["amount_fen"] for t in transactions if t["direction"] != "refund")
    confirmed_refund_fen = sum(t["amount_fen"] for t in transactions if t["direction"] == "refund")
    confirmed_net_paid_fen = confirmed_in_fen - confirmed_refund_fen
    total_allocated_fen = sum(t["allocated_fen"] for t in transactions if t["direction"] != "refund")
    total_unallocated_fen = sum(t["unallocated_fen"] for t in transactions if t["direction"] != "refund")
    stmt_only_claimed_fen = sum(v["amount_fen"] for v in stmt_only_vouchers)

    # 逐项合同义务试算余额（受未确认重复闸口约束）
    obligation_views = []
    for ob in obligations:
        oid = ob["obligation_id"]
        agreed_fen = ob["agreed_fen"]
        alloc_fen = alloc_by_ob.get(oid, 0)
        if has_pending_dups:
            bal_status = "pending_dedup"
            est_bal_fen = None
            bal_note = f"存在 {len(pending_dups)} 组未确认疑似重复凭证，在律师裁决前禁止输出确定余额"
        elif total_unallocated_fen > 0:
            bal_status = "pending_allocation"
            est_bal_fen = agreed_fen - alloc_fen
            bal_note = f"尚有 {format_fen(total_unallocated_fen)} 元到账款未确认合同归属，当前余额仅为已分配部分试算（est）"
        else:
            bal_status = "est_ready"
            est_bal_fen = agreed_fen - alloc_fen
            bal_note = "按已确认交易与分配口径试算（est），最终到期欠款须结合交付与付款条件由律师核定"
        obligation_views.append(
            dict(
                **ob,
                allocated_fen=alloc_fen,
                allocated_yuan=format_fen(alloc_fen),
                balance_status=bal_status,
                estimated_balance_fen=est_bal_fen,
                estimated_balance_yuan=format_fen(est_bal_fen) if est_bal_fen is not None else "待核",
                balance_state="est",
                balance_note=bal_note,
            )
        )

    accounting_ready = bool(transactions or obligations)
    summary = dict(
        accounting_ready=accounting_ready,
        has_financial_data=bool(vouchers or transactions or obligations or stmt_only_vouchers),
        voucher_count=len(vouchers),
        transaction_count=len(transactions),
        duplicate_candidates_total=len(dup_candidates),
        duplicate_candidates_pending=len(pending_dups),
        has_pending_duplicates=has_pending_dups,
        # 存在未确认重复时，汇总净实付显式置 None，防止误当确定总额直接写入对外稿；尚无交易/合同时区分「尚未核算」与 0.00
        confirmed_in_fen=None if (has_pending_dups or not accounting_ready) else confirmed_in_fen,
        confirmed_in_yuan=(
            "待核（存在疑似重复凭证）"
            if has_pending_dups
            else ("尚未核算" if not accounting_ready else format_fen(confirmed_in_fen))
        ),
        confirmed_refund_fen=confirmed_refund_fen,
        confirmed_refund_yuan="尚未核算" if not accounting_ready else format_fen(confirmed_refund_fen),
        confirmed_net_paid_fen=None if (has_pending_dups or not accounting_ready) else confirmed_net_paid_fen,
        confirmed_net_paid_yuan=(
            "待核（存在疑似重复凭证）"
            if has_pending_dups
            else ("尚未核算" if not accounting_ready else format_fen(confirmed_net_paid_fen))
        ),
        total_allocated_fen=total_allocated_fen,
        total_allocated_yuan="尚未核算" if not accounting_ready else format_fen(total_allocated_fen),
        total_unallocated_fen=total_unallocated_fen,
        total_unallocated_yuan="尚未核算" if not accounting_ready else format_fen(total_unallocated_fen),
        stmt_only_count=len(stmt_only_vouchers),
        stmt_only_claimed_fen=stmt_only_claimed_fen,
        stmt_only_claimed_yuan=format_fen(stmt_only_claimed_fen),
    )

    fp = _short_hash(
        dict(
            transactions=[
                dict(id=t["transaction_id"], amt=t["amount_fen"], dir=t["direction"], st=t["status"], vids=t["voucher_ids"])
                for t in transactions
            ],
            allocations=[
                dict(tx=a["transaction_id"], ob=a["obligation_id"], amt=a["amount_fen"])
                for a in valid_allocations
            ],
            dups=[dict(k=c["pair_key"], st=c["status"]) for c in dup_candidates],
            obligations=[dict(id=o["obligation_id"], amt=o["agreed_fen"]) for o in obligations],
        )
    )

    return dict(
        schema="case-ledger/1",
        case_id=case["id"],
        case_version=int(case.get("version") or 1),
        fingerprint=fp,
        summary=summary,
        obligations=obligation_views,
        transactions=transactions,
        transaction_refs=transaction_refs,
        allocations=valid_allocations,
        orphaned_allocations=orphaned_allocations,
        tx_aliases={k: sorted(v) for k, v in canon_to_aliases.items()},
        duplicate_candidates=dup_candidates,
        stmt_only_vouchers=stmt_only_vouchers,
    )


def apply_ledger_op(case, body, *, case_dir=None, ledger_state=None):
    """写入律师资金对账裁决（同笔归并/确认独立/款项跨合同分配/新增合同义务），严守分配总额守恒。"""
    if not isinstance(body, dict):
        raise ValueError("账本操作请求格式无效")
    op = str(body.get("op") or "").strip()
    state = ledger_state if ledger_state is not None else load_ledger_state(case_dir)
    now = datetime.now().isoformat(timespec="seconds")

    if op == "pair_decision":
        pk = str(body.get("pair_key") or "").strip()
        decision = str(body.get("decision") or "").strip()
        reason = str(body.get("reason") or "").strip()[:240]
        if decision not in PAIR_DECISIONS:
            raise ValueError(f"不支持的凭证归并裁决: {decision}")
        cur = build_ledger(case, case_dir=case_dir, ledger_state=state)
        cand = next((c for c in cur["duplicate_candidates"] if c["pair_key"] == pk), None)
        if not cand:
            raise ValueError(f"未找到疑似重复凭证对: {pk}")
        rec = dict(pair_key=pk, vouchers=cand["vouchers"], decision=decision, reason=reason, at=now)
        state.setdefault("pair_decisions", {})[pk] = rec
        state.setdefault("history", []).append(dict(op=op, **rec))
        if case_dir:
            save_ledger_state(case_dir, state)
        return build_ledger(case, case_dir=case_dir, ledger_state=state)

    if op == "add_obligation":
        title = str(body.get("title") or "").strip()[:80]
        fen = to_fen(body.get("amount_fen") / 100 if body.get("amount_fen") is not None else body.get("amount"))
        if body.get("amount_fen") is not None:
            fen = int(body["amount_fen"])
        if not title or not fen or fen <= 0:
            raise ValueError("新增合同/订单义务需提供有效名称与正数金额")
        oid = str(body.get("obligation_id") or "").strip() or f"OB-CUSTOM-{len(state.get('obligations_custom') or []) + 1:02d}"
        cur_list = state.setdefault("obligations_custom", [])
        cur_list = [x for x in cur_list if x.get("obligation_id") != oid]
        entry = dict(obligation_id=oid, title=title, agreed_fen=fen, at=now)
        cur_list.append(entry)
        state["obligations_custom"] = cur_list
        state.setdefault("history", []).append(dict(op=op, **entry))
        if case_dir:
            save_ledger_state(case_dir, state)
        return build_ledger(case, case_dir=case_dir, ledger_state=state)

    if op == "set_allocation":
        tid = str(body.get("transaction_id") or "").strip()
        oid = str(body.get("obligation_id") or "").strip()
        note = str(body.get("note") or "").strip()[:240]
        if body.get("amount_fen") is not None:
            fen = int(body["amount_fen"])
        else:
            fen = to_fen(body.get("amount")) or 0
        if fen <= 0:
            raise ValueError("分配金额必须大于 0")
        cur = build_ledger(case, case_dir=case_dir, ledger_state=state)
        tx = next((t for t in cur["transactions"] if t["transaction_id"] == tid), None)
        if not tx:
            raise ValueError(f"未找到交易事件: {tid}")
        if tx["direction"] == "refund":
            raise ValueError("退款/冲正事件不可作为正向付款进行合同抵扣分配")
        if tx["status"] == "pending_dedup":
            raise ValueError("该笔交易存在未确认疑似重复凭证，请先裁决是否同笔再分配归属")
        if not any(o["obligation_id"] == oid for o in cur["obligations"]):
            raise ValueError(f"未找到目标合同/订单义务: {oid}")

        # 总额守恒硬校验：同时按规范 ID 及全部旧别名清理/合并，防止旧分配与新分配叠加翻倍
        existing = list(state.get("allocations") or [])
        aliases = set((cur.get("tx_aliases") or {}).get(tid) or [tid])
        aliases.add(tid)
        others_sum = sum(
            int(a.get("amount_fen") or 0)
            for a in existing
            if a.get("transaction_id") in aliases and a.get("obligation_id") != oid
        )
        if others_sum + fen > tx["amount_fen"]:
            raise ValueError(
                f"分配总额守恒拦截：该笔交易总额 {format_fen(tx['amount_fen'])} 元，"
                f"已分配给其他合同 {format_fen(others_sum)} 元，本次申请分配 {format_fen(fen)} 元超出总额"
            )
        new_list = [a for a in existing if not (a.get("transaction_id") in aliases and a.get("obligation_id") == oid)]
        al_rec = dict(
            allocation_id=f"AL-{_short_hash([tid, oid])[:8]}",
            transaction_id=tid,
            obligation_id=oid,
            amount_fen=fen,
            note=note,
            at=now,
        )
        new_list.append(al_rec)
        state["allocations"] = new_list
        state.setdefault("history", []).append(dict(op=op, **al_rec))
        if case_dir:
            save_ledger_state(case_dir, state)
        return build_ledger(case, case_dir=case_dir, ledger_state=state)

    if op == "remove_allocation":
        tid = str(body.get("transaction_id") or "").strip()
        oid = str(body.get("obligation_id") or "").strip()
        cur = build_ledger(case, case_dir=case_dir, ledger_state=state)
        aliases = set((cur.get("tx_aliases") or {}).get(tid) or [tid])
        aliases.add(tid)
        existing = list(state.get("allocations") or [])
        state["allocations"] = [
            a for a in existing if not (a.get("transaction_id") in aliases and a.get("obligation_id") == oid)
        ]
        state.setdefault("history", []).append(dict(op=op, transaction_id=tid, obligation_id=oid, at=now))
        if case_dir:
            save_ledger_state(case_dir, state)
        return build_ledger(case, case_dir=case_dir, ledger_state=state)

    raise ValueError(f"不支持的账本操作: {op}")
