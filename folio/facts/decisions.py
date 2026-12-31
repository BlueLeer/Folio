"""B 步：律师裁决持久化（decisions + changes）、跨重跑/跨换号锚点回配与实时证据指纹过期检测。

核心守卫（采纳 GPT 架构评审）：
1. 裁决身份不依赖易变的事实编号（F01/F02）或全局数组下标，而是持久 local decision_id + 原件页/span 锚点回配；
2. 证据指纹基于全部参与记载（不截断前 4 条）+ 实时 OCR 原文计算，覆盖“新增第 5 笔冲突金额”“保留 SID 改 OCR 文字”“同源行多条算式”场景；
3. 严格区分五种状态：active（有效已裁决）、stale（证据变动需复核）、unmatched（模型漏提/未匹配待核，绝不误归档）、resolved（原件仍可查且差异确已消除）、reverted（律师已撤销，重跑绝不复活）；
4. 每次操作写入不可变审计流水 changes（含前后选项签名、指纹与案卷版本）。
"""

import hashlib
import re
from datetime import datetime


def _norm(s):
    return re.sub(r"\s+", "", str(s or "")).lower()


def _source_ref(doc, page):
    refs = doc.get("refs") or []
    if isinstance(page, int) and 0 <= page < len(refs):
        r = refs[page]
        return f"{r[0]}/{r[1]}"
    return f"{doc.get('id', '')}/{page}"


def _live_span_text(doc, sids):
    """返回 (live_text, matched_any)：当请求了 sids 且文档含 spans 时，区分“OCR 被清空”与“无 span 绑定”。"""
    if not doc or not sids:
        return "", False
    spans = doc.get("spans") or []
    by_sid = {s["id"]: s.get("text", "") for s in spans if isinstance(s, dict) and s.get("id")}
    matched = [sid for sid in sids if sid in by_sid]
    if matched:
        return "".join(by_sid.get(sid, "") for sid in sids), True
    if spans:
        return "__SPAN_MISSING__", True
    return "", False


def _option_sig(doc, rec):
    sref = _source_ref(doc, rec.get("page", 0)) if doc else f"{rec.get('d', '')}/{rec.get('page', 0)}"
    sids = sorted(rec.get("sids") or [])
    key = f"{sref}|{','.join(sids)}|{rec.get('s', '')}|{rec.get('amt', '')}|{rec.get('nature', '')}"
    return "OPT-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def _target_fingerprint(case, target):
    """基于全部参与记载的实时 OCR 文本与争议字段计算完整证据指纹。"""
    docs_by_id = {d["id"]: d for d in case.get("docs", [])}
    parts = [target["kind"]]
    if target["kind"] == "arith_mismatch":
        parts.append(f"expr={target.get('expr', '')}|exp={target.get('expected', '')}|comp={target.get('computed', '')}")
    elif target["kind"] == "attention":
        parts.append(f"title={_norm(target.get('title', ''))}|why={_norm(target.get('why', ''))}")
    opt_rows = []
    for opt in target.get("options") or []:
        doc = docs_by_id.get(opt.get("doc"))
        sref = _source_ref(doc, opt.get("page", 0)) if doc else f"{opt.get('doc', '')}/{opt.get('page', 0)}"
        sids = sorted(opt.get("sids") or [])
        live_raw, has_live = _live_span_text(doc, sids)
        live_txt = _norm(live_raw) if has_live else _norm(opt.get("q", ""))
        opt_rows.append(
            f"{sref}|{','.join(sids)}|{live_txt}|{opt.get('s', '')}|{opt.get('amt', '')}|{_norm(opt.get('nature', ''))}"
        )
    parts.extend(sorted(opt_rows))
    return hashlib.sha256("||".join(parts).encode("utf-8")).hexdigest()[:16]


def build_decision_targets(case):
    """从当前 case_facts 提取全部可裁决目标（冲突 + 待留意事项），保留全部参与选项与实时指纹。"""
    bundle = case.get("case_facts")
    if not isinstance(bundle, dict) or not bundle.get("facts"):
        return []
    docs_by_id = {d["id"]: d for d in case.get("docs", [])}
    facts_by_id = {f["id"]: f for f in bundle.get("facts") or []}
    targets = []

    for c in bundle.get("conflicts") or []:
        kind = c.get("kind") or "conflict"
        fid = c.get("fact_id") or ""
        options = []
        if kind in ("date_conflict", "amount_conflict") and fid in facts_by_id:
            recs = facts_by_id[fid].get("recs") or []
            if kind == "date_conflict":
                pool = [r for r in recs if r.get("p") == "day" and r.get("s") and not r.get("loose")]
            else:
                pool = [r for r in recs if r.get("amt") is not None]
            for r in pool:
                doc = docs_by_id.get(r["d"])
                sig = _option_sig(doc, r)
                lbl_bits = [r["d"]]
                if kind == "date_conflict" and r.get("s"):
                    lbl_bits.append(r["s"])
                if kind == "amount_conflict" and r.get("amt") is not None:
                    lbl_bits.append(f"{r['amt']:,.2f}元")
                if r.get("nature"):
                    lbl_bits.append(r["nature"])
                options.append(
                    dict(
                        sig=sig,
                        label=" · ".join(lbl_bits),
                        doc=r["d"],
                        doc_title=r.get("doc_title") or r["d"],
                        source_ref=_source_ref(doc, r.get("page", 0)) if doc else f"{r['d']}/{r.get('page', 0)}",
                        page=r.get("page", 0),
                        item=r.get("item", ""),
                        sids=list(r.get("sids") or []),
                        regions=list(r.get("regions") or []),
                        q=r.get("q", ""),
                        s=r.get("s", ""),
                        amt=r.get("amt"),
                        nature=r.get("nature", ""),
                    )
                )
        elif kind == "arith_mismatch":
            # 从 arith_mismatches 找到精确算式元数据
            for t in c.get("targets") or []:
                doc = docs_by_id.get(t["doc"])
                sig = _option_sig(doc, dict(d=t["doc"], page=t.get("page", 0), sids=t.get("sids") or [], s="", amt="", nature=c.get("expr", "")))
                options.append(
                    dict(
                        sig=sig,
                        label=f"{t['doc']} · 算式核对",
                        doc=t["doc"],
                        doc_title=t.get("title") or t["doc"],
                        source_ref=_source_ref(doc, t.get("page", 0)) if doc else f"{t['doc']}/{t.get('page', 0)}",
                        page=t.get("page", 0),
                        item=t.get("item", ""),
                        sids=list(t.get("sids") or []),
                        regions=list(t.get("regions") or []),
                        q=c.get("text", ""),
                        s="",
                        amt=None,
                        nature="",
                    )
                )
        t_obj = dict(
            target_key=c.get("id") or f"T-{len(targets) + 1}",
            kind=kind,
            fact_id=fid,
            topic=c.get("topic", ""),
            text=c.get("text", ""),
            expr=c.get("expr", ""),
            expected=c.get("expected"),
            computed=c.get("computed"),
            options=options,
            targets=c.get("targets") or [],
        )
        t_obj["fingerprint"] = _target_fingerprint(case, t_obj)
        targets.append(t_obj)

    for idx, a in enumerate(bundle.get("attention") or [], 1):
        doc = docs_by_id.get(a["d"])
        sref = _source_ref(doc, a.get("page", 0)) if doc else f"{a['d']}/{a.get('page', 0)}"
        sig = _option_sig(doc, dict(d=a["d"], page=a.get("page", 0), sids=a.get("sids") or [], s="", amt="", nature=a.get("title", "")))
        t_obj = dict(
            target_key=f"ATT-{a['d']}-{hashlib.sha256((a['d'] + '|' + a.get('title', '') + '|' + ','.join(a.get('sids') or [])).encode()).hexdigest()[:8]}",
            kind="attention",
            fact_id="",
            title=a.get("title", ""),
            why=a.get("why", ""),
            topic=f"全案待核 · {a.get('title', '')}",
            text=f"{a.get('why', '')}（原文：“{a.get('q', '')[:80]}”）" if a.get("why") else f"原文：“{a.get('q', '')[:80]}”",
            options=[
                dict(
                    sig=sig,
                    label=f"{a['d']} · {a.get('title', '')}",
                    doc=a["d"],
                    doc_title=a.get("doc_title") or a["d"],
                    source_ref=sref,
                    page=a.get("page", 0),
                    item=a.get("item", ""),
                    sids=list(a.get("sids") or []),
                    regions=list(a.get("regions") or []),
                    q=a.get("q", ""),
                    s="",
                    amt=None,
                    nature="",
                )
            ],
            targets=[dict(doc=a["d"], item=a.get("item", ""), title=a.get("doc_title") or a["d"], page=a.get("page", 0), sids=a.get("sids") or [], regions=a.get("regions") or [])],
        )
        t_obj["fingerprint"] = _target_fingerprint(case, t_obj)
        targets.append(t_obj)
    return targets


def _anchor_set(options):
    return {(o.get("source_ref", ""), sid) for o in (options or []) for sid in (o.get("sids") or [""])}


def _match_decision_to_targets(dec, targets):
    """按同类型 + 原件页/span 锚点与争议特征回配当前目标（不依赖 F01/F02 编号）。"""
    kind = dec.get("kind")
    saved_anchors = set(tuple(x) for x in (dec.get("anchors") or []))
    candidates = []
    for t in targets:
        if t["kind"] != kind:
            continue
        if kind == "arith_mismatch":
            if dec.get("expr") and t.get("expr") and dec["expr"] != t["expr"]:
                continue
        if kind == "attention":
            if dec.get("title") and t.get("title") and _norm(dec["title"]) != _norm(t["title"]):
                continue
        cur_anchors = _anchor_set(t.get("options"))
        overlap = saved_anchors & cur_anchors
        if overlap:
            candidates.append((len(overlap), t))
    if not candidates:
        return []
    best_score = max(s for s, _ in candidates)
    return [t for s, t in candidates if s == best_score]


def _all_anchors_live_and_conflict_cleared(case, dec):
    """仅当旧证据原件页与 span 全部可查，且同事实下该类冲突确实不再存在时，才允许标为 resolved。"""
    docs_by_id = {d["id"]: d for d in case.get("docs", [])}
    sref_to_sids = {}
    for d in case.get("docs", []):
        for pg in range(int(d.get("pages") or 1)):
            sref = _source_ref(d, pg)
            sref_to_sids[sref] = {s["id"] for s in (d.get("spans") or []) if s.get("page", 0) == pg}
    saved_anchors = [tuple(x) for x in (dec.get("anchors") or [])]
    if not saved_anchors:
        return False
    for sref, sid in saved_anchors:
        if sref not in sref_to_sids or (sid and sid not in sref_to_sids[sref]):
            return False
    # 检查这些原件锚点是否仍被新 case_facts 覆盖（若模型漏提了这些材料，则归 unmatched，绝不误归档）
    bundle = case.get("case_facts") or {}
    covered_srefs = set()
    for f in bundle.get("facts") or []:
        for r in f.get("recs") or []:
            doc = docs_by_id.get(r["d"])
            if doc:
                covered_srefs.add(_source_ref(doc, r.get("page", 0)))
    needed_srefs = {sref for sref, _ in saved_anchors}
    return bool(needed_srefs) and needed_srefs.issubset(covered_srefs)


def reconcile(case):
    """将持久化 decisions 与当前可裁决目标对齐，返回视图数据（绝不篡改原始 decisions/changes）。"""
    targets = build_decision_targets(case)
    stored = case.get("decisions") or {}
    by_target_key = {}
    stale_list = []
    unmatched_list = []
    resolved_list = []

    for dec_id, dec in stored.items():
        if not isinstance(dec, dict):
            continue
        status = dec.get("status")
        if status == "reverted":
            continue
        matches = _match_decision_to_targets(dec, targets)
        if len(matches) == 1:
            t = matches[0]
            opt_sigs = {o["sig"] for o in t.get("options") or []}
            fp_same = dec.get("fingerprint") == t["fingerprint"]
            chosen_ok = (status != "adopted") or (dec.get("chosen_option_sig") in opt_sigs)
            if fp_same and chosen_ok:
                by_target_key[t["target_key"]] = dict(
                    dec,
                    decision_id=dec_id,
                    state="active",
                    stale=False,
                    stale_reason="",
                )
            else:
                reason = "证据原文或参与项已变动，请复核原裁决" if not fp_same else "原采信记载已变化，请复核"
                entry = dict(dec, decision_id=dec_id, state="stale", stale=True, stale_reason=reason)
                by_target_key[t["target_key"]] = entry
                stale_list.append(entry)
        elif len(matches) > 1:
            entry = dict(
                dec,
                decision_id=dec_id,
                state="stale",
                stale=True,
                stale_reason="存在多项近似冲突目标，无法自动归属，请人工复核",
            )
            stale_list.append(entry)
        else:
            if _all_anchors_live_and_conflict_cleared(case, dec):
                resolved_list.append(dict(dec, decision_id=dec_id, state="resolved"))
            else:
                unmatched_list.append(
                    dict(
                        dec,
                        decision_id=dec_id,
                        state="unmatched",
                        stale=True,
                        stale_reason="本次精读未匹配到原冲突目标（可能漏提或材料变更），未自动归档",
                    )
                )

    enriched = []
    decided_active = 0
    for t in targets:
        d_info = by_target_key.get(t["target_key"])
        if d_info and d_info["state"] == "active":
            decided_active += 1
        enriched.append({**t, "decision": d_info})

    return dict(
        targets=enriched,
        progress=dict(
            total=len(enriched),
            decided=decided_active,
            pending=len(enriched) - decided_active,
            stale=len(stale_list),
            unmatched=len(unmatched_list),
            resolved=len(resolved_list),
        ),
        stale=stale_list,
        unmatched=unmatched_list,
        resolved=resolved_list,
    )


def apply_decision(case, body):
    """在案卷上原子写入一条律师裁决并追加不可变审计流水 changes。"""
    if not isinstance(body, dict):
        raise ValueError("裁决请求格式无效")
    target_key = str(body.get("target_key") or "").strip()
    op = str(body.get("op") or "").strip()  # adopt | confirm | dismiss | revert
    note = str(body.get("note") or "").strip()[:240]
    chosen_sig = str(body.get("chosen_option_sig") or "").strip()

    if op not in ("adopt", "confirm", "dismiss", "revert"):
        raise ValueError("不支持的裁决操作")

    targets = build_decision_targets(case)
    target = next((t for t in targets if t["target_key"] == target_key), None)
    decisions_map = case.setdefault("decisions", {})
    changes_log = case.setdefault("changes", [])

    # 查找已有裁决（支持显式 decision_id 或通过当前 target 回配）
    dec_id = str(body.get("decision_id") or "").strip()
    existing = decisions_map.get(dec_id) if dec_id else None
    if not existing and target:
        for k, v in decisions_map.items():
            if not isinstance(v, dict):
                continue
            matches = _match_decision_to_targets(v, [target])
            if len(matches) == 1:
                dec_id = k
                existing = v
                break

    if op == "revert":
        if not existing:
            raise ValueError("未找到可撤销的已有裁决")
        before_status = existing.get("status", "")
        before_opt = existing.get("chosen_option_sig", "")
        existing["status"] = "reverted"
        existing["reverted_at"] = datetime.now().isoformat(timespec="seconds")
        changes_log.append(
            dict(
                at=existing["reverted_at"],
                case_version=case.get("version", 1),
                op="revert",
                decision_id=dec_id,
                kind=existing.get("kind", ""),
                before_status=before_status,
                after_status="reverted",
                before_option=before_opt,
                after_option="",
                fingerprint=existing.get("fingerprint", ""),
                note=note,
            )
        )
        return dec_id, existing

    if not target:
        raise ValueError("目标待核项已变化，请刷新页面后重试")
    if body.get("fingerprint") and body["fingerprint"] != target["fingerprint"]:
        raise ValueError("目标证据内容已变动，请刷新页面复核后再裁决")

    chosen_opt = None
    if op == "adopt":
        chosen_opt = next((o for o in target["options"] if o["sig"] == chosen_sig), None)
        if not chosen_opt:
            raise ValueError("所选采信记载不在当前目标选项中")

    status_map = {"adopt": "adopted", "confirm": "confirmed", "dismiss": "dismissed"}
    new_status = status_map[op]
    now = datetime.now().isoformat(timespec="seconds")
    anchors = sorted(_anchor_set(target["options"]))
    if not dec_id:
        seed = f"{target['kind']}|{anchors}|{target.get('expr', '')}|{target.get('title', '')}"
        dec_id = "DEC-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]

    before_status = existing.get("status", "") if existing else ""
    before_opt = existing.get("chosen_option_sig", "") if existing else ""
    record = dict(
        id=dec_id,
        kind=target["kind"],
        topic=target["topic"],
        title=target.get("title", ""),
        expr=target.get("expr", ""),
        status=new_status,
        chosen_option_sig=chosen_opt["sig"] if chosen_opt else "",
        chosen_label=chosen_opt["label"] if chosen_opt else "",
        chosen_doc=chosen_opt["doc"] if chosen_opt else "",
        note=note,
        anchors=[list(a) for a in anchors],
        fingerprint=target["fingerprint"],
        decided_at=now,
        decided_version=case.get("version", 1),
    )
    decisions_map[dec_id] = record
    changes_log.append(
        dict(
            at=now,
            case_version=case.get("version", 1),
            op=op,
            decision_id=dec_id,
            kind=target["kind"],
            before_status=before_status,
            after_status=new_status,
            before_option=before_opt,
            after_option=record["chosen_option_sig"],
            fingerprint=target["fingerprint"],
            note=note,
        )
    )
    return dec_id, record
