"""Page-grounded readings for bank, attendance, chat, identity and medical materials.
All dates, roles and monetary values come from local evidence, never from the brief.
"""

import hashlib
import re
from datetime import date
from collections import defaultdict
from itertools import combinations
from difflib import SequenceMatcher
from pathlib import Path
from decimal import Decimal
from folio.core import doc_refs
from folio.facts import case_facts
from folio.reading import chat_summary
from folio.reading import cross_audit
from folio.ingest import photo
from folio.classic import skeleton

PROFILES = {
    "bank": ("银行交易", "收付款记录"),
    "chat": ("微信聊天", "沟通记录"),
    "attendance": ("考勤明细", "考勤记录"),
    "idfront": ("身份证 · 人像面", "主体材料"),
    "idback": ("身份证 · 国徽面", "主体材料"),
    "report": ("检查报告", "医疗材料"),
    "certificate": ("病情证明", "医疗材料"),
    "business": ("工商登记信息", "主体材料"),
}


def ref_key(ref):
    return f"{ref[0]}/{ref[1]}"


def clean(s):
    return re.sub(r"\s+", "", s)


def line(s):
    return clean(s["text"]) if s else ""


CHAT_TIME_SEP = re.compile(
    r"^(?:(?:\d{4}年)?\d{1,2}月\d{1,2}日|昨天|今天)?"
    r"(?:星期[一二三四五六日天]|周[一二三四五六日天])?"
    r"(?:上午|下午|凌晨|晚上)?"
    r"(?:[01]?\d|2[0-3]):[0-5]\d$"
)
NON_CHAT_HINTS = re.compile(
    r"交易时间|交易金额|收支详情|考勤明细|当月出勤|公民身份号码|签发机关|统一社会信用代码|"
    r"检查报告单|影像学表现|诊断意见|病情证明|诊断证明|买卖合同|合同总价|价税合计|送货单|发票号码"
)


def is_chat_layout(d, root=None):
    t = clean("\n".join(d.get("text", [])))
    if not t or NON_CHAT_HINTS.search(t):
        return False
    spans = [s for s in d.get("spans", []) if s.get("page", 0) == 0 and s.get("box") and line(s)]
    if not spans:
        return False
    fname = d.get("filename", "")
    is_pdf = fname.lower().endswith(".pdf")
    has_input_widget = bool(re.search(r"按住说话|发送消息", t))
    has_chat_system = bool(re.search(r"已被接收|已收款|微信转账|撤回了一条消息|语音通话|视频通话|加入了群聊", t))
    has_sms_label = False
    centered_times = 0
    status_bar = False
    header_bar = False
    left_bubbles = 0
    right_bubbles = 0
    full_left_doc_lines = 0
    for s in spans:
        x, y, w, h = s["box"]
        cx = x + w / 2
        cy = y + h / 2
        txt = line(s)
        if cy < 0.055 and (
            re.search(r"(?:[01]?\d|2[0-3]):[0-5]\d", txt) or re.search(r"%|5G|4G|电信|移动|联通", txt)
        ):
            status_bar = True
            continue
        if 0.045 <= cy <= 0.11 and 0.20 < cx < 0.80 and 1 <= len(txt) <= 22:
            header_bar = True
            continue
        if 0.10 <= cy <= 0.22 and 0.35 < cx < 0.65 and txt in ("短信", "信息", "文本信息"):
            has_sms_label = True
            continue
        if not (0.08 < cy < 0.93):
            continue
        if 0.28 < cx < 0.72 and CHAT_TIME_SEP.fullmatch(txt):
            centered_times += 1
            continue
        if len(txt) < 2 and not re.search(r"[一-鿿]", txt):
            continue
        if x < 0.11 and w > 0.45:
            full_left_doc_lines += 1
        if 0.14 <= x <= 0.29 and x + w < 0.86:
            left_bubbles += 1
        elif 0.70 <= x + w <= 0.90 and x > 0.14:
            right_bubbles += 1

    # PDF 文件通常不是手机即时通讯截图，除非具备极强正向聊天控件 + 多条居中时间分隔
    if is_pdf and not (has_input_widget and centered_times >= 2):
        return False

    # 必须具备明确的正向通讯软件界面结构，不允许仅靠“未命中黑名单 + 彩色/偏右文字”误判证书或表单
    bubble_layout = full_left_doc_lines == 0 and (
        (left_bubbles >= 1 and right_bubbles >= 1) or (left_bubbles + right_bubbles >= 3)
    )
    is_sms_screen = has_sms_label and (centered_times >= 1 or status_bar)
    has_strong_chat_anchor = (
        has_input_widget
        or is_sms_screen
        or centered_times >= 2
        or (centered_times == 1 and (bubble_layout or (status_bar and header_bar)))
        or (has_chat_system and (bubble_layout or status_bar))
        or (status_bar and header_bar and bubble_layout)
    )
    if not has_strong_chat_anchor:
        return False

    score = 0
    if has_input_widget or is_sms_screen:
        score += 3
    if has_chat_system:
        score += 2
    if centered_times >= 2:
        score += 3
    elif centered_times == 1:
        score += 2
    if status_bar and header_bar:
        score += 1
    if bubble_layout:
        score += 2
    if re.search(r"聊天|微信截图|短信", fname):
        score += 1
    if score == 2 and root and d.get("pages") == 1 and d.get("refs"):
        sid, n = d["refs"][0]
        if photo.probe_chat_colors(d, Path(root) / sid / f"{n}.png") >= 1:
            score += 2
    return score >= 3


def _clean_conv_name(raw):
    s = re.sub(r"^[<＜〈\d\s]+", "", (raw or "").strip())
    s = re.sub(r"[>＞〉•·.]+$", "", s).strip()
    s = re.sub(r"\s*[:：]\s*(?=[（(])", "", s)
    return s


def extract_conversation_meta(doc, pg=0):
    """从对话/短信截图版面提取会话元信息（频道、单聊/群聊/短信、会话标题与归组键）。"""
    spans = [s for s in doc.get("spans", []) if s.get("page", 0) == pg and s.get("box") and line(s)]
    all_text = clean("\n".join(s["text"] for s in spans))
    is_sms = any(
        0.10 <= (s["box"][1] + s["box"][3] / 2) <= 0.22
        and 0.35 < (s["box"][0] + s["box"][2] / 2) < 0.65
        and line(s) in ("短信", "信息", "文本信息")
        for s in spans
    )
    channel = "sms" if is_sms else "wechat"
    header = ""
    if is_sms:
        sig = re.search(r"【([^】]{2,12})】", all_text)
        num_row = next(
            (
                s
                for s in spans
                if 0.08 <= (s["box"][1] + s["box"][3] / 2) <= 0.165
                and 0.20 < (s["box"][0] + s["box"][2] / 2) < 0.80
                and re.search(r"\d{5,}", line(s))
            ),
            None,
        )
        header = sig.group(1) if sig else (_clean_conv_name(num_row["text"]) if num_row else "")
    else:
        hdr_rows = [
            s
            for s in spans
            if 0.045 <= (s["box"][1] + s["box"][3] / 2) <= 0.105
            and 0.16 < (s["box"][0] + s["box"][2] / 2) < 0.84
            and not re.fullmatch(r"[<＜〈>＞〉•·.\d\s]+", line(s))
            and not CHAT_TIME_SEP.fullmatch(line(s))
        ]
        if hdr_rows:
            hdr_rows.sort(key=lambda s: (round(geom(s)[1], 2), s["box"][0]))
            y0 = geom(hdr_rows[0])[1]
            same_line = [s for s in hdr_rows if abs(geom(s)[1] - y0) < 0.018]
            header = _clean_conv_name(" ".join(s["text"].strip() for s in same_line))

    has_mention = any(
        0.11 < geom(s)[1] < 0.90
        and re.search(
            r"(?<![A-Za-z0-9._-])@[\u4e00-\u9fffA-Za-z0-9_]{2,12}(?!\.[A-Za-z]{2,})",
            s["text"],
        )
        for s in spans
    )
    is_group = (
        not is_sms
        and (
            bool(re.search(r"[（(]\d+人?[）)]", header))
            or "加入了群聊" in all_text
            or has_mention
        )
    )
    conv_type = "sms" if is_sms else ("group" if is_group else "direct")

    # 归组键：优先用规范化后的顶部标题（去群人数），缺失时回退去掉日期/序号的文件名主干
    stem = Path(doc.get("filename", "")).stem
    stem_clean = re.sub(r"^(?:和|微信|截图|聊天记录|z)+", "", stem)
    stem_clean = re.sub(r"[-_、\d]+$", "", stem_clean).strip()
    if header:
        norm_title = re.sub(r"[（(]\d+人?[）)]", "", header).strip()
    else:
        norm_title = stem_clean or doc.get("title") or doc.get("id", "")
    key = re.sub(r"[\s：:（）()\-_]+", "", norm_title).lower() or doc.get("id", "")
    return dict(
        channel=channel,
        type=conv_type,
        title=norm_title or (stem_clean or "未命名会话"),
        raw_header=header,
        key=f"{channel}:{key}",
    )


def detect(d, root=None):
    t = clean("\n".join(d["text"]))
    name = d["filename"]
    if re.search(r"检查报告单|影像学表现|诊断意见|急诊报告", t) or re.search("检查报告|检验报告", name):
        return "report"
    if re.search(r"病情证|诊断证明|同志于.{1,16}在我院", t + name):
        return "certificate"
    if "法定代表人" in t and re.search("注册资本|统一社会信用代码|查企业", t):
        return "business"
    if "考勤" in t and re.search("进场|出场|打卡|出勤", t):
        return "attendance"
    if "交易时间" in t and re.search("交易金额|收支详情", t):
        return "bank"
    if "公民身份号码" in t or "身份证" in name and "人像" in name:
        return "idfront"
    if "签发机关" in t and "有效期限" in t:
        return "idback"
    if is_chat_layout(d, root):
        return "chat"
    return None


DATE = r"((?:19|20)\d\d)[年./-](\d{1,2})[月./-](\d{1,2})日?"
TIME = r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?"


ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
ID_CHECK_CHARS = "10X98765432"


def valid_id_number(code):
    """GB 11643 公民身份号码 18 位校验位及出生日期有效性检查。"""
    s = (code or "").upper()
    if not re.fullmatch(r"\d{17}[\dX]", s):
        return False
    try:
        date(int(s[6:10]), int(s[10:12]), int(s[12:14]))
    except ValueError:
        return False
    total = sum(int(ch) * w for ch, w in zip(s[:17], ID_WEIGHTS))
    return ID_CHECK_CHARS[total % 11] == s[17]


def day(t):
    m = re.search(DATE, t)
    if m:
        try:
            return date(*map(int, m.groups())).isoformat()
        except ValueError:
            pass
    return ""


def clock(s):
    m = re.search(TIME, s)
    return m[0] if m else ""


def geom(s):
    x, y, w, h = s.get("box") or [0, 0, 0, 0]
    return x + w / 2, y + h / 2


CHAT_SYS_NOISE = re.compile(
    r"邀请.{1,30}加入了群聊|已回收一[则則]讯?息?|撤回了一条消息|以上是打招呼的内容|开启了朋友验证|拍了拍|"
    r"對方正在通話|对方正在通话|通話時長|通话时长"
)
CHAT_CLIENT_NOISE = re.compile(
    r"^(?:[cC]\.?\s*)?(?:微信[电電][脑腦]版|微佳雷腦版|\d+(?:\.\d+)?\s*[KMG]B)$",
    re.I,
)
CHAT_NICKNAME_ONLY = re.compile(
    r"^(?:[A-Za-z][A-Za-z\s]{1,18})?[一-鿿]{2,5}(?:[（(][^）)]{1,10}[）)])?$"
)


def _chat_noise_kind(msg, conv_type, side):
    c = clean(msg)
    if not c:
        return "empty"
    if CHAT_SYS_NOISE.search(c):
        return "system"
    if CHAT_CLIENT_NOISE.fullmatch(c):
        return "client_tag"
    # 群聊里单独成行的发言人昵称/头衔（如“Alex Lin 林某（项目经理）”），保留原文供辨认说话人，但不作为独立核查事实
    if conv_type == "group" and side == "左侧" and len(c) <= 18 and CHAT_NICKNAME_ONLY.fullmatch(msg.strip()):
        return "nickname"
    return ""


class Page:
    def __init__(self, d, pg):
        self.doc = d
        self.pg = pg
        self.rows = [s for s in d["spans"] if s["page"] == pg and line(s)]
        self.out = []
        self.label = ""

    def find(self, expr):
        return next((s for s in self.rows if re.search(expr, line(s))), None)

    def near(self, anchor, pattern, vertical=False):
        if not anchor:
            return None
        x, y = geom(anchor)
        hits = []
        for s in self.rows:
            if s == anchor or not re.search(pattern, line(s)):
                continue
            a, b = geom(s)
            if vertical and abs(a - x) < 0.12 and 0 < y - b < 0.055:
                hits.append((abs(a - x) + y - b, s))
            if not vertical and a > x and abs(y - b) < 0.018:
                hits.append((abs(y - b) * 10 + a - x, s))
        return min(hits, key=lambda t: t[0])[1] if hits else None

    def add(self, k, title, text, rows, *, key=True, check="", **values):
        refs = {s["id"]: s for s in rows if s}
        if not refs or not text:
            return
        first = next(iter(refs.values()))
        boxes = [s["box"] for s in refs.values() if s.get("box")]
        token = str(self.doc["refs"][self.pg]) + k
        self.out.append(
            dict(
                id=hashlib.sha256(token.encode()).hexdigest()[:16],
                code=k,
                title=title,
                text=text,
                page=self.pg,
                key=key,
                default_key=key,
                box=boxes[0] if boxes else None,
                regions=boxes,
                sid=first["id"],
                sids=list(refs),
                rid=None,
                values=values,
                status="pending",
                verify=check,
            )
        )

    def bank(self):
        timestamp = self.near(self.find("^交易时间"), DATE) or self.find(DATE)
        when = day(line(timestamp))
        if when:
            self.label = "银行交易 · " + when[5:].replace("-", "/")
        who = self.near(self.find("^交易户名"), r"[\u4e00-\u9fff]")
        amount = self.near(self.find("^交易金额"), r"^[￥¥+-]?[\d,]+\.\d{2}$")
        banner = self.find(r"^[+-][\d,]+\.\d{2}$")
        summary = self.near(self.find("^业务摘要"), r"[\u4e00-\u9fff]")

        def money(s):
            return re.sub(r"^[￥¥+-]|[,，]", "", line(s))

        amount = amount or banner
        if amount:
            positive = line(banner).startswith("+") or "汇入" in line(summary)
            negative = (
                line(banner).startswith("-") or "汇出" in line(summary) or line(amount).startswith("-")
            )
            direction = (
                "入账"
                if positive and not negative
                else "支出"
                if negative and not positive
                else "交易金额"
            )
            conflict = bool(banner and money(amount) != money(banner)) or (positive and negative)
            stamp = " ".join(filter(None, (when, clock(timestamp["text"]) if timestamp else "")))
            who_text = f"交易户名为{line(who)}，" if who else ""
            self.add(
                "transaction",
                "交易记录",
                f"{stamp + '，' if stamp else ''}{who_text}{direction} {Decimal(money(amount)):,.2f} 元。"
                + (f"摘要为“{line(summary)}”。" if summary else ""),
                [timestamp, who, amount, summary, banner],
                date=when,
                time=clock(timestamp["text"]) if timestamp else "",
                amount=money(amount),
                direction=direction,
                holder=line(who),
                check="金额或收支方向显示不一致，请核对。" if conflict else "",
            )
        counter = self.find("^对方户名")
        if counter:
            cy = geom(counter)[1]
            parts = sorted(
                [
                    s
                    for s in self.rows
                    if s.get("box") and s["box"][0] > 0.22 and abs(geom(s)[1] - cy) < 0.042
                ],
                key=lambda s: geom(s)[1],
            )
            value = "".join(map(line, parts))
            if value:
                self.add("counterparty", "对方户名", value, [counter, *parts], counterparty=value)
        details = self.near(self.find("^交易详情"), ".")
        if details:
            self.add("details", "交易详情", f"详情栏记载“{details['text']}”。", [details])
        if not any(i["code"] == "counterparty" for i in self.out):
            self.doc["warnings"].append("本图未识别到对方户名，不能据此确定付款单位。")

    def attendance(self):
        team = self.find("所在班组")
        person = self.find("（其它）|[(]其它[)]")
        site = self.find("工程|项目部")
        fields = []
        if person:
            fields.append(re.split("[（(]", line(person))[0])
        if team:
            fields.append(line(team))
        if site:
            fields.append("项目栏显示“" + re.sub(r"[vV▼]$", "", line(site)) + "”")
        self.add(
            "team",
            "人员与班组",
            "，".join(fields) + "。",
            [person, team, site],
            person=line(person),
            team=line(team),
        )
        days = self.near(self.find("当月出勤天数"), r"^\d+(\.\d+)?$", True)
        hours = self.near(self.find("当月出勤工时"), r"^\d+(\.\d+)?$", True)
        if days and hours:
            self.add(
                "stats",
                "页面出勤统计",
                f"页面显示当月出勤 {line(days)} 天、出勤工时 {line(hours)} 小时。",
                [days, self.find("当月出勤天数"), hours, self.find("当月出勤工时")],
                days=line(days),
                hours=line(hours),
            )
        events = defaultdict(list)
        for s in self.rows:
            when = day(line(s))
            tm = clock(s["text"]) or clock(re.sub(DATE, " ", line(s)))
            if not when or not tm:
                continue
            tag = self.near(s, "^(进场|出场|签到|签退)$")
            action = line(tag) or next((a for a in ["进场", "出场", "签到", "签退"] if a in line(s)), "")
            events[when].append((tm, action, s, tag))
        selector = self.find(r"\d{4}年\d{1,2}月(?!\d)")
        if selector:
            self.label = "考勤 · " + re.search(r"\d{4}年\d{1,2}月", line(selector))[0]
        for j, (when, parts) in enumerate(sorted(events.items(), reverse=True)):
            parts.sort(key=lambda e: e[0])
            self.add(
                "punch:" + when,
                when + " 考勤",
                "，".join(tm + " " + (a or "方向未识别") for tm, a, _, _ in parts) + "。",
                [r for _, _, s, t in parts for r in (s, t)],
                key=j < 2,
                date=when,
                events=[[tm, a] for tm, a, _, _ in parts],
            )

    def chat(self):
        meta = extract_conversation_meta(self.doc, self.pg)
        if self.pg == 0:
            self.doc["conversation"] = meta
        is_sms = meta["channel"] == "sms"
        top_cut = 0.21 if is_sms else 0.11
        bottom_cut = 0.88 if is_sms else 0.95
        last = None
        messages = []
        for s in sorted(self.rows, key=lambda s: geom(s)[1]):
            x, y = geom(s)
            t = line(s)
            if y < top_cut or y > bottom_cut or not s.get("box"):
                if is_sms and 0.16 <= y <= 0.22 and 0.28 < x < 0.72 and CHAT_TIME_SEP.fullmatch(t):
                    last = s
                continue
            if CHAT_TIME_SEP.fullmatch(t) and 0.28 < x < 0.72:
                last = s
                continue
            if re.fullmatch(r"[¥￥]\d[,\d]*\.\d\d", t):
                st = next(
                    (
                        z
                        for z in self.rows
                        if z is not s
                        and z.get("box")
                        and 0 < geom(z)[1] - y < 0.06
                        and abs(geom(z)[0] - x) < 0.25
                        and re.search(r"已被接收|已收款|已退还|已过期|待收款", line(z))
                    ),
                    None,
                )
                status_note = f"（{line(st)}）" if st else ""
                self.add(
                    "transfer:" + s["id"],
                    "转账卡片",
                    f"聊天中可见转账卡片，显示金额 {t}{status_note}。",
                    [s, st],
                    key=False,
                    amount=t,
                    transfer_status=line(st) if st else "",
                )
                continue
            if not re.search(r"[一-鿿]|[a-zA-Z]{2,}", t) or t in (
                "已被接收",
                "已收款",
                "转账",
                "按住说话",
                "短信",
                "信息",
                "謝",
                "谢",
            ):
                continue
            side = s.get("bubble", "")
            if not side and is_sms:
                bx, _, bw, _ = s["box"]
                if bx < 0.30 and bx + bw < 0.82:
                    side = "左侧"
                elif bx > 0.35:
                    side = "右侧"
            if not side:
                side = "未分侧"
            if messages and side == messages[-1][0] and last == messages[-1][1]:
                prev = messages[-1][2][-1]
                if (
                    y - geom(prev)[1] < 1.68 * max(prev["box"][3], s["box"][3])
                    and abs(s["box"][0] - prev["box"][0]) < 0.065
                ):
                    messages[-1][2].append(s)
                    continue
            messages.append((side, last, [s]))
        for side, ts, rows in messages:
            msg = "".join(r["text"] for r in rows)
            noise_kind = _chat_noise_kind(msg, meta["type"], side)
            is_noise = bool(noise_kind)
            self.add(
                "msg:" + rows[0]["id"],
                side + "消息" + (" · " + ts["text"] if ts else ""),
                f"“{msg}”",
                rows + [ts],
                key=(not is_noise) and (len(clean(msg)) >= 8 or len(messages) < 4),
                speaker=side,
                time_label=line(ts),
                message=msg,
                meta_noise=is_noise,
                noise_kind=noise_kind,
                conversation_key=meta["key"],
                conversation_title=meta["title"],
                conversation_type=meta["type"],
            )
        prefix = "短信 · " if is_sms else "微信 · "
        stem_label = re.sub(r"^(?:和|微信|截图|聊天记录|z)+", "", Path(self.doc["filename"]).stem)[:16]
        self.label = prefix + (stem_label or meta["title"][:16])
        self.doc["warnings"].append(
            "左右侧按气泡位置区分，时间取相邻分隔标记。语音内容、身份和未显示的日期需另核。"
        )

    def idback(self):
        issuer = self.find("公安局|公安分局")
        valid = self.find("长期|20[0-9]{2}[.年]")
        if issuer:
            self.add("issuer", "签发机关", line(issuer), [issuer])
        if valid:
            self.add("validity", "有效期限", line(valid), [valid])

    def idfront(self):
        name = self.find("^姓名")
        dob = self.find(DATE)
        if name:
            value = re.sub("^姓名[:：]?", "", line(name))
            if value:
                self.add("name", "证件姓名", value, [name], person=value)
        if dob:
            self.add("birth", "出生日期", line(dob), [dob], key=False)
        addr = [
            s
            for s in self.rows
            if s.get("box")
            and self.find("住址")
            and geom(self.find("住址"))[1] - 0.008 <= geom(s)[1] < geom(self.find("住址"))[1] + 0.06
            and not re.search(r"身份号码|\d{15}", line(s))
        ]
        if addr:
            self.add(
                "address",
                "住址信息",
                re.sub("^住址[：:]?", "", "".join(map(line, addr))),
                addr,
                key=False,
            )
        num = self.find(r"\d{17}[\dXx]")
        if num:
            m = re.search(r"\d{17}[\dXx]", line(num))
            id_no = m.group(0).upper() if m else line(num)
            self.add(
                "identity",
                "证件号码",
                id_no,
                [num],
                key=False,
                check=""
                if valid_id_number(id_no)
                else "身份证号校验位或出生日期不符，请对照原件逐位核对。",
                identity=id_no,
            )

    def business(self):
        name = self.find(r"^[一-鿿A-Za-z0-9（）()]{3,}公司$")
        if name:
            self.add("company", "企业名称", line(name), [name], company=line(name))
        for code, field, pattern in [
            ("credit", "统一社会信用代码", r"[A-Z0-9]{18}"),
            ("legal", "法定代表人", r"[一-鿿]{2,8}"),
            ("capital", "注册资本", r"[\d,.]+万?[（(]?元[）)]?"),
            ("founded", "注册时间", r"\d{4}-\d\d-\d\d"),
            ("location", "地址", r".{4,80}"),
        ]:
            s = self.find("^" + field)
            if not s:
                continue
            t = re.split("历史变动|履历|附近公司|TA有", line(s))[0]
            m = re.search(field + "[：:]?(" + pattern + ")", t)
            if m:
                self.add(
                    code,
                    field,
                    m[1],
                    [s],
                    key=code not in ("founded", "capital"),
                    check="图标可能与姓名混排，请对图核实。"
                    if code == "legal" and not s.get("vision_text")
                    else "",
                )
        phone_row = self.find(r"^(?:联系)?电话[：:]?")
        if phone_row:
            pt = re.split("更多电话|在线联系|更多", line(phone_row))[0]
            pm = re.search(r"(?:0\d{2,3}-?\d{7,8}|1[3-9]\d{9}|400-?\d{3}-?\d{4})", pt)
            if pm:
                self.add("phone", "联系电话", pm.group(0), [phone_row], key=False, phone=pm.group(0))

    def certificate(self):
        self.doc["warnings"].append("含手写内容。请对照原图核实，正文就诊日与证明落款分别记录。")
        patient = self.find(r"证明[一-鿿]{2,4}$")
        if patient:
            self.add(
                "patient",
                "证明姓名",
                "姓名字迹不清，请放大原件核实。",
                [patient],
                check="识别结果不稳定，不自动认定姓名。",
            )
        visit = self.find("同志于|在我院")
        if visit:
            dt = day(line(visit))
            self.add(
                "visit",
                "正文就诊日期",
                dt or "日期未可靠识别，请对照原图。",
                [visit],
                date=dt,
                check="手写日期，请核对。",
            )
        reason = next(
            (
                s
                for s in self.rows
                if re.search(
                    r"因.{1,20}(?:致|起|后)|砸伤|摔伤|扭伤|外伤|割伤|烫伤|疼痛|肿痛|不适|出血|活动受限|砸份",
                    line(s),
                )
                and not re.search(r"病情证明|诊断证明|临床印象|处理或建议|治疗或建议|医师|盖章|医院$", line(s))
            ),
            None,
        )
        if reason:
            raw_text = reason["text"].strip()
            compact_text = line(reason)
            unclosed_paren = re.search(r"([（(][^）)]{1,12})$", compact_text)
            partial_unit = re.search(r"([0-9一二三四五六七八九十两半?？]{1,4}(?:时|分|余)\.?)$", compact_text)
            clear_dur = re.search(
                r"(?:[0-9]+(?:\.[0-9]+)?|[一二三四五六七八九十两半]+)(?:余)?(?:小时|分钟|天|日|周|个月|月|年)",
                compact_text,
            )
            if "original" in reason and not unclosed_paren:
                body = raw_text
                dur_vals = dict(raw_text=raw_text)
                if clear_dur:
                    dur_vals["duration"] = clear_dur.group(0)
                self.add(
                    "injury",
                    "病情记载",
                    body,
                    [reason],
                    check="原文为手写，起因及持续时间需复核。",
                    **dur_vals,
                )
            elif unclosed_paren:
                tail = unclosed_paren.group(1)
                prefix = compact_text[: unclosed_paren.start()].rstrip("，,、.。")
                self.add(
                    "injury",
                    "病情记载",
                    f"{prefix}（行尾识别为“{tail}”，持续时间待辨）",
                    [reason],
                    check="原文为手写，行尾持续时间字迹或括号待辨，请对照原图核实。",
                    raw_text=raw_text,
                    duration_raw=tail,
                    duration_uncertain=True,
                )
            elif partial_unit and not clear_dur:
                tail = partial_unit.group(1)
                prefix = compact_text[: partial_unit.start()].rstrip("，,、.。")
                self.add(
                    "injury",
                    "病情记载",
                    f"{prefix}（行尾识别为“{tail}”，持续时间待辨）",
                    [reason],
                    check="原文为手写，行尾持续时间单位或数字待辨，请对照原图核实。",
                    raw_text=raw_text,
                    duration_raw=tail,
                    duration_uncertain=True,
                )
            else:
                body = compact_text.rstrip(".")
                dur_vals = dict(raw_text=raw_text)
                if clear_dur:
                    dur_vals["duration"] = clear_dur.group(0)
                self.add(
                    "injury",
                    "病情记载",
                    body,
                    [reason],
                    check="原文为手写，起因及持续时间需复核。"
                    if clear_dur
                    else "原文为手写，起因及病情记载需复核。",
                    **dur_vals,
                )
        impression = self.find("骨折|骨析|骨新|临床印象[：:]..+")
        if impression:
            txt = re.sub(r"^.{0,4}?1[.、．]", "", line(impression)).strip(".,、。")
            self.add(
                "impression",
                "临床印象",
                txt if "骨折" in txt or "临床印象" in txt else "字迹不清，需核对临床印象栏。",
                [impression],
                check="手写识别，请核对。",
            )
        advice_label = self.find(r"(?:(?:处|治)?理或建议|处理意见|医嘱)[：:]?")
        if advice_label:
            inline_advice = re.sub(r"^.*?(?:(?:处|治)?理或建议|处理意见|医嘱)[：:]?", "", line(advice_label))
            vertical = self.doc.get("rotation") == 270

            def axis(s):
                x, y = geom(s)
                return (1 - x) if vertical else y

            ax0 = axis(advice_label)
            follow = [
                s
                for s in self.rows
                if s is not advice_label
                and s.get("box")
                and 0.005 < axis(s) - ax0 < 0.12
                and len(line(s)) >= 4
                and not re.search(r"医院$|医师|盖章|涂改无效|^\d{4}年|临床印象", line(s))
            ]
            follow.sort(key=axis)
            advice_rows = follow[:2]
            raw_advice = inline_advice or " ".join(s["text"].strip() for s in advice_rows)
            if raw_advice:
                edited_ocr = any("original" in s for s in [advice_label, *advice_rows])
                advice_text = (
                    raw_advice
                    if edited_ocr
                    else f"手写识别为“{raw_advice}”（字迹不清，请对照原图核实）。"
                )
                self.add(
                    "advice",
                    "处理建议",
                    advice_text,
                    [advice_label, *advice_rows],
                    key=False,
                    check="处理建议栏为手写，请对照原图核实原文。",
                    raw_text=raw_advice,
                )
        signed = next(
            (s for s in self.rows if s is not visit and day(line(s)) and re.match(r"^20\d\d年", line(s))),
            None,
        )
        if signed:
            self.add(
                "issued",
                "落款日期",
                day(line(signed)),
                [signed],
                date=day(line(signed)),
                check="核实证明落款。",
            )
        self.institution()

    def institution(self):
        org = self.find("医院$")
        if org:
            self.add(
                "hospital",
                "出具机构",
                line(org),
                [org],
                key=False,
                check="机构名称可能未拍全。" if org["box"][0] <= 0.001 else "",
            )

    def report(self):
        self.institution()
        header = self.find(r"检查报告单|影像学表现")
        if header:
            self.label = line(header) if "报告单" in line(header) else ""
        # Locate the name in the report table, not a separate ID card in the same photo.
        for j, s in enumerate(self.rows):
            if not re.match(r"^(姓名|名|聲含)[：:]", line(s)):
                continue
            options = [
                z
                for z in self.rows
                if re.fullmatch("[一-鿿]{2,4}", line(z))
                and (line(z).endswith(("科", "料", "男", "女")) is False)
            ]

            def coord(z):
                x, y = geom(z)
                return (y, 1 - x) if self.doc.get("rotation") == 270 else (x, y)

            a, b = coord(s)
            names = [z for z in options if 0 < coord(z)[0] - a < 0.28 and abs(coord(z)[1] - b) < 0.023]
            if not names:
                continue
            z = min(names, key=lambda z: abs(coord(z)[1] - b))
            choices = list(
                dict.fromkeys(x for x in [line(z), z.get("alternative"), z.get("vision_text")] if x)
            )
            if "original" in z:
                choices = [line(z)]
            uncertainty = len(choices) > 1 or (z.get("score") or 0) < 0.8 and "original" not in z
            self.add(
                "patient",
                "报告姓名",
                ("识别候选为“" + "”或“".join(choices) + "”。") if uncertainty else line(z),
                [z, s],
                person=line(z),
                alternatives=choices,
                check="与证件姓名分别核实，勿自动替换。" if uncertainty else "",
            )
            break
        for code, title in [
            ("exam", "检查日期"),
            ("reported", "报告时间"),
            ("audited", "审核时间"),
            ("printed", "打印时间"),
        ]:
            s = self.find("^" + title)
            if not s:
                continue
            dt = day(line(s))
            tm = clock(s["text"])
            self.add(
                code,
                title,
                (" ".join(filter(None, [dt, tm])) if dt else "日期待辨认"),
                [s],
                date=dt,
                time=tm,
                key=code != "audited",
                check="两次识别不一致，请核对日期。"
                if not dt or "original" not in s and s.get("vision_text") and day(s["vision_text"]) != dt
                else "",
            )
        opinion = self.find("诊断意见|断意见")
        details = [
            s
            for s in self.rows
            if re.search("诊报告[：:]|诊断意见[：:].+|骨折|骨皮质", line(s)) and len(line(s)) >= 8
        ]
        for k, s in enumerate(details):
            is_op = opinion and self.rows.index(s) >= self.rows.index(opinion)
            txt = re.sub("^(?:急诊报告|总诊报告|诊断意见)[：:]", "", line(s))
            self.add(
                "opinion"
                if is_op and not any(i["code"] == "opinion" for i in self.out)
                else "imaging:" + str(k),
                "诊断意见" if is_op else "影像学表现",
                txt,
                [s],
                key=bool(is_op),
            )


def _item_sids(it):
    if it.get("sids"):
        return list(it["sids"])
    return [it["sid"]] if it.get("sid") else []


HIGH_VALUE_UNCOVERED = re.compile(
    r"(?:[￥¥]\s*\d|\d[\d,]*\.\d{2}|(?:\d+万?元)|"
    r"(?:19|20)\d\d[年./-]\d{1,2}[月./-]\d{1,2}|"
    r"尚未|未支付|未付|未收到|尚欠|拖欠|违约|逾期|异议|担保|保证|赔偿|解除|退货|欠款|尾款|借款|签收|验收|工伤|受伤|骨折|报销)"
)
UNCOVERED_NOISE = re.compile(
    r"^(?:第?\d+页(?:共\d+页)?|\d+/\d+|交易时间|交易金额|交易户名|对方户名|交易详情|业务摘要|收支详情|"
    r"考勤明细|当月出勤天数|当月出勤工时|按住说话|已被接收|已收款|转账|临床印象[：:]?|诊断意见[：:]?|"
    r"(?:处|治)?理或建议[：:]?|单位盖章.*|未经本院盖章.*)$"
)


def coverage(d):
    """检查专用版面材料中未被提取事件覆盖的高价值原文行，防止静默遗漏。"""
    profile = d.get("profile")
    if not profile:
        return []
    covered = {sid for it in d.get("items", []) for sid in _item_sids(it)}
    known_amounts = {
        re.sub(r"[,，¥￥+-]", "", str((it.get("values") or {}).get("amount") or ""))
        for it in d.get("items", [])
        if (it.get("values") or {}).get("amount")
    }
    hits = []
    for s in d.get("spans", []):
        if s["id"] in covered:
            continue
        box = s.get("box")
        if box and (box[1] < 0.06 or box[1] > 0.95):
            continue
        t = line(s)
        if len(t) < 4 or UNCOVERED_NOISE.fullmatch(t):
            continue
        if profile == "bank":
            if re.match(r"^(?:账户)?余额[：:]", t):
                continue
            amt_only = re.sub(r"^[¥￥+-]|[,，元]", "", t)
            if amt_only and amt_only in known_amounts:
                continue
        if profile in ("report", "certificate") and re.fullmatch(r"19\d\d年\d{1,2}月\d{1,2}日", t):
            continue
        if HIGH_VALUE_UNCOVERED.search(t):
            hits.append(s["id"])
    return hits
def _base_page_warnings(d):
    msg = []
    if any(not t.strip() for t in d.get("text", [])):
        msg.append("部分页面未识别到文字，请对照原件。")
    if any(pr.get("status") == "low_quality" for pr in d.get("page_records", [])):
        msg.append("部分页面识别文字极少或清晰度偏低，请对照原件检查。")
    if any(re.search(r"续页|接上页", t[:200]) for t in d.get("text", [])[:1]):
        msg.append("可能是续页，请检查是否需要与前一份材料合并。")
    return msg


def refresh(d, changed=()):
    previous = d["items"]
    d["warnings"] = _base_page_warnings(d)
    new = []
    for i in range(d["pages"]):
        p = Page(d, i)
        profile = d.get("profiles", {}).get(ref_key(d["refs"][i]), d["profile"])
        if not profile:
            new.extend(x for x in previous if x["page"] == i)
            continue
        getattr(p, profile)()
        new.extend(p.out)
        if not p.out:
            d["warnings"].append(f"第 {i + 1} 页未能整理出可靠事实，请查阅识别全文并手工补充。")
        if i == 0:
            mf = d.get("manual_fields") or {}
            title_locked = bool(mf.get("title")) or (bool(d.get("manual")) and not mf)
            cat_locked = bool(mf.get("category")) or (bool(d.get("manual")) and not mf)
            title, auto_cat = PROFILES[profile]
            if not cat_locked:
                d["category"] = auto_cat
            if not title_locked:
                d["title"] = p.label or title
    if (
        d["profile"] in ("report", "business", "certificate")
        and not d.get("second_pass")
        and not d["ocr_ok"]
    ):
        d["warnings"].append("本页仅使用 Apple Vision，请重点检查姓名、日期和手写内容。")
    matched = set()
    for old in previous:
        same = next((x for x in new if x["id"] == old["id"]), None)
        protected = old.get("edited") or old.get("pinned") or old["status"] != "pending"
        if not same and protected and old.get("sid") and not old.get("code"):
            same = next(
                (x for x in new if old["sid"] in _item_sids(x) and x["id"] not in matched),
                None,
            )
        if not same:
            if protected and not any(z["id"] == old["id"] for z in new):
                if set(_item_sids(old)) & set(changed):
                    old.update(status="pending", recheck=True, values={})
                new.append(old)
            continue
        matched.add(same["id"])
        same_sids = _item_sids(same)
        affected = bool(set(same_sids) & set(changed)) or same["text"] != old["text"]
        if (
            old.get("status") == "confirmed"
            and old.get("code") is None
            and not old.get("edited")
            and affected
        ):
            new.append(old)
        if not affected:
            for k in ["status", "verified", "verify", "key", "ai_selected", "human_verified", "source_anchor", "origin_text", "origin_title", "manual_added"]:
                if k in old:
                    same[k] = old[k]
        elif old["status"] == "doubtful":
            same["status"] = "doubtful"
        if old.get("pinned"):
            same.update(key=old["key"], pinned=True)
        if old.get("edited"):
            same.update(
                title=old["title"], text=old["text"], edited=True, status=old["status"], key=old["key"]
            )
            for k in ("origin_text", "origin_title", "source_anchor"):
                if k in old:
                    same[k] = old[k]
            same["verify"] = ""
            if set(same_sids) & set(changed):
                same.update(recheck=True, status="pending")
                same.pop("human_verified", None)
            # Don't reuse field values whose old value has been overridden by a narrative edit.
            same["values"] = old.get("values", {}) if old.get("edited") else {}
            if old.get("recheck"):
                same["recheck"] = True
            if same["code"] == "patient" and not same.get("values"):
                same["values"] = {"person": old["text"]}
            if same["code"] == "exam" and day(old["text"]):
                same["values"] = {"date": day(old["text"])}
            if same["code"] == "hospital":
                same["values"] = {"org": old["text"]}
    mf_end = d.get("manual_fields") or {}
    title_locked_end = bool(mf_end.get("title")) or (bool(d.get("manual")) and not mf_end)
    if d.get("profile") in ("certificate", "report") and not title_locked_end:
        d["title"] += " · " + d["id"]
    d["items"] = [x for x in new if x["id"] not in d.get("removed_items", [])]
    d["uncovered_spans"] = coverage(d)
    if d["uncovered_spans"]:
        d["warnings"].append(
            f"另有 {len(d['uncovered_spans'])} 行含金额、日期或关键表述未进入提取事实，请在「识别全文」中核对。"
        )
    d["warnings"] = list(dict.fromkeys(d["warnings"]))
    d["checked"] = bool(d["items"]) and all(x["status"] == "confirmed" for x in d["items"])
    d["doubtful"] = any(x["status"] == "doubtful" for x in d["items"])
    if not changed:
        d["reader"] = "layout"


def prepare(c, docs, root):
    targets = []
    for d in docs:
        profile = detect(d, root)
        if not profile or d.get("profile"):
            continue
        if d["kind"] != "其他" and profile not in (
            "report",
            "certificate",
            "attendance",
            "chat",
            "business",
            "bank",
        ):
            continue
        d["profile"] = profile
        targets.append(d)
    photo.process(targets, root)
    for d in targets:
        d["profiles"] = {ref_key(ref): d["profile"] for ref in d["refs"]}
        d["turns"] = {ref_key(ref): d.get("rotation", 0) for ref in d["refs"]}
        refresh(d)
        # Fields from a sales template (in particular the first YYYY-MM-DD on a report)
        # must not become the date of a different event.
        for r in c["records"]:
            if r["doc_id"] == d["id"] and r["status"] == "pending":
                r["status"] = "retracted"
                r["reason"] = "改用按材料类型提取的来源字段"
                r["fingerprint"] = skeleton.record_fp(r)
        skeleton.sync_doc_from_records(c, d)
    return targets


def audit(c):
    """Read-only cross-check. Never combine duplicate photos or promote an assertion to a finding."""
    facts = defaultdict(list)
    ignored_ids = {d["id"] for d in c["docs"] if d.get("ignored")}
    links = [
        e
        for e in case_facts.audit_entries(c)
        if not (e.get("targets") and any(t.get("doc") in ignored_ids for t in e["targets"]))
    ]
    for d in c["docs"]:
        if d.get("ignored"):
            continue
        for it in d.get("items") or []:
            if it.get("code"):
                facts[it["code"].split(":")[0]].append((d, it))

    ref_idx = doc_refs.build_index(c)
    def flag(topic, text, refs, *, rule_id="", topic_base=""):
        targets = [
            t
            for d, x in refs
            for t in (doc_refs.make_target(ref_idx, d, item=x),)
            if t
        ]
        entry = dict(topic=topic, text=text, targets=targets)
        if rule_id:
            entry["rule_id"] = rule_id
        if topic_base:
            entry["topic_base"] = topic_base
        links.append(entry)

    def val(r, k):
        return r[1].get("values", {}).get(k)

    def other(r, k):
        return next((i for i in facts[k] if i[0]["id"] == r[0]["id"]), None)

    def similar(a, b):
        return SequenceMatcher(None, clean(a[1]["text"]), clean(b[1]["text"])).ratio() > 0.88

    names = [r for r in facts["name"] if val(r, "person")]
    conflicted = []
    for r in facts["patient"]:
        if r[1].get("verified"):
            continue
        candidates = val(r, "alternatives") or ([val(r, "person")] if val(r, "person") else [])
        if len(candidates) > 1 or (
            len(names) == 1 and candidates and val(names[0], "person") not in candidates
        ):
            conflicted.append(r)
    if conflicted:
        flag(
            "姓名待核",
            "报告姓名有不同读法。请对照证件与各报告的姓名栏，合照中的证件不能替代报告登记。",
            names + conflicted,
            rule_id="patient_name_check",
            topic_base="姓名待核",
        )
    for code, extra, title in [("opinion", "imaging", "检查报告"), ("impression", "injury", "病情证明")]:
        for a, b in combinations(facts[code], 2):
            x, y = other(a, extra), other(b, extra)
            if a[0] == b[0] or not (x and y) or not similar(a, b) or not similar(x, y):
                continue
            da, db = (
                other(a, "exam" if code == "opinion" else "visit"),
                other(b, "exam" if code == "opinion" else "visit"),
            )
            if da and db and val(da, "date") != val(db, "date"):
                continue
            flag(
                "疑似重复 · " + title,
                "两张照片有两处主要记载高度相似。原件已分别保留，请核对是否为同一份材料。",
                [a, b],
                rule_id="duplicate_photo",
                topic_base="疑似重复 · " + title,
            )
    for a, b in combinations(facts["stats"], 2):
        if not val(a, "days") or a[1]["values"] != b[1]["values"]:
            continue
        if a[0]["title"] != b[0]["title"]:
            flag(
                "考勤统计待核",
                "两页顶部显示相同的出勤天数与工时。请核对统计所属月份，暂不相加。",
                [a, b],
                rule_id="attendance_stats_check",
                topic_base="考勤统计待核",
            )
    for r in facts["punch"]:
        when = val(r, "date")
        related = [s for s in facts["visit"] + facts["exam"] if when and val(s, "date") == when]
        if related:
            flag(
                "同日记录 · " + when,
                "进出场与就诊或检查记录同日。请对照时间，不能由日期相同推定受伤时间。",
                [r] + related,
                rule_id="same_day_punch_medical",
                topic_base="同日记录 · " + when,
            )
    seen = {}
    by_person = defaultdict(list)
    for r in facts["transaction"]:
        if (
            not val(r, "amount")
            or not val(r, "date")
            or not val(r, "time")
            or r[1].get("verify")
            or r[1].get("recheck")
            or r[1]["status"] == "doubtful"
        ):
            continue
        k = (val(r, "holder"), val(r, "date"), val(r, "time"), val(r, "amount"), val(r, "direction"))
        if k in seen:
            flag(
                "可能为同一笔交易",
                "时间、户名和金额相同，以下试算仅计一次。",
                [seen[k], r],
                rule_id="duplicate_bank_tx",
                topic_base="可能为同一笔交易",
            )
            continue
        seen[k] = r
        if val(r, "direction") == "入账" and val(r, "holder"):
            by_person[val(r, "holder")].append(r)
    for holder, rows in by_person.items():
        if len(rows) < 2:
            continue
        total = sum(Decimal(val(r, "amount")) for r in rows)
        confirmed = [r for r in rows if r[1].get("status") == "confirmed"]
        confirmed_total = sum((Decimal(val(r, "amount")) for r in confirmed), Decimal("0"))
        labeled = sum(bool(other(r, "counterparty")) for r in rows)
        if confirmed:
            summary = (
                f"{holder}名下识别试算 {len(rows)} 笔合计 {total:,.2f} 元，"
                f"其中已核 {len(confirmed)} 笔合计 {confirmed_total:,.2f} 元；"
                f"{labeled} 笔识别到对方户名。款项性质需另核。"
            )
        else:
            summary = (
                f"{holder}名下识别试算 {len(rows)} 笔合计 {total:,.2f} 元（已核 0 笔 0.00 元），"
                f"其中 {labeled} 笔识别到对方户名。未确认记录仅作试算，款项性质需另核。"
            )
        flag(
            "入账核对",
            summary,
            sorted(rows, key=lambda r: val(r, "date")),
            rule_id="bank_inflow_summary",
            topic_base="入账核对",
        )
    for a in facts["company"]:
        for b in facts["counterparty"]:
            if val(a, "company") and val(a, "company") in (val(b, "counterparty") or ""):
                flag(
                    "企业名称相符",
                    "对方户名包含工商截图中的企业全称。这里只核对名称。",
                    [a, b],
                    rule_id="company_name_match",
                    topic_base="企业名称相符",
                )
    links.extend(cross_audit.audit(c))
    for cl in chat_summary.audit_claims(c):
        targets = doc_refs.project_targets(
            ref_idx,
            [
                dict(
                    doc=a["doc"],
                    item=a["item"],
                    title=a["title"],
                    page=a["page"],
                    sids=a["sids"],
                    regions=a["regions"],
                    role="聊天原话",
                )
                for a in cl["anchors"]
            ],
        )
        conv_prefix = (cl["conversation_title"] + " · ") if cl.get("show_conv") else ""
        links.append(
            dict(
                rule_id="chat_claim",
                topic_base="聊天陈述",
                topic="聊天陈述 · " + conv_prefix + cl["topic"],
                text=cl["text"],
                targets=targets,
                kind=cl["kind"],
                fallback=cl["fallback"],
            )
        )
    return links
