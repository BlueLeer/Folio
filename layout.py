"""通用版面阅读单元层（spans → blocks）。

只使用跨案通用的排版几何与中文/西文标点、条款编号规则，不含任何案由或业务关键词。
底层 OCR 行（spans）保持独立不变，blocks 仅作为派生的阅读与高亮单元，保留全部 sids 与 regions。
"""

import hashlib
import re
from statistics import median

PAGE_NO = re.compile(
    r"^(?:第\s*0*\d{1,3}\s*页(?:\s*[/，,共]\s*0*\d{1,3}\s*页?)?|[-—–]?\s*0*\d{1,3}\s*[-—–]?|\d{1,3}\s*/\s*\d{1,3}|Page\s*\d+(?:\s*of\s*\d+)?)$",
    re.I,
)
CLAUSE_START = re.compile(
    r"^(?:第[一二三四五六七八九十百千万\d]+[条款项章节]|"
    r"[一二三四五六七八九十]+[、.．]|"
    r"[（(][一二三四五六七八九十\d]+[）)]|"
    r"\d{1,2}[、.．](?!\d)|"
    r"[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]|"
    r"注[：:]|附[：:]|特别提示[：:]|特此通知)"
)
SENT_END = ("。", "！", "？", "!", "?")
OPEN_END = ("，", "、", "；", "：", ",", ";", ":")
KV_LINE = re.compile(r"^[^：:，,。]{1,12}[：:]\s*\S+")
DIALOG_HEAD = re.compile(
    r"^(?:(?:19|20)\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?\s+\d{1,2}[:：]\d{2}|"
    r"(?:(?:\d{4}年)?\d{1,2}月\d{1,2}日|昨天|今天|星期[一二三四五六日天]|周[一二三四五六日天])?\s*(?:上午|下午|凌晨|晚上)?\s*\d{1,2}:\d{2}$)"
)


def _compact(s):
    return re.sub(r"\s+", "", s or "")


def _join_texts(parts):
    out = ""
    for p in parts:
        t = (p or "").strip()
        if not t:
            continue
        if not out:
            out = t
            continue
        # 英文或数字首尾相接时补一个空格，中文断行直接无缝拼接
        if re.search(r"[A-Za-z0-9]$", out) and re.match(r"^[A-Za-z0-9]", t):
            out += " " + t
        else:
            out += t
    return out


def _is_centered(box):
    if not box:
        return False
    x, _, w, _ = box
    cx = x + w / 2
    return 0.35 <= cx <= 0.65 and x > 0.14 and (x + w) < 0.86


def _is_short_heading(s, med_h):
    t = _compact(s["text"])
    if not t or len(t) > 22:
        return False
    if t.endswith(OPEN_END) or t.endswith(SENT_END):
        return False
    box = s.get("box")
    if not box:
        return len(t) <= 14 and not re.search(r"[，,。；;]", t)
    big_font = med_h > 0 and box[3] > med_h * 1.28
    return _is_centered(box) or (big_font and len(t) <= 18)


def _can_merge(prev_group, nxt, body_left, body_right, med_h):
    prev = prev_group[-1]
    pt = prev["text"].strip()
    nt = nxt["text"].strip()
    pc, nc = _compact(pt), _compact(nt)
    if not pc or not nc:
        return False
    # 页码与对话行首不参与段落拼接
    if PAGE_NO.fullmatch(pc) or PAGE_NO.fullmatch(nc):
        return False
    if DIALOG_HEAD.match(nc) or DIALOG_HEAD.match(pc):
        return False
    # 独立短标题前后不拼接
    if len(prev_group) == 1 and _is_short_heading(prev, med_h):
        return False
    if _is_short_heading(nxt, med_h):
        return False
    # 句末标点收段
    if pc.endswith(SENT_END):
        return False
    # 条款号/列表项必起新段
    if CLAUSE_START.match(nc):
        return False
    # 独立短键值对不拼接成一段（如 甲方名称：xxx / 订单编号：xxx）
    if len(prev_group) == 1 and KV_LINE.match(pt) and len(pc) <= 26 and not pc.endswith(("，", "、", "：")):
        pb = prev.get("box")
        if not pb or (pb[0] + pb[2]) < body_right - 0.10:
            return False
    if KV_LINE.match(nt) and len(nc) <= 26 and not pc.endswith(("，", "、")):
        nb = nxt.get("box")
        if not nb or (nb[0] + nb[2]) < body_right - 0.10:
            return False

    pb, nb = prev.get("box"), nxt.get("box")
    if pb and nb:
        # 水平完全不重叠（多栏/表格左右列）不拼接
        px0, py0, pw, ph = pb
        nx0, ny0, nw, nh = nb
        px1, py1 = px0 + pw, py0 + ph
        nx1, ny1 = nx0 + nw, ny0 + nh
        if nx1 <= px0 + 0.01 or px1 <= nx0 + 0.01:
            return False
        # 竖直间距过大（空行/新段）不拼接
        dy = ny0 - py1
        if dy < -max(ph, nh) * 0.6 or dy > max(med_h * 1.45, 0.028):
            return False
        # 下一行明显首行缩进（新段开头）且上一行未触及右边栏时断开
        if (nx0 - body_left) > max(0.035, med_h * 1.2) and px1 < body_right - 0.08:
            return False
        # 上一行右边界远小于正文右边界且字数很少（明显手动换行短行），除非以逗号/冒号未完结
        if px1 < body_right - 0.22 and len(pc) < 12 and not pc.endswith(OPEN_END):
            return False
        # 字号突变（如标题与正文）不拼接
        if ph > 0 and nh > 0 and max(ph, nh) / min(ph, nh) > 1.55:
            return False
    else:
        # 无坐标回退：仅按 NLV reflow 规则（上一行至少 12 字且未句末收尾）
        if len(pc) < 12:
            return False
    return True


def group_blocks(spans, page=None):
    """将同一页的 OCR 文字行聚合成自然段/标题/短行块。

    输入 spans：单页（或同页子集）的 span 列表。
    返回 blocks 列表，每项含 id, kind, page, sid, sids, box, regions, text。
    """
    rows = [s for s in spans if (page is None or s.get("page") == page) and _compact(s.get("text"))]
    if not rows:
        return []
    boxes = [s["box"] for s in rows if s.get("box") and s["box"][2] > 0 and s["box"][3] > 0]
    med_h = median([b[3] for b in boxes]) if boxes else 0.02
    # 正文左右边界：取较长行（排除短标题和页眉页码）的分位参考
    long_boxes = [s["box"] for s in rows if s.get("box") and len(_compact(s["text"])) >= 12]
    ref_boxes = long_boxes or boxes
    body_left = min(b[0] for b in ref_boxes) if ref_boxes else 0.08
    body_right = max(b[0] + b[2] for b in ref_boxes) if ref_boxes else 0.90

    # 按 y 中心与 x 排序（保证阅读顺序）
    def sort_key(s):
        b = s.get("box")
        if not b:
            return (0.0, 0.0)
        return (round((b[1] + b[3] / 2) / max(med_h * 0.5, 0.008)), b[0])

    ordered = sorted(rows, key=sort_key)
    groups = []
    for s in ordered:
        if groups and _can_merge(groups[-1], s, body_left, body_right, med_h):
            groups[-1].append(s)
        else:
            groups.append([s])

    blocks = []
    for grp in groups:
        sids = [s["id"] for s in grp]
        regs = [s["box"] for s in grp if s.get("box")]
        text = _join_texts([s["text"] for s in grp])
        pg = grp[0].get("page", 0)
        kind = (
            "heading"
            if len(grp) == 1 and _is_short_heading(grp[0], med_h)
            else "paragraph"
            if len(grp) > 1
            else "line"
        )
        token = f"{pg}:" + ",".join(sids)
        blocks.append(
            dict(
                id="B-" + hashlib.sha256(token.encode()).hexdigest()[:12],
                kind=kind,
                page=pg,
                sid=sids[0],
                sids=sids,
                box=regs[0] if regs else None,
                regions=regs,
                text=text,
            )
        )
    return blocks
