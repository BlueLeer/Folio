"""可追溯的会话级聊天/短信陈述梳理（按会话归组 + 全量窗口分批流式推理 + 防幻觉铁闸）。

原则：
1. 原始聊天/短信消息全部保留，本模块仅生成带跨图锚点（doc/page/item/sids/regions）的陈述梳理。
2. 按会话（Conversation）归组处理，绝不跨会话合并；群聊中绝不按“同侧”盲目合并不同发言人。
3. 彻底取消全卷 [:40] 硬截断，全量按动态窗口分批流式推理；严格只接受当前批次发送的编号。
4. 禁止把自述、请求或办理中升级为已证实或已办成；原消息删改后关联摘要自动重建或失效，不留脏正文。
"""

import hashlib
import re
from difflib import SequenceMatcher
from pathlib import Path

from folio.ai import runner as ai_runner

ALLOWED_KINDS = ("自述", "请求", "办理中", "约定", "核对", "其他")
KIND_ALIASES = {
    "陈述": "自述",
    "单方陈述": "自述",
    "自称": "自述",
    "申请": "请求",
    "催告": "请求",
    "催要": "请求",
    "进展": "办理中",
    "处理中": "办理中",
    "承诺": "约定",
    "安排": "约定",
    "确认": "核对",
}
FORBIDDEN_UPGRADE = re.compile(
    r"已证实|证实|已办成|已办完|已办理完毕|已认定|构成工伤|认定工伤|"
    r"属实|自认|违约|违法|恶意|承担责任|确系|必然|证明已经|确认构成"
)
NEGATION = re.compile(r"尚未|并未|没有|还没|未曾|不予|不是|不能|未|没|不")
IN_PROGRESS_SRC = re.compile(r"正在|办理中|在办|申报|申请|帮我|帮忙|麻烦|请")
DONE_UPGRADE = re.compile(r"已办成|已办完|已办理|已申报|办好了|完成了|已经办好")
SMALL_TALK = re.compile(r"^(?:好的|好吧|好|嗯|嗯嗯|收到|OK|ok|谢谢|感谢|明白|了解|知道了|是的|对|可以|没问题|行|哦|哈哈)+[。！!~～]*$")
NOISE_MSG = re.compile(
    r"邀请.{1,30}加入了群聊|已回收一[则則]讯?息?|撤回了一条消息|對方正在通話|对方正在通话|通話時長|通话时长|"
    r"^(?:[cC]\.?\s*)?(?:微信[电電][脑腦]版|微佳雷腦版|\d+(?:\.\d+)?\s*[KMG]B)$",
    re.I,
)
FILE_CARD_ONLY = re.compile(
    r"^(?:[\u4e00-\u9fffA-Za-z0-9._（）()\- ]+\.(?:pdf|pd|docx?|xlsx?|pptx?|zip|rar|jpg|png)\s*(?:\d+(?:\.\d+)?\s*[KMG]B)?[；;\s]*)+$",
    re.I,
)
DEFAULT_UNKNOWN = "发言人身份、精确发送日期及陈述内容是否属实待核。"
UNKNOWN_BY_KIND = {
    "办理中": "发言人身份、具体日期及办理结果待核。",
    "请求": "发言人身份、具体日期及对方是否受理待核。",
    "约定": "发言人身份、具体日期及后续是否履行待核。",
}


def _norm(s):
    return re.sub(r"\s+", "", s or "")


def _fallback_conv_meta(d):
    """兼容旧案卷（未存 doc['conversation']）：直接提取轻量会话归组信息。"""
    meta = d.get("conversation")
    if isinstance(meta, dict) and meta.get("key"):
        return meta
    stem = Path(d.get("filename", "")).stem
    stem_clean = re.sub(r"^(?:和|微信|截图|聊天记录|z)+", "", stem)
    stem_clean = re.sub(r"[-_、\d]+$", "", stem_clean).strip()
    title = stem_clean or d.get("title") or d.get("id", "")
    is_group = bool(re.search(r"群|[（(]\d+人?[）)]", title))
    key = re.sub(r"[\s：:（）()\-_]+", "", title).lower() or d.get("id", "")
    return dict(
        channel="wechat",
        type="group" if is_group else "direct",
        title=title,
        raw_header="",
        key=f"wechat:{key}",
    )


def _doc_has_chat_page(d):
    if d.get("ignored"):
        return False
    if d.get("profile") == "chat":
        return True
    profs = d.get("profiles") or {}
    return any(v == "chat" for v in profs.values())


def collect_messages(case):
    """按材料与页序收集全部未标疑的对话原消息（兼容混合合并材料中的逐页 chat），赋全局序号 1..N。"""
    out = []
    for d in case.get("docs", []):
        if not _doc_has_chat_page(d):
            continue
        meta = _fallback_conv_meta(d)
        for it in d.get("items", []):
            if not str(it.get("code", "")).startswith("msg:") or it.get("status") == "doubtful":
                continue
            vals = it.get("values") or {}
            raw = (vals.get("message") or it.get("text") or "").strip().strip("“”\"'")
            if not raw:
                continue
            sids = list(it.get("sids") or ([it["sid"]] if it.get("sid") else []))
            regions = list(it.get("regions") or ([it["box"]] if it.get("box") else []))
            speaker = (
                vals.get("speaker")
                or next((s.get("bubble") for s in d.get("spans", []) if s["id"] in sids and s.get("bubble")), "")
                or "未分侧"
            )
            out.append(
                dict(
                    num=len(out) + 1,
                    doc=d["id"],
                    title=d.get("title", d["id"]),
                    page=it.get("page", 0),
                    item=it["id"],
                    speaker=speaker,
                    speaker_label=vals.get("speaker_label") or "",
                    time_label=vals.get("time_label") or "",
                    text=raw,
                    key=bool(it.get("key")),
                    meta_noise=bool(vals.get("meta_noise")) or bool(NOISE_MSG.search(_norm(raw))),
                    noise_kind=vals.get("noise_kind") or "",
                    sids=sids,
                    regions=regions,
                    conversation_key=vals.get("conversation_key") or meta["key"],
                    conversation_title=vals.get("conversation_title") or meta["title"],
                    conversation_type=vals.get("conversation_type") or meta["type"],
                    channel=meta.get("channel", "wechat"),
                )
            )
    return out


def _fuzzy_merge_keys(msgs):
    """归并顶部标题因 OCR 抖动（1-2 字误差）裂开的同一会话，优先归入出现次数最多的规范标题。"""
    freq = {}
    meta_by_key = {}
    for m in msgs:
        k = m["conversation_key"]
        freq[k] = freq.get(k, 0) + 1
        meta_by_key.setdefault(k, (m["channel"], m["conversation_title"], m["conversation_type"]))
    # 按出现频次降序选规范键
    ordered = sorted(freq, key=lambda k: (-freq[k], len(k)))
    canon = []
    mapping = {}
    for k in ordered:
        ch, title, ctype = meta_by_key[k]
        body = k.split(":", 1)[1] if ":" in k else k
        matched = None
        if len(body) >= 4:
            for ck in canon:
                c_ch, _, _ = meta_by_key[ck]
                if c_ch != ch:
                    continue
                c_body = ck.split(":", 1)[1] if ":" in ck else ck
                if len(c_body) >= 4 and SequenceMatcher(None, body, c_body).ratio() >= 0.78:
                    matched = ck
                    break
        if matched:
            mapping[k] = matched
        else:
            canon.append(k)
            mapping[k] = k
    return mapping, meta_by_key


def group_conversations(case):
    """按会话归组全卷对话消息，归并 OCR 标题抖动，绝不把不同对象/不同群聊混为一谈。"""
    msgs = collect_messages(case)
    key_map, meta_by_key = _fuzzy_merge_keys(msgs)
    groups = {}
    order = []
    for m in msgs:
        k = key_map.get(m["conversation_key"], m["conversation_key"])
        _, canon_title, canon_type = meta_by_key[k]
        if k not in groups:
            cid = "C-" + hashlib.sha256(k.encode()).hexdigest()[:10]
            groups[k] = dict(
                id=cid,
                key=k,
                title=canon_title,
                type=canon_type,
                channel=m["channel"],
                docs=[],
                messages=[],
            )
            order.append(k)
        g = groups[k]
        # 若同会话任一页明确识别为群聊，沿用 group 防误合并
        if m["conversation_type"] == "group":
            g["type"] = "group"
        if m["doc"] not in g["docs"]:
            g["docs"].append(m["doc"])
        # 会话内编号从 1 递增，供批次严格校验
        m_copy = dict(
            m,
            conversation_key=k,
            conversation_title=g["title"],
            conversation_type=g["type"],
            conv_num=len(g["messages"]) + 1,
            conversation_id=g["id"],
        )
        g["messages"].append(m_copy)
    return [groups[k] for k in order]


def window_batches(msgs, max_msgs=20, max_chars=2200, overlap=2):
    """动态窗口切分：按条数与总字数双上限分批，相邻批保留少量上下文重叠。"""
    if not msgs:
        return []
    out = []
    i = 0
    n = len(msgs)
    while i < n:
        j = i
        chars = 0
        while j < n and (j - i) < max_msgs:
            ln = len(msgs[j]["text"][:160]) + 24
            if j > i and chars + ln > max_chars:
                break
            chars += ln
            j += 1
        out.append(msgs[i:j])
        if j >= n:
            break
        step = max(1, (j - i) - overlap)
        i += step
    return out


def _infer_kind(text):
    if re.search(r"麻烦|帮我|帮忙|请求|请.*报|请.*申报|申请|请于|请按时", text):
        return "请求"
    if re.search(r"正在|办理中|在办|在帮|给你弄|给你办|正在办|审核", text):
        return "办理中"
    if re.search(r"明天|下周|月底|之前|到时候|如.*再|将于", text):
        return "约定"
    return "自述"


def _autofix_ids(raw_ids, valid_nums):
    if isinstance(raw_ids, (int, str)):
        raw_ids = [raw_ids]
    if not isinstance(raw_ids, list):
        return []
    out = []
    for x in raw_ids:
        s = str(x).strip()
        if re.fullmatch(r"\d{1,5}", s):
            n = int(s)
            if n in valid_nums and n not in out:
                out.append(n)
    return out


def _autofix_kind(raw_kind, source_text):
    k = str(raw_kind or "").strip()
    k = KIND_ALIASES.get(k, k)
    return k if k in ALLOWED_KINDS else _infer_kind(source_text)


def _has_lexical_overlap(topic, source_text):
    a, b = _norm(topic), _norm(source_text)
    if not a or not b:
        return False
    chunks = re.findall(r"[\u4e00-\u9fff0-9]{2,}", a)
    if not chunks:
        return any(ch in b for ch in a if "\u4e00" <= ch <= "\u9fff")
    for ch in chunks:
        for i in range(len(ch) - 1):
            if ch[i : i + 2] in b:
                return True
    return False


def _fails_guard(topic, source_text):
    if not topic or len(topic) < 4 or len(topic) > 48:
        return "length"
    if FORBIDDEN_UPGRADE.search(topic):
        return "forbidden_upgrade"
    if NEGATION.search(source_text) and not NEGATION.search(topic):
        return "negation_dropped"
    if (
        IN_PROGRESS_SRC.search(source_text)
        and not DONE_UPGRADE.search(source_text)
        and DONE_UPGRADE.search(topic)
    ):
        return "status_upgraded"
    if not _has_lexical_overlap(topic, source_text):
        return "ungrounded"
    return ""


def _build_entry(
    selected_msgs,
    kind,
    topic,
    unknown,
    fallback,
    guard_reason="",
    conversation_id="",
    conversation_title="",
    conversation_type="direct",
):
    speaker = selected_msgs[0]["speaker"]
    quote_joined = "；".join(m["text"] for m in selected_msgs)
    unknown_clean = UNKNOWN_BY_KIND.get(kind, DEFAULT_UNKNOWN)
    if fallback:
        text = f"{speaker}发言者称：“{quote_joined}”。{unknown_clean}"
    else:
        body = topic.rstrip("。")
        prefix = "" if body.startswith((speaker, "左侧", "右侧", "未分侧")) else f"{speaker}发言者"
        text = f"{prefix}{body}（原话：“{quote_joined}”）。{unknown_clean}"
    display_topic = f"{speaker}{kind}"
    anchors = [
        dict(
            doc=m["doc"],
            page=m["page"],
            item=m["item"],
            title=m["title"],
            speaker=m["speaker"],
            time_label=m["time_label"],
            sids=m["sids"],
            regions=m["regions"],
            quote=m["text"],
        )
        for m in selected_msgs
    ]
    token = "|".join(f"{a['doc']}:{a['item']}" for a in anchors)
    return dict(
        id=hashlib.sha256(token.encode()).hexdigest()[:16],
        conversation_id=conversation_id or selected_msgs[0].get("conversation_id", ""),
        conversation_title=conversation_title or selected_msgs[0].get("conversation_title", ""),
        conversation_type=conversation_type or selected_msgs[0].get("conversation_type", "direct"),
        speaker=speaker,
        kind=kind,
        topic=display_topic,
        text=text,
        unknown=unknown_clean,
        fallback=fallback,
        guard_reason=guard_reason,
        anchors=anchors,
    )


def validate_and_build(
    batch_msgs,
    ai_result,
    conversation_type="direct",
    conversation_id="",
    conversation_title="",
    id_field="num",
):
    """校验单批模型返回的受控陈述 JSON：严格限定为本批发送编号，群聊防不同人误合并。"""
    if not batch_msgs or not isinstance(ai_result, dict):
        return []
    raw_claims = ai_result.get("claims")
    if not isinstance(raw_claims, list):
        return []
    by_num = {m[id_field]: m for m in batch_msgs}
    valid_nums = set(by_num)
    built = []
    seen_items = set()
    for raw in raw_claims[:8]:
        if not isinstance(raw, dict):
            continue
        ids = _autofix_ids(raw.get("ids"), valid_nums)
        if not ids:
            continue
        selected = [by_num[n] for n in ids]
        # 绝不跨会话合并
        first_conv = selected[0].get("conversation_key", "")
        selected = [m for m in selected if m.get("conversation_key", "") == first_conv]
        # 绝不混放不同发言侧
        primary_speaker = selected[0]["speaker"]
        selected = [m for m in selected if m["speaker"] == primary_speaker]
        # 群聊中左侧可能有多位不同成员，未确认同一发言人时禁止按“同侧”盲目合并
        if conversation_type == "group" and primary_speaker == "左侧" and len(selected) > 1:
            lbl0 = selected[0].get("speaker_label") or ""
            if not lbl0 or any((m.get("speaker_label") or "") != lbl0 for m in selected[1:]):
                selected = selected[:1]
        if not selected:
            continue
        key_sig = tuple((m["doc"], m["item"]) for m in selected)
        if key_sig in seen_items:
            continue
        seen_items.add(key_sig)
        source_text = "；".join(m["text"] for m in selected)
        if len(_norm(source_text)) < 6 or SMALL_TALK.fullmatch(_norm(source_text)):
            continue
        kind = _autofix_kind(raw.get("kind"), source_text)
        topic = re.sub(r"\s+", "", str(raw.get("topic") or "")).strip("：:，,。.")
        reason = _fails_guard(topic, source_text)
        built.append(
            _build_entry(
                selected,
                kind=kind,
                topic=topic,
                unknown=raw.get("unknown"),
                fallback=bool(reason),
                guard_reason=reason,
                conversation_id=conversation_id,
                conversation_title=conversation_title,
                conversation_type=conversation_type,
            )
        )
    return built


def _is_substantive(m):
    if m.get("meta_noise"):
        return False
    t = _norm(m["text"])
    if len(t) < 6 or SMALL_TALK.fullmatch(t) or NOISE_MSG.search(t) or FILE_CARD_ONLY.fullmatch(t):
        return False
    return bool(m.get("key")) or len(t) >= 10


def _merge_same_doc_messages(msgs, conv_type):
    grouped = []
    for m in msgs:
        can_join = (
            grouped
            and grouped[-1][0]["doc"] == m["doc"]
            and grouped[-1][0]["speaker"] == m["speaker"]
            and not (conv_type == "group" and m["speaker"] == "左侧")
        )
        if can_join:
            grouped[-1].append(m)
        else:
            grouped.append([m])
    return grouped


def ensure_key_coverage(conv_msgs, claims, conv_type="direct", conv_id="", conv_title="", max_backfill=4):
    """会话级覆盖守卫：防止小模型漏选关键陈述；大卷按信息量挑最实质的未覆盖原话补齐。"""
    covered = {(a["doc"], a["item"]) for cl in claims for a in cl.get("anchors") or []}
    missing = [m for m in conv_msgs if _is_substantive(m) and (m["doc"], m["item"]) not in covered]
    if not missing:
        return claims
    # 优先补齐标记为 key 且字数更完整的陈述，避免大卷里塞入几十条琐碎消息
    missing.sort(key=lambda m: (not m.get("key"), -len(_norm(m["text"]))))
    picked = sorted(missing[: max_backfill * 2], key=lambda m: m.get("conv_num", m["num"]))
    grouped = _merge_same_doc_messages(picked, conv_type)[:max_backfill]
    out = list(claims)
    for grp in grouped:
        joined = "；".join(x["text"] for x in grp)
        out.append(
            _build_entry(
                grp,
                kind=_infer_kind(joined),
                topic="",
                unknown=DEFAULT_UNKNOWN,
                fallback=True,
                guard_reason="coverage_backfill",
                conversation_id=conv_id,
                conversation_title=conv_title,
                conversation_type=conv_type,
            )
        )
    return out


def rule_fallback(msgs, conv_type="direct", conv_id="", conv_title="", max_items=4):
    """确定性按实质原话构造可追溯陈述（单会话内，不跨会话、不跨群聊左成员合并）。"""
    if not msgs:
        return []
    picked = [m for m in msgs if _is_substantive(m)]
    if not picked:
        picked = [m for m in msgs if len(_norm(m["text"])) >= 6][:max_items]
    picked.sort(key=lambda m: (not m.get("key"), -len(_norm(m["text"]))))
    top = sorted(picked[: max_items * 2], key=lambda m: m.get("conv_num", m["num"]))
    grouped = _merge_same_doc_messages(top, conv_type)[:max_items]
    out = []
    for grp in grouped:
        joined = "；".join(x["text"] for x in grp)
        out.append(
            _build_entry(
                grp,
                kind=_infer_kind(joined),
                topic="",
                unknown=DEFAULT_UNKNOWN,
                fallback=True,
                guard_reason="rule_fallback",
                conversation_id=conv_id,
                conversation_title=conv_title,
                conversation_type=conv_type,
            )
        )
    return out


def summarize(case, use_ai=True, model_dir=None, cues=None, on_progress=None):
    """按会话归组、全量窗口分批流式梳理全部聊天与短信截图，失败或漏选自动补齐。

    可选接入 Stage-1 结构化待核线索 cues（每条均带出处与待核状态），同时保留独立于线索的覆盖补齐通道防偏见。
    """
    convs = group_conversations(case)
    if not convs:
        return []

    cue_list = cues if cues is not None else (case.get("auto_cues") or [])
    cue_brief = [
        {"出处": c.get("doc", ""), "状态": c.get("source_status", "待核"), "线索": c.get("cue", "")[:90]}
        for c in cue_list[:6]
        if c.get("cue")
    ]

    # 收集全卷所有会话的动态窗口批次，一次性流式交给本地模型进程（只加载一次权重）
    jobs = []
    job_meta = []
    use_model = use_ai and ai_runner.available(model_dir)
    if use_model:
        brief = (case.get("brief") or "")[:600]
        for conv in convs:
            substantive = [
                m
                for m in conv["messages"]
                if not m.get("meta_noise")
                and len(_norm(m["text"])) >= 5
                and not SMALL_TALK.fullmatch(_norm(m["text"]))
                and not NOISE_MSG.search(_norm(m["text"]))
            ]
            if not substantive:
                continue
            for batch in window_batches(substantive, max_msgs=20, max_chars=2200, overlap=2):
                job = {
                    "任务": "聊天梳理",
                    "会话": conv["title"],
                    "类型": "群聊" if conv["type"] == "group" else ("短信" if conv["type"] == "sms" else "单聊"),
                    "案情": brief,
                    "消息": [
                        {
                            "id": m["conv_num"],
                            "材料": m["doc"],
                            "侧别": m["speaker"],
                            "时间": m["time_label"],
                            "原话": m["text"][:160],
                        }
                        for m in batch
                    ],
                }
                if cue_brief:
                    job["核查线索"] = cue_brief
                jobs.append(job)
                job_meta.append((conv, batch))

    answers = ai_runner.run_jobs(jobs, model_dir=model_dir, on_progress=on_progress) if jobs else []

    by_conv = {conv["id"]: [] for conv in convs}
    seen_by_conv = {conv["id"]: set() for conv in convs}
    for (conv, batch), ans in zip(job_meta, answers):
        if not ans:
            continue
        built = validate_and_build(
            batch,
            ans,
            conversation_type=conv["type"],
            conversation_id=conv["id"],
            conversation_title=conv["title"],
            id_field="conv_num",
        )
        for cl in built:
            sig = tuple((a["doc"], a["item"]) for a in cl["anchors"])
            if sig not in seen_by_conv[conv["id"]]:
                seen_by_conv[conv["id"]].add(sig)
                by_conv[conv["id"]].append(cl)

    all_claims = []
    for conv in convs:
        claims = by_conv[conv["id"]]
        if claims:
            claims = ensure_key_coverage(
                conv["messages"],
                claims,
                conv_type=conv["type"],
                conv_id=conv["id"],
                conv_title=conv["title"],
                max_backfill=2 if len(convs) > 2 else 4,
            )
        else:
            claims = rule_fallback(
                conv["messages"],
                conv_type=conv["type"],
                conv_id=conv["id"],
                conv_title=conv["title"],
                max_items=2 if len(convs) > 2 else 4,
            )
        all_claims.extend(claims)
    return all_claims


def live_claims(case):
    """核对持久化 chat_claims 与当前原话的一致性：部分锚点失效时重建正文，全部失效则剔除。"""
    docs = {d["id"]: d for d in case.get("docs", []) if _doc_has_chat_page(d)}
    if not docs:
        return []
    saved = case.get("chat_claims")
    if not saved:
        if len(docs) >= 2:
            out = []
            for conv in group_conversations(case):
                out.extend(
                    rule_fallback(
                        conv["messages"],
                        conv_type=conv["type"],
                        conv_id=conv["id"],
                        conv_title=conv["title"],
                        max_items=2 if len(docs) > 4 else 4,
                    )
                )
            return out
        return []

    out = []
    for cl in saved:
        orig_anchors = cl.get("anchors") or []
        valid_anchors = []
        for a in orig_anchors:
            d = docs.get(a.get("doc"))
            if not d:
                continue
            it = next((x for x in d.get("items", []) if x["id"] == a.get("item")), None)
            if not it or it.get("status") == "doubtful":
                continue
            cur_msg = ((it.get("values") or {}).get("message") or it.get("text") or "").strip("“”\"' ")
            if a.get("quote") and _norm(cur_msg) != _norm(a["quote"]):
                continue
            valid_anchors.append(
                dict(
                    a,
                    title=d.get("title", d["id"]),
                    page=it.get("page", a.get("page", 0)),
                    sids=list(it.get("sids") or ([it["sid"]] if it.get("sid") else [])),
                    regions=list(it.get("regions") or ([it["box"]] if it.get("box") else [])),
                    quote=cur_msg,
                )
            )
        if not valid_anchors:
            continue
        # 若原多条锚点中部分被删/修改，绝不残留旧摘要正文，改为用剩余有效原话重建
        if len(valid_anchors) < len(orig_anchors):
            speaker = valid_anchors[0].get("speaker") or cl.get("speaker") or "未分侧"
            quote_joined = "；".join(a["quote"] for a in valid_anchors)
            kind = cl.get("kind") or _infer_kind(quote_joined)
            unknown_clean = UNKNOWN_BY_KIND.get(kind, DEFAULT_UNKNOWN)
            out.append(
                dict(
                    cl,
                    speaker=speaker,
                    kind=kind,
                    topic=f"{speaker}{kind}",
                    text=f"{speaker}发言者称：“{quote_joined}”。{unknown_clean}",
                    unknown=unknown_clean,
                    fallback=True,
                    guard_reason="partial_anchor_invalidated",
                    anchors=valid_anchors,
                )
            )
        else:
            out.append(dict(cl, anchors=valid_anchors))
    return out


def sync_chat_keys(case):
    """用会话级 chat_claims 锚点安全反标单张聊天图的重点标记（免去单图重复 LLM 推理）。

    守卫（防破坏人工标记与上下文）：
    1. 绝不改动用户 pinned=True 或 edited=True 的条目；
    2. 某图有命中的实质锚点时，同时保留其紧邻短答（如“医院/下午回来”）与同屏转账卡片为重点；
    3. 某图未命中任何锚点（如批次失败或无长陈述）时，保留原有规则重点，绝不清空。
    """
    claims = live_claims(case)
    anchored = {}
    for cl in claims:
        for a in cl.get("anchors") or []:
            anchored.setdefault(a["doc"], set()).add(a["item"])
    for d in case.get("docs", []):
        if not _doc_has_chat_page(d):
            continue
        hits = anchored.get(d["id"])
        if not hits:
            continue
        items = d.get("items", [])
        # 计算需要连带保留上下文的索引：命中锚点本身 + 紧随其后的同时间/简短答复 + 同屏转账卡片
        keep_ids = set(hits)
        for idx, it in enumerate(items):
            code = str(it.get("code") or "")
            if code.startswith("transfer:"):
                keep_ids.add(it["id"])
            if it["id"] in hits:
                # 向后看最多 2 条紧邻短答（同时间段或简短回复），避免把“工伤申报→医院/下午回来”拆散
                base_tl = (it.get("values") or {}).get("time_label") or ""
                for nxt in items[idx + 1 : idx + 3]:
                    if not str(nxt.get("code") or "").startswith("msg:"):
                        continue
                    nvals = nxt.get("values") or {}
                    if nvals.get("meta_noise"):
                        continue
                    ntxt = _norm(nvals.get("message") or nxt.get("text") or "")
                    if len(ntxt) <= 12 and (not base_tl or nvals.get("time_label") == base_tl):
                        keep_ids.add(nxt["id"])
        for it in items:
            if it.get("pinned") or it.get("edited"):
                continue
            vals = it.get("values") or {}
            if vals.get("meta_noise"):
                it["key"] = False
                it["ai_selected"] = False
                continue
            selected = it["id"] in keep_ids
            it["key"] = selected
            it["ai_selected"] = it["id"] in hits
        d["reader"] = "qwen" if any(not cl.get("fallback") for cl in claims) else d.get("reader", "layout")


def _claim_display_priority(cl, cue_keywords):
    """为核查区 12 个展示位排优先级：实质争议/履职长陈述优先于极短寒暄或琐碎单句，且保留反证/非线索实质陈述。"""
    quotes = " ".join(a.get("quote", "") for a in (cl.get("anchors") or []))
    qlen = len(_norm(quotes))
    score = 0
    if not cl.get("fallback"):
        score += 4
    if qlen >= 18:
        score += 5
    elif qlen < 10:
        score -= 6
    if any(kw and kw in quotes for kw in cue_keywords):
        score += 4
    # 含业务实质动作/金额/时间/机构词（独立于线索，保证反证与履职记录靠前）
    if re.search(r"审批|备案|审核|提交|盖章|签字|罚款|卷宗|报建|抵押|产调|工资|报销|工伤|骨折|医院|受理|不通过|缺勤|请假|会议|通知|垫付|\d+万|\d{3,}", quotes):
        score += 5
    return score


def audit_claims(case, max_display=12):
    """供材料核查页展示：后台全会话覆盖，前台按会话均衡轮询展示，单会话内优先展示高信息量陈述。"""
    claims = live_claims(case)
    if not claims:
        return []
    cue_keywords = [
        kw
        for c in (case.get("auto_cues") or [])
        for kw in (c.get("keywords") or [])
        if isinstance(kw, str) and len(kw) >= 2
    ]
    by_conv = {}
    conv_order = []
    for cl in claims:
        cid = cl.get("conversation_id") or cl.get("conversation_title") or "default"
        if cid not in by_conv:
            by_conv[cid] = []
            conv_order.append(cid)
        by_conv[cid].append(cl)
    for cid in conv_order:
        by_conv[cid].sort(key=lambda cl: -_claim_display_priority(cl, cue_keywords))
    show_conv = len(conv_order) > 1
    picked = []
    round_idx = 0
    while len(picked) < max_display:
        added = False
        for cid in conv_order:
            lst = by_conv[cid]
            if round_idx < len(lst):
                picked.append(dict(lst[round_idx], show_conv=show_conv))
                added = True
                if len(picked) >= max_display:
                    break
        if not added:
            break
        round_idx += 1
    return picked
