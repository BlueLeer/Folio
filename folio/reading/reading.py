"""阅卷层。原件页永远指向 source，虚拟材料只持有页引用与可修订的文字。"""

from pathlib import Path
from datetime import datetime
import hashlib
import json
import os
import re
import subprocess
import uuid
from collections import Counter
from functools import lru_cache

from folio.core.config import vision_binary
from folio.core import doc_refs
from folio.ai import runner as ai_runner
from folio.ingest import scanner as ingest
from folio.ingest import layout
from folio.classic import skeleton
from folio.reading import evidence

BASE = ingest.BASE
GROUPS = [
    "主体材料",
    "合同材料",
    "履行材料",
    "付款材料",
    "沟通记录",
    "诉讼材料",
    "收付款记录",
    "考勤记录",
    "医疗材料",
    "其他材料",
]
RESERVED_GROUPS = {"已忽略材料", "已忽略", "全部", "未分类"}


def clean_group_name(name):
    if not isinstance(name, str):
        raise ValueError("分类名称无效")
    cleaned = re.sub(r"[\x00-\x1f]", "", name).strip()
    if not 1 <= len(cleaned) <= 24:
        raise ValueError("分类名称长度需在 1 至 24 字之间")
    if cleaned in RESERVED_GROUPS:
        raise ValueError(f"「{cleaned}」为系统保留名称，请换用其他分类名")
    return cleaned


def case_groups(c):
    """返回本案生效分类列表：内置分类（不含兜底）+ 本案自定义分类 + 历史材料分类 + 兜底「其他材料」。"""
    fallback = GROUPS[-1]
    out = []
    seen = set()

    def _add(g):
        if isinstance(g, str):
            g = re.sub(r"[\x00-\x1f]", "", g).strip()
            if g and g != fallback and g not in RESERVED_GROUPS and g not in seen:
                seen.add(g)
                out.append(g)

    for g in GROUPS[:-1]:
        _add(g)
    for g in c.get("custom_groups") or []:
        _add(g)
    for d in c.get("docs") or []:
        _add(d.get("category"))
    out.append(fallback)
    return out


def ensure_group(c, name):
    """校验分类名；若非内置分类，则自动注册到本案 custom_groups 并返回规范名称。"""
    cleaned = clean_group_name(name)
    if cleaned not in GROUPS:
        custom = c.setdefault("custom_groups", [])
        if cleaned not in custom:
            custom.append(cleaned)
    return cleaned
HEAD = re.compile(
    r"^(?:.{0,15}(?:合同书?|协议书?|确认单|送货单|签收单|验收单|收据|欠条|借条|对账单|发票|回单|回执|凭证|流水|明细表|营业执照|身份证明书?|起诉状|答辩状|判决书|裁定书|律师函|催款函|通知书|聊天记录|委托书|证明|收条|清单)|营业执照|身份证|微信聊天记录)$"
)
PAGE = re.compile(r"^(?:第)?0*(\d{1,3})(?:页(?:[/，,]?共0*(\d{1,3})页)?|/0*(\d{1,3}))$")
SKIP = re.compile(
    r"^(交易凭证/业务归档|模拟材料.*不具效力|教学演示专用.*|所有主体与交易均为虚构|.*[（(]续页[）)]|"
    r"扫描全能王\s*创建|\$0\d{4,}|\d{8,}%|[A-Za-z_—\-.,。，、:;：；/\\]{1,2})$"
)
BLANK_TEMPLATE = re.compile(
    r"^(?:[（(]?[一二三四五六七八九十\d]+[）)]?.*自\s*年\s*月|日起|至\s*年|月|_?日时?止\.?|年\s*月|"
    r"/年/月|—?工时制度。?|本人已收到公司于|员工签字[：:]?|日期[：:]?|以下|编号[：:]?|甲方名称[：:]?—?|"
    r"乙方[：:]?_*|地址[：:]?—?)$"
)
SCANNER_SPAN_NOISE = re.compile(
    r"^(?:扫描全能王\s*创建|\$0\d{4,}|\d{8,}%|[A-Za-z_—\-.,。，、:;：；/\\])$"
)
LOW_CONF_KEEP_HINT = re.compile(
    r"\d{2,}|二[0〇零O]二|二零|[¥￥元万]|[年月日]|"
    r"名称|住所|地址|日期|金额|甲方|乙方|签字|盖章|编号|类型|等级|有效期|发证|代表|机构|单位|姓名|电话"
)
UPPER_EN_DECOR = re.compile(r"^[A-Z][A-Z\s',.&\-/]{6,}$")
ORPHAN_LABEL = re.compile(r"^[\u4e00-\u9fff]{2,8}[：:]?$")


def _is_watermark_noise_span(s):
    """识别压章/底纹产生的低置信短碎噪（仅影响事实候选准入，原文 100% 保留在 spans 中）。"""
    c = compact(s.get("text"))
    if not c:
        return True
    if SCANNER_SPAN_NOISE.fullmatch(c):
        return True
    raw_score = s.get("score")
    score = 1.0 if raw_score is None else float(raw_score)
    if score <= 0.35 and len(c) <= 4 and not LOW_CONF_KEEP_HINT.search(c):
        return True
    return False


def stamp():
    return datetime.now().isoformat(timespec="seconds")


_ADJ_NEG_RE = re.compile(
    r"尚未|并未|没有|还没|未曾|不予|不是|不能|不构成|不同意|不认可|未付|未支付|未收到|拒绝|异议|抵扣|扣减|退回|退款|撤销|作废|但(?:是)?|除(?:外|非)?"
)


def _norm_anchor_text(s):
    return re.sub(r"\s+", "", str(s or ""))


def _box_overlap_ratio(a, b):
    if not (isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == 4 and len(b) == 4):
        return 0.0
    ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    inter = ix * iy
    if inter <= 0:
        return 0.0
    area_a = max(1e-8, a[2] * a[3])
    area_b = max(1e-8, b[2] * b[3])
    return inter / min(area_a, area_b)


def item_field_kind(c, it):
    """提取条目的字段语义类别（独立于标题与展示文案，用于重整比对防错套）。"""
    if it.get("manual_added"):
        return "manual_added"
    code = str(it.get("code") or "").strip()
    if code:
        return f"code:{code.split(':', 1)[0]}"
    rid = it.get("rid")
    if rid:
        rec = next((r for r in (c.get("records") or []) if r.get("id") == rid), None)
        if rec and rec.get("field"):
            return f"rec:{rec['field']}"
        return "rec:unknown"
    return "free_text"


def build_item_source_anchor(c, d, it):
    """构建条目的不可变原件来源锚点（原件实例 + 原始页 + span/框 + 底层原文 + 相邻否定语境 + 字段语义）。"""
    pg = int(it.get("page") or 0)
    refs = d.get("refs") or []
    if 0 <= pg < len(refs) and isinstance(refs[pg], (list, tuple)) and len(refs[pg]) >= 2:
        src_inst, src_pg = str(refs[pg][0]), int(refs[pg][1])
    else:
        src_inst, src_pg = str(d.get("id") or ""), pg
    src_meta = next((s for s in (c.get("sources") or []) if isinstance(s, dict) and s.get("id") == src_inst), None)
    src_sha = str((src_meta or {}).get("sha") or d.get("sha") or "")

    raw_sids = list(it.get("sids") or ([it["sid"]] if it.get("sid") else []))
    sids = [str(x) for x in raw_sids if x]
    page_spans = [s for s in (d.get("spans") or []) if int(s.get("page") or 0) == pg]
    span_idx_by_id = {s["id"]: idx for idx, s in enumerate(page_spans)}
    matched_indices = sorted(span_idx_by_id[sid] for sid in sids if sid in span_idx_by_id)
    matched_spans = [page_spans[i] for i in matched_indices]

    if matched_spans:
        boxes = [list(s["box"]) for s in matched_spans if isinstance(s.get("box"), (list, tuple)) and len(s["box"]) == 4]
        span_texts = [str(s.get("text") or "") for s in matched_spans]
    else:
        raw_regs = list(it.get("regions") or ([it["box"]] if it.get("box") else []))
        boxes = [list(b) for b in raw_regs if isinstance(b, (list, tuple)) and len(b) == 4]
        span_texts = []
        if boxes:
            # 无 OCR span 绑定的手录框：记录框内重叠 span 原文以感知后续 OCR 变化
            for s in page_spans:
                if s.get("box") and any(_box_overlap_ratio(b, s["box"]) >= 0.25 for b in boxes):
                    span_texts.append(str(s.get("text") or ""))

    adj_neg_tokens = []
    if matched_indices:
        neighbor_idxs = []
        if matched_indices[0] > 0:
            neighbor_idxs.append(matched_indices[0] - 1)
        if matched_indices[-1] + 1 < len(page_spans):
            neighbor_idxs.append(matched_indices[-1] + 1)
        for ni in neighbor_idxs:
            adj_neg_tokens.extend(_ADJ_NEG_RE.findall(str(page_spans[ni].get("text") or "")))
    adj_neg_tokens = sorted(set(adj_neg_tokens))

    fkind = item_field_kind(c, it)
    fp_payload = dict(
        source_instance=src_inst,
        source_page=src_pg,
        sids=sorted(set(sids)),
        span_texts=[_norm_anchor_text(t) for t in span_texts],
        boxes=[[round(float(v), 3) for v in b] for b in boxes],
        adj_neg_tokens=adj_neg_tokens,
        field_kind=fkind,
    )
    content_fp = hashlib.sha256(
        json.dumps(fp_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]

    return dict(
        source_instance=src_inst,
        source_page=src_pg,
        source_sha=src_sha,
        sids=sids,
        boxes=boxes,
        span_texts=span_texts,
        adj_neg_tokens=adj_neg_tokens,
        field_kind=fkind,
        content_fp=content_fp,
    )


def _mark_manual_field(d, field_name):
    mf = d.setdefault("manual_fields", {})
    mf[field_name] = True
    d["manual"] = bool(any(mf.values()))


def group(title):
    for pattern, category in zip(
        (
            "执照|身份证|主体|授权委托",
            "合同|协议",
            "送货|验收|签收|退货|物流|交付|出库",
            "发票|回单|流水|收款|付款|转账|对账|收据|交易凭证",
            "微信|聊天|函|短信|邮件",
            "诉状|裁定|判决|答辩|诉讼|传票",
        ),
        GROUPS,
    ):
        if re.search(pattern, title):
            return category
    return GROUPS[-1]


def compact(s):
    return re.sub(r"\s+", "", s)


def page_info(lines):
    texts = [compact(l["text"]) for l in lines]
    header = next(
        (
            s
            for s in texts[:9]
            if HEAD.fullmatch(s) and not SKIP.match(s) and not re.search(r"[:：/，,。]", s)
        ),
        "",
    )
    num = total = None
    for t in texts[-4:] + texts[:2]:
        m = PAGE.match(t)
        if m:
            num, total = int(m[1]), int(m[2] or m[3] or 0)
            break
    ref = next((s for s in texts if re.match(r"(订单|合同|协议|发票)?编号[:：]", s)), "")
    return header, num, total, ref


def arrange(scanned):
    """Split on strong title boundaries. Join numbered scans only with matching identity."""
    batches, photos = [], []
    for source, pages in scanned:
        chunk = []
        for i, lines in enumerate(pages):
            h, n, total, ref = page_info(lines)
            part = dict(source=source, page=i, lines=lines, head=h, num=n, total=total, ref=ref)
            if source["filename"].lower().endswith((".png", ".jpg", ".jpeg")) and n:
                photos.append(part)
                continue
            if (
                chunk
                and h
                and n in (None, 1)
                and (
                    h != chunk[0]["head"]
                    or n == 1
                    or (ref and chunk[0]["ref"] and ref != chunk[0]["ref"])
                )
            ):
                batches.append(chunk)
                chunk = []
            chunk.append(part)
        if chunk:
            batches.append(chunk)
    groups = {}
    for part in photos:
        stem = Path(part["source"]["filename"]).stem
        name = re.sub(r"[-_ ]*(?:第)?\d+页?$", "", stem)
        token = part["ref"] or (
            name if name and name.lower() not in ("img", "image", "dsc", "微信图片", "扫描") else ""
        )
        if not token and part["total"] and part["total"] > 1:
            token = "printed-pages-" + str(part["total"])
        if token:
            groups.setdefault(token, []).append(part)
        else:
            batches.append([part])
    for seq in groups.values():
        seq.sort(key=lambda x: x["num"])
        heads = {x["head"] for x in seq if x["head"]}
        totals = {x["total"] for x in seq if x["total"]}
        if (
            (not totals or totals == {len(seq)})
            and len(heads) <= 1
            and [x["num"] for x in seq] == list(range(1, len(seq) + 1))
        ):
            batches.append(seq)
        else:
            batches.extend([[x] for x in seq])
    return batches


def warnings(d):
    pages = [page_info([s for s in d["spans"] if s["page"] == i]) for i in range(d["pages"])]
    nums = [n for _, n, _, _ in pages if n]
    msg = []
    if any(not t.strip() for t in d["text"]):
        msg.append("部分页面未识别到文字，请对照原件。")
    if any(pr.get("status") == "low_quality" for pr in d.get("page_records", [])):
        msg.append("部分页面识别文字极少或清晰度偏低，请对照原件检查。")
    if (
        nums
        and (nums[0] != 1 or any(b != a + 1 for a, b in zip(nums, nums[1:])))
        or any(total and total != d["pages"] for _, _, total, _ in pages)
    ):
        msg.append("原件页码可能缺失或顺序异常，请检查。")
    if any(re.search(r"续页|接上页", t[:200]) for t in d["text"][:1]) and not nums:
        msg.append("可能是续页，请检查是否需要与前一份材料合并。")
    return msg


def allocate(c):
    c["next_doc"] = max([int(d["id"][1:]) for d in c["docs"]] + [c.get("next_doc", 0)]) + 1
    return f"E{c['next_doc']:02}"


def build(c, parts, pack):
    eid = allocate(c)
    prs, spans, pages = ingest.build_pages_and_spans([x["lines"] for x in parts], eid)
    ex = ingest.extract_records(spans, pack)
    src = parts[0]["source"]
    title = parts[0]["head"] or re.sub(r"^0\d+-", "", Path(src["filename"]).stem)
    kind = ex["kind"]
    category = group(title)
    if category == GROUPS[-1]:
        category = group(kind)
    initial = dict(
        kind=kind, page=0, box=None, seller="", buyer="", order="", note="", amount="", date=""
    )
    for r in ex["records"]:
        if not initial[r["field"]]:
            initial[r["field"]] = r["value"]
        if r["field"] in ("amount", "note") and not initial["box"]:
            initial.update(page=r["page"], box=r["box"])
    d = dict(
        id=eid,
        sha=src["sha"],
        filename=src["filename"],
        title=title,
        category=category,
        refs=[[x["source"]["id"], x["page"]] for x in parts],
        pages=len(pages),
        page_records=prs,
        spans=spans,
        checked=False,
        doubtful=False,
        text=["\n".join(s["text"] for s in page) for page in pages],
        initial=initial,
        **initial,
    )
    c["docs"].append(d)
    skeleton.attach_doc_records(c, d, ex["records"], pack)
    skeleton.sync_doc_from_records(c, d)
    initialize(c, d)
    return d


@lru_cache(maxsize=32)
def legacy_positions(folder, pages):
    # Pre-Span cases kept the page image, but only one bounding box per document.
    paths = [folder / f"{i}.png" for i in range(pages)]
    try:
        rows = subprocess.check_output([vision_binary(BASE), *paths], timeout=180).decode().splitlines()
        return [json.loads(row) for row in rows]
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def restore_positions(d, folder):
    pages = legacy_positions(folder, d["pages"])
    for s in d["spans"]:
        if s.get("engine") != "legacy" or s["page"] >= len(pages):
            continue
        hits = [row for row in pages[s["page"]] if compact(row["text"]) == compact(s["text"])]
        if len(hits) == 1:
            s.update(box=hits[0]["box"], engine="legacy-located")


def prepare(c, folder=None):
    if "sources" not in c:
        c["sources"] = [
            dict(id=d["id"], filename=d["filename"], sha=d["sha"], pages=d["pages"]) for d in c["docs"]
        ]
    c.setdefault("brief", "")
    c.setdefault("name", "")
    c.setdefault("custom_groups", [])
    for d in c["docs"]:
        d.setdefault("refs", [[d["id"], i] for i in range(d["pages"])])
        d.setdefault("category", group(d["title"] + d["kind"]))
        d.setdefault("ignored", False)
        if "items" not in d:
            if folder and any(s.get("engine") == "legacy" for s in d["spans"]):
                restore_positions(d, folder / d["id"])
            initialize(c, d)
    return c


def name(c):
    if c.get("name"):
        return c["name"]
    active = [d for d in (c.get("docs") or []) if not d.get("ignored")]
    for d in active:
        if d.get("seller") and d.get("buyer"):
            is_sales_confirmed = bool(c.get("demo")) or (
                c.get("cause_confirmed") is True and "买卖" in str(c.get("cause") or "")
            )
            return f"{d['seller']} 与 {d['buyer']}" + (" · 买卖合同纠纷" if (d["kind"] == "合同" and is_sales_confirmed) else "")
    return active[0]["title"] if active else "未命名案卷"


def item_id(key):
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def linked_text(r):
    v = r["value"]
    q = compact(r.get("quote", ""))
    label = re.split("[：:]", q)[0] if re.search("[:：]", q) else ""
    if not 1 <= len(label) <= 10:
        label = r["label"]
    if r["field"] == "amount" and v:
        v = skeleton.fmt_money(v) + " 元"
    if r["field"] == "date":
        v = re.sub(r"(\d{4})-0?(\d+)-0?(\d+)", r"\1年\2月\3日", v)
    return label, f"{label}为{v}。"


def make_item(label, text, s, rid=None):
    sid = s.get("id") if not rid else s.get("span_id")
    if not rid and s.get("sid"):
        sid = s["sid"]
    sids = list(s["sids"]) if not rid and s.get("sids") else ([sid] if sid else [])
    regions = (
        list(s["regions"])
        if not rid and s.get("regions")
        else ([s["box"]] if s.get("box") else [])
    )
    return dict(
        id=item_id(rid or (",".join(sids) if len(sids) > 1 else sid)),
        title=label,
        text=text,
        page=s["page"],
        box=s.get("box") or (regions[0] if regions else None),
        regions=regions,
        sid=sid,
        sids=sids,
        rid=rid,
        status="pending",
    )


def candidates(c, d):
    result, seen, mapped = [], set(), {}
    spans = d["spans"]
    for r in skeleton.active_records(c, d["id"]):
        if not r["value"]:
            continue
        s = next((x for x in spans if x["id"] == r.get("span_id")), None)
        if not s:
            s = next((x for x in spans if r.get("quote") and x["text"] == r["quote"]), None)
        if not s and r.get("engine") == "legacy" and r.get("initial_value"):
            s = next(
                (x for x in spans if ingest.is_grounded(r["field"], r["initial_value"], x["text"])), None
            )
        label, text = linked_text(r)
        it = make_item(label, text, r, r["id"])
        if s:
            it.update(
                sid=s["id"],
                sids=[s["id"]],
                box=s.get("box") or r.get("box"),
                regions=[s["box"]] if s.get("box") else it["regions"],
                page=s["page"],
            )
            mapped.setdefault(s["id"], []).append(it)
        else:
            result.append(it)

    all_blocks = []
    for pg in range(d.get("pages", 1)):
        page_spans = [s for s in spans if s.get("page") == pg]
        zh_chars_on_page = sum(len(re.findall(r"[\u4e00-\u9fff]", s.get("text") or "")) for s in page_spans)
        # 逐页处理：已映射到旧版结构化字段的行保持独立，其余按通用排版聚合成自然段块
        unmapped_run = []

        def flush_run():
            nonlocal unmapped_run
            if not unmapped_run:
                return
            for blk in layout.group_blocks(unmapped_run, page=pg):
                all_blocks.append(blk)
                line = blk["text"].strip()
                key = compact(line)
                if (
                    not key
                    or (
                        key in seen
                        and re.match(
                            r"^(订单编号|卖方|买方|签约日期|发货人|收货人|销售方|购买方|付款人|收款人)[：:]",
                            key,
                        )
                    )
                    or PAGE.fullmatch(key)
                    or SKIP.match(key)
                    or key == compact(d["title"])
                    or (zh_chars_on_page >= 15 and UPPER_EN_DECOR.fullmatch(line))
                    or (ORPHAN_LABEL.fullmatch(key) and key.endswith(("：", ":")))
                    or (len(key) <= 2 and not re.search(r"\d", key))
                ):
                    continue
                seen.add(key)
                m = re.match(r"^([^：:]{1,10})[：:]\s*(.+)", line)
                if m and not re.search(r"\d[:：]\d\d", line) and len(line) <= 80:
                    label, value = m.groups()
                    if label.endswith(("约定", "条款", "备注", "用途", "说明")):
                        text = value
                    elif label.endswith(("至", "于")):
                        text = label + "：" + value
                    else:
                        text = label + "为" + value
                    text = text.rstrip("。") + "。"
                else:
                    label = next(
                        (
                            x
                            for x in [
                                "质量异议",
                                "违约责任",
                                "付款期限",
                                "管辖",
                                "对账",
                                "退货",
                                "交付",
                                "验收",
                                "签收",
                                "利息",
                                "保证",
                            ]
                            if x in line
                        ),
                        "段落摘录" if blk["kind"] == "paragraph" else "原文摘录",
                    )
                    text = line
                result.append(make_item(label, text, blk))
            unmapped_run = []

        for s in page_spans:
            if s["id"] in mapped:
                flush_run()
                result.extend(mapped[s["id"]])
                seen.add(compact(s["text"]))
            elif _is_watermark_noise_span(s):
                # 扫描条码与低置信印章/底纹碎噪不参与段落拼接与事实候选（原始 span 100% 保留在识别全文）
                continue
            else:
                unmapped_run.append(s)
        flush_run()
    d["blocks"] = all_blocks
    return result


def priority(item, brief):
    title = item["title"]
    body = item["text"]
    body_c = compact(body)
    text = title + body
    score = 0
    if len(body_c) <= 4 or BLANK_TEMPLATE.fullmatch(body_c):
        score -= 10
    elif re.search(r"_{2,}|自年月|至年月", body_c) and not re.search(r"\d{2,}", body_c):
        score -= 5
    if UPPER_EN_DECOR.fullmatch(body.strip()):
        score -= 8
    if re.search(r"中华人民共和国.*(?:制|印制)$", body_c):
        score -= 3
    for pattern, weight in [
        ("订单编号|合同编号|备注|单价", -2),
        ("证书编号|统一社会信用代码|法定代表人|名称|住所|有效期", 3),
        ("日期|标的|货品|项目|用途|交货", 3),
        ("买方|卖方|收款人|付款人|发货人|收货人|销售方|购买方|退货方|接收方", 4),
        ("支付|付款约定|付款期限|违约|签收|状态", 6),
        ("金额|总价|合计", 9),
    ]:
        if re.search(pattern, title):
            score += weight
    # 从正文内容本身评估实质信息量（不依赖案情 brief 或旧版买卖合同字段名）
    if re.search(r"\d[\d,.]*(?:\.\d+)?\s*(?:万元|元/月|元|小时|天)", body):
        score += 7
    if re.search(r"(?:19|20)\d\d[年./-]\d{1,2}[月./-]\d{1,2}日?", body):
        score += 4
    if re.search(r"解除|调岗|调整|薪酬|基本工资|岗位工资|退还|缺勤|脱岗|违约|赔偿|送达|固定期限|试用期|加班|社保", body):
        score += 5
    if len(body_c) >= 28:
        score += 3
    for topic in [
        "付款|货款|价款|转账|对账|总价|金额|工资|薪酬|退还",
        "退货|质量|验收|瑕疵|异议",
        "交付|送货|签收|收货|发货|送达",
        "管辖|法院|仲裁",
        "违约|赔偿|利息|解除|调岗|脱岗|缺勤|工伤",
    ]:
        if re.search(topic, brief) and re.search(topic, text):
            score += 10
    return score


def bundle(d, ranked):
    combined = 0
    # Present related passages together, while retaining each source and review state.
    for page in range(d["pages"]):
        entries = [x for x in d["items"] if x["page"] == page]
        for labels in (
            ("卖方", "买方", "签约日期"),
            ("标的物", "含税单价", "合同总价"),
            ("发货人", "收货人", "送货日期"),
            ("销售方", "购买方", "开票日期"),
            ("付款人", "收款人", "转账日期"),
            ("退货方", "接收方", "退货日期"),
        ):
            batch = [x for x in entries if x["title"] in labels]
            if (
                len(batch) == 3
                and set(x["title"] for x in batch) == set(labels)
                and any(x["key"] for x in batch)
            ):
                for it in batch:
                    if not it.get("pinned"):
                        it["key"] = True
                if all(it["key"] for it in batch):
                    combined += 2
    count = sum(x["key"] for x in d["items"]) - combined
    for index in ranked:
        it = d["items"][index]
        if count >= 4:
            break
        if not it["key"] and not it.get("pinned"):
            it["key"] = True
            count += 1


TOPIC_BAN = re.compile(
    r"违约|违纪|定性|恶意|拒不|自认|属实|无效|违法|欺诈|虚假|败诉|胜诉|应当承担|构成工伤"
)


def allowed_ai_indices(d, ranked=None):
    items = d["items"]
    if d.get("profile"):
        return [
            i
            for i, x in enumerate(items[:60])
            if x.get("code") not in ("identity", "address", "birth")
        ]
    order = ranked if ranked is not None else list(range(len(items)))
    # 过滤空白模板碎片后取优先级最高的 32 段（按原文档顺序呈给模型，避免被页首空行淹没）
    useful = [i for i in order if not BLANK_TEMPLATE.fullmatch(compact(items[i]["text"]))]
    picked = (useful or order)[:32]
    return sorted(picked)


def rank(c, docs, ai=False, model_dir=None, on_progress=None):
    jobs, targets = [], []
    for d in docs:
        items = d["items"]
        if d.get("profile"):
            # chat 类材料由会话级 chat_summary 统一推理并反标重点，跳过单图重复 LLM 推理
            if d.get("profile") == "chat":
                continue
            if ai and items:
                # The model can prioritise whole events, not invent evidence or assign amounts.
                sent = allowed_ai_indices(d)
                if sent:
                    targets.append((d, sent, set(sent)))
                    jobs.append(
                        {
                            "任务": "事件核对",
                            "案情": c["brief"][:1200],
                            "材料": d["title"],
                            "事件": {
                                i + 1: items[i]["title"] + " " + items[i]["text"][:180] for i in sent
                            },
                        }
                    )
            continue
        ranked = sorted(range(len(items)), key=lambda i: -priority(items[i], c["brief"]))
        d["reader"] = "rules"
        for i, it in enumerate(items):
            if not it.get("pinned"):
                it["key"] = i in ranked[:5]
        bundle(d, ranked)
        if ai and items:
            sent = allowed_ai_indices(d, ranked)
            if sent:
                targets.append((d, ranked, set(sent)))
                jobs.append(
                    {
                        "案情": c["brief"][:1200],
                        "材料": d["title"],
                        "原文": {i + 1: items[i]["text"][:260] for i in sent},
                    }
                )
    if not jobs or not ai_runner.available(model_dir):
        return
    answers = ai_runner.run_jobs(jobs, model_dir=model_dir, on_progress=on_progress)
    if not isinstance(answers, list):
        return
    for (d, ranked, allowed), ans in zip(targets, answers):
        if not isinstance(ans, dict) or not isinstance(ans.get("key"), list):
            continue
        selected = list(
            dict.fromkeys(
                int(i) - 1
                for i in ans["key"]
                if re.fullmatch(r"[0-9]{1,6}", str(i)) and int(i) - 1 in allowed
            )
        )
        if not selected:
            continue
        d["reader"] = "qwen"
        if d.get("profile"):
            for i, x in enumerate(d["items"]):
                if x.get("pinned") or x.get("edited") or not x.get("code"):
                    continue
                code = x["code"].split(":")[0]
                if code in ("punch", "msg", "imaging", "details", "team", "opinion", "stats"):
                    x["key"] = x.get("default_key", x["key"]) or i in selected[:3]
                    x["ai_selected"] = i in selected[:3]
            continue
        mf = d.get("manual_fields") or {}
        cat_locked = bool(mf.get("category")) or (bool(d.get("manual")) and not mf)
        title_locked = bool(mf.get("title")) or (bool(d.get("manual")) and not mf)
        if d["category"] == GROUPS[-1] and not cat_locked and ans.get("category") in GROUPS:
            d["category"] = ans["category"]
        title = ans.get("title")
        if (
            not title_locked
            and d["title"] == Path(d["filename"]).stem
            and isinstance(title, str)
            and title not in ("材料短名称", "材料名称", "材料标题")
            and 1 < len(title) < 28
        ):
            d["title"] = title

        def score(i):
            return priority(d["items"][i], c["brief"]) + (8 if i in selected else 0)

        best = sorted(ranked, key=lambda i: -score(i))[:5]
        for i, it in enumerate(d["items"]):
            if not it.get("pinned"):
                it["key"] = i in best
            topics = ans.get("topics")
            if isinstance(topics, dict) and it["title"] in ("原文摘录", "段落摘录"):
                topic = topics.get(str(i + 1))
                if isinstance(topic, str) and 1 < len(topic) <= 10 and not TOPIC_BAN.search(topic):
                    it["title"] = topic
        bundle(d, sorted(ranked, key=lambda i: -score(i)))


def initialize(c, d):
    for s in d["spans"]:
        if s.get("engine") == "legacy":
            s["box"] = None
    d["marks"] = []
    d["ocr_ok"] = []
    d["items"] = candidates(c, d)
    d["warnings"] = warnings(d)
    rank(c, [d])
    if d["checked"]:
        for it in d["items"]:
            if it["rid"]:
                it["status"] = "confirmed"


def get(seq, ident):
    obj = next((x for x in seq if x["id"] == ident), None)
    if obj is None:
        raise ValueError("内容已变更，请刷新页面")
    return obj


def bounded(value, limit=4000, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValueError(f"请检查文字内容，最多 {limit} 字")
    return value.strip()


def anchor(d, body):
    pg, box = body.get("page"), body.get("box")
    if type(pg) is not int or not 0 <= pg < d["pages"]:
        raise ValueError("页码无效")
    if box is not None and not (
        isinstance(box, list)
        and len(box) == 4
        and all(type(v) in (int, float) and 0 <= v <= 1 for v in box)
        and box[2] > 0
        and box[3] > 0
        and box[0] + box[2] <= 1.001
        and box[1] + box[3] <= 1.001
    ):
        raise ValueError("标注范围无效")
    return dict(page=pg, box=box)


def sync_legacy(c, d, status=None):
    """Synchronize the old field editor without confirming unrelated passages."""
    existing = {r["id"]: r for r in skeleton.active_records(c, d["id"]) if r["value"]}
    for item in list(d["items"]):
        if not item.get("rid"):
            continue
        r = existing.pop(item["rid"], None)
        if r is None:
            d["items"].remove(item)
            continue
        item["title"], item["text"] = linked_text(r)
        item["status"] = r["status"]
    for r in existing.values():
        it = make_item(*linked_text(r), r, r["id"])
        it.update(key=True, status=r["status"])
        d["items"].append(it)


def update_ocr(c, d, body, pack):
    pg = anchor(d, body)["page"]
    lines = body.get("lines", {})
    before = {s["id"]: s for s in d["spans"] if s["page"] == pg}
    if not isinstance(lines, dict) or not set(lines) <= before.keys():
        raise ValueError("文字行已变化，请刷新")
    if not before and body.get("new"):
        s = dict(
            id="S-" + uuid.uuid4().hex,
            text="",
            page=pg,
            box=None,
            engine="manual",
            score=None,
            origin="top-left",
        )
        d["spans"].append(s)
        before[s["id"]] = s
        lines[s["id"]] = body["new"]
    changed = set()
    for sid, text in lines.items():
        s = before[sid]
        text = bounded(text, 6000, True)
        if text != s["text"]:
            s.setdefault("original", s["text"])
            s["text"] = text
            changed.add(sid)
    if changed:
        d["text"][pg] = "\n".join(s["text"] for s in before.values())
        d["page_records"][pg].update(
            span_count=len(before),
            status="parsed" if d["text"][pg].strip() else "failed",
            reason="" if d["text"][pg].strip() else "本页未识别到任何文字，请人工查看原件",
        )
        if d.get("profile") and d.get("profiles", {}).get(evidence.ref_key(d["refs"][pg]), d["profile"]):
            if pg in d["ocr_ok"]:
                d["ocr_ok"].remove(pg)
            evidence.refresh(d, changed)
            if body.get("confirm"):
                d["ocr_ok"].append(pg)
            return
        fresh = ingest.extract_records(d["spans"], pack)["records"]
        used = set()
        for it in d["items"]:
            it_sids = list(it.get("sids") or ([it["sid"]] if it.get("sid") else []))
            hit_sids = set(it_sids) & changed
            if not hit_sids:
                continue
            it["status"] = "pending"
            it.pop("human_verified", None)
            if it.get("rid"):
                r = get(c["records"], it["rid"])
                new = next(
                    (x for x in fresh if x["span_id"] == it["sid"] and x["field"] == r["field"]), None
                )
                used.add((it["sid"], r["field"]))
                r["status"] = "pending"
                r.setdefault("raw_quote", r["quote"])
                r["quote"] = before[it["sid"]]["text"]
                if new and not it.get("edited") and r["value"] == r["initial_value"]:
                    r["value"] = r["initial_value"] = new["value"]
                    it["title"], it["text"] = linked_text(r)
                    it.pop("recheck", None)
                else:
                    it["recheck"] = True
                r["grounded"] = ingest.is_grounded(r["field"], r["value"], r["quote"])
                r["fingerprint"] = skeleton.record_fp(r)
            elif it.get("edited"):
                it["recheck"] = True
            else:
                rebuilt = layout._join_texts([before[sid]["text"] for sid in it_sids if sid in before])
                it.update(
                    text=rebuilt,
                    title="段落摘录" if len(it_sids) > 1 else "原文摘录",
                )
        for x in fresh:
            sid, field = x["span_id"], x["field"]
            if sid not in changed or (sid, field) in used or skeleton.active_records(c, d["id"], field):
                continue
            rec = skeleton.add_record(
                c, d["id"], field, x["value"], "pending", "修订识别文字", pg, stamp(), pack
            )
            rec.update(
                span_id=sid,
                box=x["box"],
                raw_quote=before[sid].get("original", before[sid]["text"]),
                quote=before[sid]["text"],
                initial_value=x["value"],
            )
            rec["grounded"] = ingest.is_grounded(field, rec["value"], rec["quote"])
            d["items"] = [
                i
                for i in d["items"]
                if sid not in (i.get("sids") or ([i["sid"]] if i.get("sid") else []))
                or i.get("edited")
                or i.get("rid")
            ]
            d["items"].append(dict(make_item(*linked_text(rec), rec, rec["id"]), key=True))
        d["items"] = [i for i in d["items"] if i["text"]]
        existing_sids = {
            sid for i in d["items"] for sid in (i.get("sids") or ([i["sid"]] if i.get("sid") else []))
        }
        for it in candidates(c, d):
            it_sids = set(it.get("sids") or ([it["sid"]] if it.get("sid") else []))
            if (it_sids & changed) and not (it_sids & existing_sids):
                d["items"].append(dict(it, key=True))
                existing_sids |= it_sids
        d["warnings"] = warnings(d)
        d["checked"] = False
        skeleton.sync_doc_from_records(c, d)
        if pg in d["ocr_ok"]:
            d["ocr_ok"].remove(pg)
    if body.get("confirm") and pg not in d["ocr_ok"]:
        d["ocr_ok"].append(pg)


def _remap_deliverable_merged_ids(c, target_id, merged_ids):
    """合并材料后仅迁并被选中的旧 doc_id，绝不改变未选成员归属，也不静默改变整组排除状态。"""
    if not merged_ids:
        return False
    merged_set = set(merged_ids)
    had_excluded_member = False
    custom_excluded = c.get("evidence_excluded")
    if isinstance(custom_excluded, list):
        had_excluded_member = any(
            isinstance(ex, dict) and ex.get("doc_id") in merged_set for ex in custom_excluded
        )
        c["evidence_excluded"] = [
            ex for ex in custom_excluded if isinstance(ex, dict) and ex.get("doc_id") not in merged_set
        ]
    custom_groups = c.get("evidence_groups")
    if isinstance(custom_groups, list):
        target_group = next(
            (g for g in custom_groups if isinstance(g, dict) and target_id in (g.get("docs") or [])),
            None,
        )
        new_groups = []
        for g in custom_groups:
            if not isinstance(g, dict):
                continue
            orig_docs = list(g.get("docs") or [])
            if g is target_group:
                # 仅清理已在 target_group 内重复出现的被合并 ID
                g["docs"] = [did for did in orig_docs if did not in merged_set]
                if target_id not in g["docs"]:
                    g["docs"].insert(0, target_id)
                new_groups.append(g)
                continue
            touched = [did for did in orig_docs if did in merged_set]
            if not touched:
                if orig_docs:
                    new_groups.append(g)
                continue
            if g.get("excluded"):
                had_excluded_member = True
            # 未选中的成员保留在原组，绝不连带迁入其他组！
            remaining = [did for did in orig_docs if did not in merged_set]
            if remaining:
                g["docs"] = remaining
                new_groups.append(g)
            else:
                # 整组全部被并入 target：仅当排除状态一致时，将人工证明目的/备注安全归并到 target_group
                if target_group is None:
                    g["docs"] = [target_id]
                    target_group = g
                    new_groups.append(g)
                elif bool(g.get("excluded")) == bool(target_group.get("excluded")):
                    for field in ("purpose", "note"):
                        val = str(g.get(field) or "").strip()
                        if val and val not in str(target_group.get(field) or ""):
                            cur = str(target_group.get(field) or "").strip()
                            target_group[field] = f"{cur}；{val}" if cur else val
                    if not target_group.get("form") and g.get("form"):
                        target_group["form"] = g["form"]
        c["evidence_groups"] = new_groups
    return had_excluded_member


def _propagate_split_deliverable_state(c, src_id, new_id):
    """拆分材料时，新拆出的材料继承原材料的自定义证据组或排除状态，防止被排除页重新漏入对外目录。"""
    custom_excluded = c.get("evidence_excluded")
    if isinstance(custom_excluded, list):
        hit = next((ex for ex in custom_excluded if isinstance(ex, dict) and ex.get("doc_id") == src_id), None)
        if hit and not any(isinstance(ex, dict) and ex.get("doc_id") == new_id for ex in custom_excluded):
            custom_excluded.append(dict(doc_id=new_id, reason=hit.get("reason") or "随拆分继承移出对外目录"))
    custom_groups = c.get("evidence_groups")
    if isinstance(custom_groups, list):
        for g in custom_groups:
            if isinstance(g, dict) and src_id in (g.get("docs") or []) and new_id not in g["docs"]:
                idx = g["docs"].index(src_id)
                g["docs"].insert(idx + 1, new_id)
                break


def _rebind_chat_claims(c):
    """拆并材料后按 item ID / span ID 重绑 chat_claims 锚点，防止聊天陈述丢失。"""
    claims = c.get("chat_claims")
    if not isinstance(claims, list) or not claims:
        return
    item_loc = {}
    sid_loc = {}
    for doc in c.get("docs") or []:
        for it in doc.get("items") or []:
            item_loc[it["id"]] = (doc["id"], int(it.get("page") or 0))
        for sp in doc.get("spans") or []:
            sid_loc[sp["id"]] = (doc["id"], int(sp.get("page") or 0))
    for cl in claims:
        if not isinstance(cl, dict):
            continue
        for a in cl.get("anchors") or []:
            if not isinstance(a, dict):
                continue
            hit = item_loc.get(a.get("item"))
            if not hit:
                for sid in a.get("sids") or []:
                    if sid in sid_loc:
                        hit = sid_loc[sid]
                        break
            if hit:
                a["doc"], a["page"] = hit


def _refresh_doc_profile_after_split(doc):
    """拆分后根据保留页的 profiles 重新确定文档主 profile。"""
    profs_map = doc.get("profiles") or {}
    if not profs_map:
        return
    kept = {}
    vals = []
    for ref in doc.get("refs") or []:
        k = evidence.ref_key(ref)
        if k in profs_map:
            kept[k] = profs_map[k]
            if profs_map[k]:
                vals.append(profs_map[k])
    doc["profiles"] = kept
    if vals:
        doc["profile"] = vals[0]
    else:
        doc["profile"] = None


def organize(c, d, body):
    """Reparent page-bound content together, without touching the original files.

    支持单页/多页拆分（split）、统一页分组重组（recompose）以及双文件或任意多文件有序合并（merge: other / others / docs）。
    """
    op = body["op"]
    total = Counter(tuple(ref) for doc in c["docs"] for ref in doc["refs"])
    if op == "recompose":
        raw_groups = body.get("groups")
        if not isinstance(raw_groups, list) or not raw_groups:
            raise ValueError("请提供有效的页面分组方案")
        n_pages = len(d["refs"])
        if n_pages <= 0:
            raise ValueError("当前材料没有可重组的页面")
        parsed_groups = []
        seen_keys = set()
        flat_pages = []
        for gi, g in enumerate(raw_groups):
            if not isinstance(g, dict):
                raise ValueError("页面分组格式有误")
            raw_pages = g.get("pages")
            if not isinstance(raw_pages, list) or not raw_pages:
                raise ValueError("每个分组至少包含 1 页")
            for p in raw_pages:
                if type(p) is not int or not 0 <= p < n_pages:
                    raise ValueError("页码超出范围或格式无效")
            key = str(g.get("key") or f"g{gi}")
            if key in seen_keys:
                raise ValueError("分组标识重复")
            seen_keys.add(key)
            flat_pages.extend(raw_pages)
            parsed_groups.append(
                dict(
                    key=key,
                    title=bounded(g.get("title") or d.get("title") or "未命名材料", 180),
                    category=g.get("category"),
                    pages=list(raw_pages),
                    ignored=bool(g.get("ignored", False)),
                    ignored_reason=g.get("ignored_reason"),
                )
            )
        if len(flat_pages) != n_pages or sorted(flat_pages) != list(range(n_pages)):
            raise ValueError("页码分配不完整或存在重复，已取消调整")
        if len(parsed_groups) == 1 and parsed_groups[0]["ignored"] and not d.get("ignored"):
            raise ValueError("整份材料的忽略请在目录行操作")

        retain_key = body.get("retain_key")
        if retain_key is not None:
            retain_idx = next((i for i, g in enumerate(parsed_groups) if g["key"] == str(retain_key)), None)
            if retain_idx is None:
                raise ValueError("指定的保留分组不存在")
        else:
            retain_idx = next((i for i, g in enumerate(parsed_groups) if not g["ignored"]), 0)

        structural_change = not (
            len(parsed_groups) == 1
            and parsed_groups[0]["pages"] == list(range(n_pages))
            and parsed_groups[0]["ignored"] == bool(d.get("ignored"))
        )

        orig_id = d["id"]
        orig_idx = c["docs"].index(d)
        orig_refs = list(d["refs"])
        orig_page_records = list(d.get("page_records") or [])
        orig_text = list(d.get("text") or [])
        orig_ocr_ok = set(d.get("ocr_ok") or [])
        orig_spans = list(d.get("spans") or [])
        orig_items = list(d.get("items") or [])
        orig_marks = list(d.get("marks") or [])
        orig_blinds = list(d.get("blind_regions") or [])
        orig_turns = dict(d.get("turns") or {})
        orig_profiles = dict(d.get("profiles") or {})
        orig_removed = list(d.get("removed_items") or [])
        orig_cat = d.get("category") or GROUPS[-1]
        orig_checked = bool(d.get("checked"))

        if not structural_change:
            g0 = parsed_groups[0]
            cat = ensure_group(c, g0["category"]) if isinstance(g0["category"], str) and g0["category"].strip() else orig_cat
            if g0["title"] != d.get("title"):
                _mark_manual_field(d, "title")
            if cat != orig_cat:
                _mark_manual_field(d, "category")
            d.update(title=g0["title"], category=cat)
            return d

        result_docs = []
        page_map = {}
        for gi, g in enumerate(parsed_groups):
            if gi == retain_idx:
                doc_obj = d
            else:
                new_id = allocate(c)
                doc_obj = {**d, "id": new_id}
                # 占位防止同一次循环 allocate 冲突
                c["docs"].append(doc_obj)
            pages = g["pages"]
            old_to_new = {p: ni for ni, p in enumerate(pages)}
            doc_obj["refs"] = [orig_refs[p] for p in pages]
            doc_obj["page_records"] = [
                dict(orig_page_records[p], page=ni) for ni, p in enumerate(pages) if p < len(orig_page_records)
            ]
            doc_obj["text"] = [orig_text[p] for p in pages if p < len(orig_text)]
            doc_obj["ocr_ok"] = [ni for ni, p in enumerate(pages) if p in orig_ocr_ok]
            doc_obj["spans"] = [dict(x, page=old_to_new[x["page"]]) for x in orig_spans if x["page"] in old_to_new]
            doc_obj["items"] = [dict(x, page=old_to_new[x["page"]]) for x in orig_items if x["page"] in old_to_new]
            doc_obj["marks"] = [dict(x, page=old_to_new[x["page"]]) for x in orig_marks if x["page"] in old_to_new]
            blinds = [
                dict(b, page=old_to_new[int(b.get("page", 0))])
                for b in orig_blinds
                if int(b.get("page", 0)) in old_to_new
            ]
            if blinds:
                doc_obj["blind_regions"] = blinds
            else:
                doc_obj.pop("blind_regions", None)
            ref_keys = {evidence.ref_key(ref) for ref in doc_obj["refs"]}
            turn_keys = {"/".join(map(str, ref)) for ref in doc_obj["refs"]}
            doc_obj["turns"] = {k: v for k, v in orig_turns.items() if k in turn_keys}
            doc_obj["profiles"] = {k: v for k, v in orig_profiles.items() if k in ref_keys}
            _refresh_doc_profile_after_split(doc_obj)
            doc_obj["removed_items"] = list(orig_removed) if doc_obj is d else []
            doc_ref_set = {
                (str(r[0]), int(r[1]))
                for r in (doc_obj.get("refs") or [])
                if isinstance(r, (list, tuple)) and len(r) >= 2
            }
            doc_obj["removed_records"] = [
                dict(r)
                for r in (d.get("removed_records") or [])
                if (
                    isinstance(r.get("source_anchor"), dict)
                    and (str(r["source_anchor"].get("source_instance") or ""), int(r["source_anchor"].get("source_page") or -1))
                    in doc_ref_set
                )
                or (not isinstance(r.get("source_anchor"), dict) and doc_obj is d)
            ]
            doc_obj["kind"] = ingest.extract_records(doc_obj["spans"])["kind"]
            doc_obj["title"] = g["title"]
            raw_cat = g["category"]
            if isinstance(raw_cat, str) and raw_cat.strip():
                doc_obj["category"] = ensure_group(c, raw_cat)
            else:
                doc_obj["category"] = orig_cat
            _mark_manual_field(doc_obj, "structure")
            if g["title"] != d.get("title") or doc_obj is not d:
                _mark_manual_field(doc_obj, "title")
            if doc_obj["category"] != orig_cat:
                _mark_manual_field(doc_obj, "category")
            doc_obj.pop("page_roles", None)
            if g["ignored"]:
                doc_obj["ignored"] = True
                doc_obj["ignored_reason"] = bounded(g.get("ignored_reason") or "整理时抽出忽略", 160)
                doc_obj["ignored_at"] = stamp()
            else:
                doc_obj["ignored"] = False
                doc_obj.pop("ignored_reason", None)
                doc_obj.pop("ignored_at", None)
            for ni, p in enumerate(pages):
                page_map[p] = (doc_obj["id"], ni)
            result_docs.append(doc_obj)

        # 移除临时占位并按精确分组顺序放回 orig_idx
        new_ids = {doc["id"] for doc in result_docs if doc is not d}
        c["docs"] = [x for x in c["docs"] if x["id"] not in new_ids]
        c["docs"][orig_idx : orig_idx + 1] = result_docs

        touched_ids = {doc["id"] for doc in result_docs}
        for r in c["records"]:
            if r["doc_id"] == orig_id and r["page"] in page_map:
                new_did, new_pg = page_map[r["page"]]
                r.update(doc_id=new_did, page=new_pg)
            if r["doc_id"] in touched_ids and r["status"] != "retracted":
                if r["status"] != "doubtful":
                    r["status"] = "pending"
                r["fingerprint"] = skeleton.record_fp(r)

        for doc in result_docs:
            if doc["id"] != orig_id and not doc.get("ignored"):
                _propagate_split_deliverable_state(c, orig_id, doc["id"])
        if any(doc.get("ignored") for doc in result_docs):
            c.pop("auto_cues", None)

        touched = result_docs
        had_excluded_merged = False
        _ = orig_checked
    elif op == "split":
        at = body.get("at")
        if type(at) is not int or not 0 < at < d["pages"]:
            raise ValueError("请选择拆分位置")
        other = {
            **d,
            "id": allocate(c),
            "title": bounded(body.get("title"), 180),
            "manual": True,
            "manual_fields": {"title": True, "structure": True},
            "ignored": bool(d.get("ignored")),
        }
        _mark_manual_field(d, "structure")
        if not other["ignored"]:
            other.pop("ignored_reason", None)
            other.pop("ignored_at", None)
        c["docs"].insert(c["docs"].index(d) + 1, other)
        src, dest, offset = d, other, -at
        for key in ("refs", "page_records", "text"):
            other[key], d[key] = d[key][at:], d[key][:at]
        other["ocr_ok"], d["ocr_ok"] = (
            [n - at for n in d["ocr_ok"] if n >= at],
            [n for n in d["ocr_ok"] if n < at],
        )
        for key in ("spans", "items", "marks"):
            other[key], d[key] = (
                [x for x in d[key] if x["page"] >= at],
                [x for x in d[key] if x["page"] < at],
            )
        if d.get("blind_regions"):
            blinds = list(d.get("blind_regions") or [])
            d["blind_regions"] = [dict(b) for b in blinds if int(b.get("page", 0)) < at]
            other["blind_regions"] = [
                dict(b, page=int(b.get("page", 0)) - at) for b in blinds if int(b.get("page", 0)) >= at
            ]
        else:
            other.pop("blind_regions", None)
        other["kind"] = ingest.extract_records(other["spans"])["kind"]
        inferred_cat = group(other["title"] + other["kind"])
        other["category"] = d["category"] if inferred_cat == GROUPS[-1] and d.get("category") else inferred_cat
        for key in ("spans", "items", "marks"):
            for x in dest[key]:
                x["page"] += offset
        for r in c["records"]:
            if r["doc_id"] == src["id"] and r["page"] >= at:
                r.update(doc_id=dest["id"], page=r["page"] + offset)
            if r["doc_id"] in (src["id"], dest["id"]) and r["status"] != "retracted":
                if r["status"] != "doubtful":
                    r["status"] = "pending"
                r["fingerprint"] = skeleton.record_fp(r)
        for doc in (d, other):
            _refresh_doc_profile_after_split(doc)
            doc.pop("page_roles", None)
            doc_ref_set = {
                (str(r[0]), int(r[1]))
                for r in (doc.get("refs") or [])
                if isinstance(r, (list, tuple)) and len(r) >= 2
            }
            if doc.get("removed_records"):
                doc["removed_records"] = [
                    dict(r)
                    for r in (doc.get("removed_records") or [])
                    if (
                        isinstance(r.get("source_anchor"), dict)
                        and (str(r["source_anchor"].get("source_instance") or ""), int(r["source_anchor"].get("source_page") or -1))
                        in doc_ref_set
                    )
                    or (not isinstance(r.get("source_anchor"), dict) and doc is d)
                ]
        _propagate_split_deliverable_state(c, d["id"], other["id"])
        touched = [d, other]
        had_excluded_merged = False
    else:
        raw_docs = body.get("docs")
        if isinstance(raw_docs, list) and raw_docs:
            ordered_ids = []
            for did in raw_docs:
                if isinstance(did, str) and did not in ordered_ids:
                    ordered_ids.append(did)
            if len(ordered_ids) < 2:
                raise ValueError("请至少选择两份材料合并")
            target = get(c["docs"], ordered_ids[0])
            others = [get(c["docs"], did) for did in ordered_ids[1:]]
        else:
            raw_others = body.get("others")
            if isinstance(raw_others, list) and raw_others:
                other_ids = []
                for did in raw_others:
                    if isinstance(did, str) and did != d["id"] and did not in other_ids:
                        other_ids.append(did)
                if not other_ids:
                    raise ValueError("请选择要合并的其他材料")
                target = d
                others = [get(c["docs"], did) for did in other_ids]
            else:
                other = get(c["docs"], body.get("other"))
                if other is d:
                    raise ValueError("请选择另一份材料")
                target = d
                others = [other]

        if any(x.get("ignored") for x in [target] + others):
            raise ValueError("合并列表包含已忽略材料，请先恢复后再合并")

        # 交付排除状态一致性拦截：防止把律师明确移出对外目录的材料静默合并进纳入对外目录的材料
        if not body.get("allow_excluded_merge"):
            excl_doc_ids = {
                ex.get("doc_id")
                for ex in (c.get("evidence_excluded") or [])
                if isinstance(ex, dict) and ex.get("doc_id")
            }
            for g in c.get("evidence_groups") or []:
                if isinstance(g, dict) and g.get("excluded"):
                    excl_doc_ids.update(g.get("docs") or [])
            member_ids = [x["id"] for x in [target] + others]
            excl_hits = [mid for mid in member_ids if mid in excl_doc_ids]
            if excl_hits and len(excl_hits) < len(member_ids):
                raise ValueError(
                    "合并列表同时包含已移出对外目录与纳入目录的材料，请先在「交付与出稿」统一排除状态后再合并"
                )

        for ref in target["refs"]:
            target.setdefault("profiles", {}).setdefault(evidence.ref_key(ref), target.get("profile"))
        merged_ids = []
        for other in others:
            if other is target:
                continue
            offset = len(target["refs"])
            for key in ("spans", "items", "marks"):
                for x in other[key]:
                    x["page"] += offset
            other_profs = dict(other.get("profiles") or {})
            for ref in other["refs"]:
                other_profs.setdefault(evidence.ref_key(ref), other.get("profile"))
            for key in ("refs", "page_records", "text", "spans", "items", "marks"):
                target[key].extend(other[key])
            target["ocr_ok"].extend(n + offset for n in other["ocr_ok"])
            if other.get("blind_regions"):
                tb = target.setdefault("blind_regions", [])
                for b in other["blind_regions"]:
                    tb.append(dict(b, page=int(b.get("page", 0)) + offset))
            target["removed_items"] = target.get("removed_items", []) + other.get("removed_items", [])
            target["removed_records"] = list(target.get("removed_records") or []) + list(other.get("removed_records") or [])
            if target.get("profile") or other.get("profile"):
                target["profile"] = target.get("profile") or other.get("profile")
                target.setdefault("profiles", {}).update(other_profs)
                for ref in target["refs"]:
                    target["profiles"].setdefault(evidence.ref_key(ref), None)
                target.setdefault("turns", {}).update(other.get("turns", {}))
            for r in c["records"]:
                if r["doc_id"] == other["id"]:
                    r.update(doc_id=target["id"], page=r["page"] + offset)
                if r["doc_id"] in (other["id"], target["id"]) and r["status"] != "retracted":
                    if r["status"] != "doubtful":
                        r["status"] = "pending"
                    r["fingerprint"] = skeleton.record_fp(r)
            c["docs"].remove(other)
            merged_ids.append(other["id"])

        if body.get("title") and isinstance(body.get("title"), str) and body["title"].strip():
            new_t = bounded(body["title"], 180)
            if new_t != target.get("title"):
                _mark_manual_field(target, "title")
            target["title"] = new_t
        if body.get("category") and isinstance(body.get("category"), str) and body["category"].strip():
            new_c = ensure_group(c, body["category"])
            if new_c != target.get("category"):
                _mark_manual_field(target, "category")
            target["category"] = new_c
        _mark_manual_field(target, "structure")
        target["ignored"] = False
        target.pop("ignored_reason", None)
        target.pop("ignored_at", None)
        target.pop("page_roles", None)
        had_excluded_merged = _remap_deliverable_merged_ids(c, target["id"], merged_ids)
        doc_refs.rebind_persisted_refs(c, merged_id_map={mid: target["id"] for mid in merged_ids})
        c.pop("doc_groups", None)
        touched = [target]

    _rebind_chat_claims(c)
    if op != "merge":
        doc_refs.rebind_persisted_refs(c)
    for doc in touched:
        for i, pr in enumerate(doc["page_records"]):
            pr["page"] = i
        for it in doc["items"]:
            if it["status"] != "doubtful":
                it["status"] = "pending"
            it.pop("human_verified", None)
        doc.update(
            pages=len(doc["refs"]),
            checked=False,
            page=0,
            box=None,
            manual=True,
            doubtful=any(it["status"] == "doubtful" for it in doc["items"]),
        )
        doc["warnings"] = warnings(doc)
        if had_excluded_merged and op == "merge":
            doc["warnings"].append("本次合并包含此前移出对外目录的材料，请在交付前核对是否整份纳入。")
        skeleton.sync_doc_from_records(c, doc)
    if total != Counter(tuple(ref) for doc in c["docs"] for ref in doc["refs"]):
        raise ValueError("页数不符，已取消调整")
    return touched[0]


def _set_doc_ignored(c, doc, ignored, reason=""):
    flag = bool(ignored)
    doc["ignored"] = flag
    c.pop("auto_cues", None)
    if flag:
        clean_reason = bounded(reason or "无实质价值/已忽略", 160)
        doc["ignored_reason"] = clean_reason
        doc["ignored_at"] = stamp()
    else:
        doc.pop("ignored_reason", None)
        doc.pop("ignored_at", None)
    c["confirmations"].append(
        dict(
            at=stamp(),
            action="ignore" if flag else "unignore",
            target_type="doc",
            target_id=doc["id"],
            page=0,
            actor="律师",
            reason=doc.get("ignored_reason", "恢复材料"),
        )
    )


def apply(c, body, pack, amount_validator):
    op = body.get("op")
    c["updated_at"] = datetime.now().strftime("%m-%d %H:%M")
    if op == "brief":
        old_name = str(c.get("name") or "")
        old_brief = str(c.get("brief") or "")
        old_cause = str(c.get("cause") or "")
        old_role = str(c.get("party_role") or "")
        old_subtype = str(c.get("cause_subtype") or "")
        old_template = str(c.get("issue_template") or "")
        old_confirmed = bool(c.get("cause_confirmed"))

        active_docs = [d for d in c.get("docs") or [] if not d.get("ignored")]
        before_keys = {
            d["id"]: {it["id"]: (bool(it.get("key")), str(it.get("title") or ""), bool(it.get("pinned") or it.get("edited"))) for it in (d.get("items") or [])}
            for d in active_docs
        }

        new_name = bounded(body.get("name"), 180, True)
        new_brief = bounded(body.get("brief"), 5000, True)
        c.update(name=new_name, brief=new_brief)
        if "cause" in body:
            c["cause"] = bounded(body.get("cause"), 80, True)
        if "party_role" in body:
            c["party_role"] = bounded(body.get("party_role"), 40, True)
        if "cause_subtype" in body:
            c["cause_subtype"] = bounded(body.get("cause_subtype"), 40, True)
        if "issue_template" in body:
            c["issue_template"] = bounded(body.get("issue_template"), 40, True)
        if "cause_confirmed" in body:
            c["cause_confirmed"] = bool(body.get("cause_confirmed"))

        meta_changes = []
        if new_name != old_name:
            meta_changes.append(f"案件名称：{old_name or '未命名'} → {new_name or '自动命名'}")
        if str(c.get("cause") or "") != old_cause:
            meta_changes.append(f"案由：{old_cause or '未填'} → {c.get('cause') or '未填'}")
        if str(c.get("party_role") or "") != old_role:
            meta_changes.append(f"代理方：{old_role or '未填'} → {c.get('party_role') or '未填'}")
        if str(c.get("cause_subtype") or "") != old_subtype:
            meta_changes.append(f"争议子类型：{old_subtype or '未填'} → {c.get('cause_subtype') or '未填'}")
        if bool(c.get("cause_confirmed")) != old_confirmed:
            meta_changes.append("已确认案由与核验模板" if c.get("cause_confirmed") else "已取消案由确认")
        brief_changed = new_brief != old_brief
        if brief_changed:
            meta_changes.append("案情介绍：已更新")

        # 仅在案情介绍实质变化时才重跑全卷重点筛选（避免只改案由/名称时长时间卡顿，且跳过已忽略材料）
        reranked = False
        rank_mode = ""
        if brief_changed and active_docs:
            rank(c, active_docs, True)
            reranked = True
            rank_mode = "本地 AI" if any(d.get("reader") == "qwen" for d in active_docs) else "规则"

        docs_changed = []
        added_count = 0
        removed_count = 0
        protected_count = 0
        for d in active_docs:
            prev_map = before_keys.get(d["id"]) or {}
            added, removed = [], []
            for it in d.get("items") or []:
                old_k, _, was_prot = prev_map.get(it["id"], (False, "", False))
                new_k = bool(it.get("key"))
                if was_prot or it.get("pinned") or it.get("edited"):
                    protected_count += 1
                if not old_k and new_k:
                    added.append(str(it.get("title") or "摘录"))
                elif old_k and not new_k:
                    removed.append(str(it.get("title") or "摘录"))
            if added or removed:
                added_count += len(added)
                removed_count += len(removed)
                docs_changed.append(
                    dict(
                        id=d["id"],
                        title=d.get("title") or d["id"],
                        added=added[:5],
                        removed=removed[:5],
                    )
                )

        has_chat_docs = any(d.get("profile") == "chat" for d in active_docs)
        c["_brief_update_summary"] = dict(
            meta_changes=meta_changes,
            brief_changed=brief_changed,
            template_changed=str(c.get("issue_template") or "") != old_template or str(c.get("cause_subtype") or "") != old_subtype,
            reranked=reranked,
            rank_mode=rank_mode,
            docs_scanned=len(active_docs),
            docs_changed=docs_changed,
            added_count=added_count,
            removed_count=removed_count,
            protected_count=protected_count,
            has_chat_docs=has_chat_docs,
        )
        return
    if op == "cause":
        c["cause"] = bounded(body.get("cause"), 80, True)
        c["party_role"] = bounded(body.get("party_role"), 40, True)
        if "cause_subtype" in body:
            c["cause_subtype"] = bounded(body.get("cause_subtype"), 40, True)
        if "issue_template" in body:
            c["issue_template"] = bounded(body.get("issue_template"), 40, True)
        c["cause_confirmed"] = bool(body.get("cause_confirmed", True))
        return
    if op == "custom_issue":
        action = str(body.get("action") or "add").strip()
        items = c.setdefault("custom_issues", [])
        if action == "remove":
            iid = str(body.get("id") or "").strip()
            c["custom_issues"] = [x for x in items if x.get("id") != iid]
            return
        title = bounded(body.get("title"), 60)
        next_n = len(items) + 1
        existing_ids = {x.get("id") for x in items}
        while f"C-{next_n:02d}" in existing_ids:
            next_n += 1
        items.append(dict(id=f"C-{next_n:02d}", title=title))
        return
    if op == "group_op":
        action = str(body.get("action") or "").strip()
        if action == "create":
            ensure_group(c, body.get("name"))
            return
        if action == "rename":
            old = str(body.get("old") or "").strip()
            custom = c.setdefault("custom_groups", [])
            if old not in custom:
                raise ValueError("仅支持重命名自定义分类")
            new = clean_group_name(body.get("name"))
            if new in GROUPS or (new in custom and new != old):
                raise ValueError(f"分类「{new}」已存在")
            custom[custom.index(old)] = new
            for doc in c["docs"]:
                if doc.get("category") == old:
                    doc["category"] = new
            for g in c.get("evidence_groups") or []:
                if isinstance(g, dict) and g.get("category") == old:
                    g["category"] = new
            return
        if action == "delete":
            name = str(body.get("name") or "").strip()
            custom = c.setdefault("custom_groups", [])
            if name not in custom:
                raise ValueError("仅支持删除自定义分类")
            if any(doc.get("category") == name and not doc.get("ignored") for doc in c["docs"]):
                raise ValueError("该分类下仍有材料，请先移出后再删除")
            for doc in c["docs"]:
                if doc.get("category") == name:
                    doc["category"] = GROUPS[-1]
            custom.remove(name)
            return
        raise ValueError("未知分类管理操作")
    if op == "batch_move":
        raw_docs = body.get("docs")
        if not isinstance(raw_docs, list) or not raw_docs:
            raise ValueError("请选择要移动的材料")
        cat = ensure_group(c, body.get("category"))
        unignore = bool(body.get("unignore"))
        seen = set()
        for did in raw_docs:
            if not isinstance(did, str) or did in seen:
                continue
            seen.add(did)
            doc = get(c["docs"], did)
            doc["category"] = cat
            _mark_manual_field(doc, "category")
            if unignore and doc.get("ignored"):
                _set_doc_ignored(c, doc, False)
        return
    if op == "ignore":
        raw_docs = body.get("docs")
        flag = bool(body.get("ignored", True))
        reason = str(body.get("reason") or "").strip()
        if isinstance(raw_docs, list) and raw_docs:
            seen = set()
            for did in raw_docs:
                if not isinstance(did, str) or did in seen:
                    continue
                seen.add(did)
                _set_doc_ignored(c, get(c["docs"], did), flag, reason)
            return
        doc = get(c["docs"], body.get("doc"))
        _set_doc_ignored(c, doc, flag, reason)
        return
    if op == "restore_categories":
        items = body.get("items")
        if not isinstance(items, list) or not items:
            raise ValueError("缺少要恢复的分类记录")
        for row in items:
            if not isinstance(row, dict) or not row.get("doc"):
                continue
            doc = get(c["docs"], row["doc"])
            cat = ensure_group(c, row.get("category") or GROUPS[-1])
            doc["category"] = cat
            if "manual" in row:
                doc["manual"] = bool(row["manual"])
        for gname in body.get("remove_empty_groups") or []:
            custom = c.get("custom_groups") or []
            if gname in custom and not any(x.get("category") == gname for x in c["docs"]):
                custom.remove(gname)
        return
    if op == "apply_plan":
        # 原子应用自上而下整理提案：强制要求有效提案版本号，防过期误应用、跨案应用与误忽略合并件
        plan = body.get("plan") if isinstance(body.get("plan"), dict) else body
        expected_ver = body.get("expected_case_version", plan.get("case_version"))
        if type(expected_ver) is not int or expected_ver != int(c.get("version", 0)):
            raise ValueError("整理提案缺少有效版本号或已过期（案卷已有新改动），请重新生成提案后再应用")
        for cat_name in plan.get("categories") or []:
            if isinstance(cat_name, str) and cat_name.strip():
                ensure_group(c, cat_name)
        id_map = {}
        merged_targets = set()
        for m in plan.get("merges") or []:
            if not isinstance(m, dict):
                continue
            raw_list = [did for did in (m.get("docs") or []) if isinstance(did, str)]
            docs_list = []
            for did in raw_list:
                mapped = id_map.get(did, did)
                doc_obj = next((x for x in c["docs"] if x["id"] == mapped and not x.get("ignored")), None)
                if doc_obj and mapped not in docs_list:
                    docs_list.append(mapped)
            if len(docs_list) < 2:
                continue
            lead = get(c["docs"], docs_list[0])
            merged = organize(
                c,
                lead,
                dict(
                    op="merge",
                    docs=docs_list,
                    title=m.get("title") or "",
                    category=m.get("category") or "",
                ),
            )
            merged_targets.add(merged["id"])
            for old_id in docs_list[1:]:
                id_map[old_id] = merged["id"]
        for mv in plan.get("moves") or []:
            if not isinstance(mv, dict):
                continue
            cat = mv.get("category") or mv.get("to_category")
            if not isinstance(cat, str) or not cat.strip():
                continue
            cat = ensure_group(c, cat)
            dids = mv.get("docs") if isinstance(mv.get("docs"), list) else ([mv.get("doc")] if mv.get("doc") else [])
            for did in dids:
                mapped = id_map.get(did, did)
                doc = next((x for x in c["docs"] if x["id"] == mapped and not x.get("ignored")), None)
                if doc:
                    doc["category"] = cat
                    _mark_manual_field(doc, "category")
        for ig in plan.get("ignores") or []:
            if isinstance(ig, str):
                did, reason = ig, "智能整理建议忽略"
            elif isinstance(ig, dict):
                did = ig.get("doc")
                reason = str(ig.get("reason") or "智能整理建议忽略")
            else:
                continue
            # 严禁把针对单个散件的忽略映射到已合并的整份材料上
            if did in id_map or did in merged_targets:
                continue
            doc = next((x for x in c["docs"] if x["id"] == did and not x.get("ignored")), None)
            if doc:
                _set_doc_ignored(c, doc, True, reason)
        return
    if op == "resolve_reorg_review":
        review_id = str(body.get("review_id") or "").strip()
        action = str(body.get("action") or "").strip()
        if action not in ("apply_old", "keep_new", "restore_as_manual", "dismiss"):
            raise ValueError("不支持的差异处置操作")
        reviews = c.get("reorg_manual_review")
        if not isinstance(reviews, list):
            raise ValueError("当前案卷没有待处理的重整差异")
        entry = next((r for r in reviews if isinstance(r, dict) and r.get("review_id") == review_id), None)
        if not entry:
            raise ValueError("未找到对应的重整差异项")
        anc = entry.get("source_anchor") if isinstance(entry.get("source_anchor"), dict) else {}
        probe = dict(
            doc=entry.get("doc") or "",
            page=entry.get("page", 0),
            item=entry.get("item_id") or "",
            sids=list(anc.get("sids") or []),
            src=[anc["source_instance"], anc["source_page"]]
            if anc.get("source_instance") and anc.get("source_page") is not None
            else None,
            title=entry.get("doc_title") or "",
        )
        res = doc_refs.resolve_target(c, probe)
        doc_obj = (
            next((x for x in c["docs"] if x["id"] == res["doc"]), None)
            if res and res.get("status") in ("active", "ignored")
            else None
        )
        resolved_pg = int(res["page"]) if (res and res.get("status") in ("active", "ignored")) else None
        if action in ("apply_old", "keep_new", "restore_as_manual") and (doc_obj is None or resolved_pg is None):
            raise ValueError("关联材料已合并或变动且无法唯一定位原件页，未执行恢复；请手动核对原图后点「已知晓」")
        if action == "apply_old" and doc_obj:
            target_it = next((x for x in doc_obj.get("items", []) if x["id"] == (res.get("item") or entry.get("item_id"))), None)
            if not target_it:
                raise ValueError("未在当前材料中找到原摘录条目，未执行沿用旧值；请核对原图后手动处理或点「已知晓」")
            if entry.get("op_type") == "item_edit":
                if entry.get("old_title"):
                    target_it["title"] = entry["old_title"]
                if entry.get("old_value") is not None:
                    target_it["text"] = str(entry["old_value"])
                target_it["edited"] = True
            elif entry.get("op_type") == "item_pin":
                target_it["key"] = bool(entry.get("old_key", True))
                target_it["pinned"] = True
            elif entry.get("op_type") == "item_flag":
                target_it["status"] = "doubtful"
            elif entry.get("op_type") == "item_remove":
                doc_obj["items"] = [x for x in doc_obj["items"] if x["id"] != target_it["id"]]
                doc_obj.setdefault("removed_records", []).append(
                    dict(
                        id=target_it["id"],
                        title=target_it.get("title", ""),
                        text=target_it.get("text", ""),
                        code=target_it.get("code", ""),
                        field_kind=item_field_kind(c, target_it),
                        source_anchor=build_item_source_anchor(c, doc_obj, target_it),
                        removed_at=stamp(),
                    )
                )
                if target_it.get("code"):
                    doc_obj.setdefault("removed_items", []).append(target_it["id"])
                target_it = None
            if target_it is not None:
                target_it.pop("recheck", None)
                target_it.pop("reorg_notice", None)
                target_it["source_anchor"] = build_item_source_anchor(c, doc_obj, target_it)
                if entry.get("op_type") == "item_confirm":
                    target_it["status"] = "confirmed"
                    target_it["human_verified"] = dict(
                        status="source_verified",
                        at=stamp(),
                        actor="律师",
                        content_fp=target_it["source_anchor"]["content_fp"],
                        source_anchor=target_it["source_anchor"],
                        doc_version=c.get("version", 1),
                    )
        elif action == "keep_new" and doc_obj:
            target_it = next((x for x in doc_obj.get("items", []) if x["id"] == (res.get("item") or entry.get("item_id"))), None)
            if target_it:
                target_it.pop("recheck", None)
                target_it.pop("reorg_notice", None)
        elif action == "restore_as_manual" and doc_obj:
            pg = resolved_pg
            if not 0 <= pg < len(doc_obj.get("refs") or []):
                raise ValueError("原件页码超出当前材料范围，未执行补回")
            boxes = anc.get("boxes") or entry.get("regions") or []
            new_it = dict(
                id=uuid.uuid4().hex,
                title=bounded(str(entry.get("old_title") or "恢复的人工摘录"), 80),
                text=bounded(str(entry.get("old_value") or entry.get("old_title") or "人工恢复内容"), 4000),
                page=pg,
                box=boxes[0] if boxes else None,
                regions=list(boxes),
                key=True,
                pinned=True,
                edited=True,
                manual_added=True,
                status="pending",
            )
            new_it["source_anchor"] = build_item_source_anchor(c, doc_obj, new_it)
            doc_obj.setdefault("items", []).append(new_it)
            doc_obj["checked"] = False
        if doc_obj and resolved_pg is not None:
            entry["doc"] = doc_obj["id"]
            entry["page"] = resolved_pg
            entry["doc_title"] = doc_obj.get("title") or doc_obj["id"]
        entry["resolved"] = True
        entry["resolution"] = action
        entry["resolved_at"] = stamp()
        if doc_obj:
            doc_obj["doubtful"] = any(i.get("status") == "doubtful" for i in doc_obj.get("items", []))
            doc_obj["checked"] = bool(doc_obj.get("items")) and all(
                i.get("status") == "confirmed" and not i.get("recheck") for i in doc_obj.get("items", [])
            )
        c["confirmations"].append(
            dict(
                at=entry["resolved_at"],
                action="resolve_reorg_review",
                target_type="reorg_review",
                target_id=review_id,
                doc=entry.get("doc", ""),
                page=int(entry.get("page") or 0),
                actor="律师",
                reason=f"处置重整差异({action})",
            )
        )
        return
    if op == "merge" and isinstance(body.get("docs"), list) and body["docs"]:
        d = get(c["docs"], body["docs"][0])
        organize(c, d, body)
        return
    d = get(c["docs"], body.get("doc"))
    if op == "meta":
        new_title = bounded(body.get("title"), 180)
        cat = ensure_group(c, body.get("category"))
        if new_title != d.get("title"):
            _mark_manual_field(d, "title")
        if cat != d.get("category"):
            _mark_manual_field(d, "category")
        d.update(title=new_title, category=cat)
        doc_refs.rebind_persisted_refs(c)
    elif op in ("split", "merge", "recompose"):
        organize(c, d, body)
    elif op == "ocr":
        update_ocr(c, d, body, pack)
    elif op == "mark":
        if body.get("id"):
            mark = get(d["marks"], body["id"])
            if body.get("remove"):
                d["marks"].remove(mark)
            else:
                mark["text"] = bounded(
                    body.get("text"), 10000, mark["type"] in ("highlight", "underline")
                )
        else:
            kind = body.get("type")
            if kind not in ("highlight", "underline", "comment", "note"):
                raise ValueError("笔记类型有误")
            d["marks"].append(
                dict(
                    id=uuid.uuid4().hex,
                    type=kind,
                    at=stamp(),
                    **anchor(d, body),
                    text=bounded(body.get("text", ""), 10000, kind in ("highlight", "underline")),
                    quote=bounded(body.get("quote", ""), 6000, True),
                )
            )
    elif op == "verify":
        it = get(d["items"], body.get("id"))
        if not it.get("verify"):
            raise ValueError("此项无需单独核对")
        if it.get("code") == "patient":
            raise ValueError("请先按原件填写姓名，不确定可留待核对")
        anc = build_item_source_anchor(c, d, it)
        it.update(
            verified=True,
            verify="",
            status="confirmed",
            source_anchor=anc,
            human_verified=dict(
                status="source_verified",
                at=stamp(),
                actor="律师",
                content_fp=anc["content_fp"],
                source_anchor=anc,
                doc_version=c.get("version", 1),
            ),
        )
        c["confirmations"].append(
            dict(
                at=stamp(),
                action="verify",
                target_type="item",
                target_id=it["id"],
                doc=d["id"],
                page=it["page"],
                actor="律师",
                reason="已逐项对照原件",
                content_fp=anc["content_fp"],
            )
        )
        d["checked"] = bool(d["items"]) and all(i["status"] == "confirmed" for i in d["items"])
        d["doubtful"] = any(i["status"] == "doubtful" for i in d["items"])
    elif op == "add":
        new_it = dict(
            id=uuid.uuid4().hex,
            title=bounded(body.get("title") or "补充事实", 80),
            text=bounded(body.get("text")),
            key=True,
            pinned=True,
            edited=True,
            manual_added=True,
            status="pending",
            **anchor(d, body),
        )
        if new_it.get("box") and not new_it.get("regions"):
            new_it["regions"] = [new_it["box"]]
        new_it["source_anchor"] = build_item_source_anchor(c, d, new_it)
        d["items"].append(new_it)
        d["checked"] = False
    elif op in ("edit", "remove", "pin", "flag"):
        it = get(d["items"], body.get("id"))
        if op == "pin":
            if "source_anchor" not in it:
                it["source_anchor"] = build_item_source_anchor(c, d, it)
            it.update(key=not it["key"], pinned=True)
            return
        rid = it.get("rid")
        val = None
        if op == "remove":
            rm_anc = it.get("source_anchor") or build_item_source_anchor(c, d, it)
            d.setdefault("removed_records", []).append(
                dict(
                    id=it["id"],
                    title=it.get("title", ""),
                    text=it.get("text", ""),
                    origin_text=it.get("origin_text", it.get("text", "")),
                    code=it.get("code", ""),
                    field_kind=rm_anc.get("field_kind") or item_field_kind(c, it),
                    source_anchor=rm_anc,
                    removed_at=stamp(),
                )
            )
            d["items"].remove(it)
            if it.get("code"):
                d.setdefault("removed_items", []).append(it["id"])
            status = "retracted"
        elif op == "flag":
            if "source_anchor" not in it:
                it["source_anchor"] = build_item_source_anchor(c, d, it)
            status = "pending" if it["status"] == "doubtful" else "doubtful"
            if status == "doubtful":
                it.pop("human_verified", None)
        else:
            status = "pending"
            if "origin_text" not in it:
                it["origin_text"] = it.get("text", "")
            if "origin_title" not in it:
                it["origin_title"] = it.get("title", "")
            if "source_anchor" not in it:
                it["source_anchor"] = build_item_source_anchor(c, d, it)
            if rid:
                rec = get(c["records"], rid)
                val = bounded(body.get("value"), 180)
                if rec["field"] == "amount":
                    val = amount_validator(val)
                    if not val:
                        raise ValueError("请填写金额")
                if rec["field"] == "date":
                    datetime.strptime(val, "%Y-%m-%d")
                it["title"], it["text"] = linked_text({**rec, "value": val})
            else:
                it.update(title=bounded(body.get("title"), 80), text=bounded(body.get("text")))
            if it.get("code"):
                if it["code"] in ("patient", "name"):
                    if not re.fullmatch(r"[a-zA-Z一-鿿·• ]{2,45}", it["text"]) or it["text"] in (
                        "待核实",
                        "待核",
                        "未知",
                        "无法辨认",
                    ):
                        raise ValueError("请仅填写已核实的姓名，无法辨认时可取消并保留待核")
                    values = {"person": it["text"]}
                elif it["code"] in ("exam", "visit", "issued") or it["code"].startswith("punch:"):
                    values = {"date": evidence.day(it["text"])}
                elif it["code"] == "company":
                    values = {"company": it["text"]}
                elif it["code"] == "counterparty":
                    values = {"counterparty": it["text"]}
                elif it["code"] == "identity":
                    values = {"identity": it["text"]}
                elif it["code"] == "phone":
                    values = {"phone": it["text"]}
                elif it["code"].startswith("msg:"):
                    old_vals = dict(it.get("values") or {})
                    speaker = old_vals.get("speaker") or next(
                        (
                            s.get("bubble")
                            for s in d.get("spans", [])
                            if s["id"] in (it.get("sids") or [it.get("sid")]) and s.get("bubble")
                        ),
                        "",
                    )
                    head = re.split(r"\s*[·•]\s*", it["title"])[0].strip()
                    speaker_label = (
                        head
                        if head and head not in ("左侧消息", "右侧消息", "未分侧消息")
                        else ""
                    )
                    values = dict(
                        old_vals,
                        speaker=speaker or old_vals.get("speaker", ""),
                        message=it["text"].strip("“”\"' "),
                    )
                    if speaker_label:
                        values["speaker_label"] = speaker_label
                else:
                    values = {}
                it.update(verify="", values=values, verified=False)
            it["edited"] = True
            it.pop("recheck", None)
            it.pop("reorg_notice", None)
            it.pop("human_verified", None)
            # 若底层文字本身也被编辑过，确保 source_anchor 指向当前底层 span 原文
            it["source_anchor"] = build_item_source_anchor(c, d, it)
        it["status"] = status
        if rid:
            skeleton.update_single_record(c, rid, val, status, "阅卷修订", it["page"], stamp())
        d.update(checked=False, doubtful=any(i["status"] == "doubtful" for i in d["items"]))
    elif op == "confirm":
        ids = body.get("ids", [])
        now_ts = stamp()
        confirmed_ids = []
        for it in d["items"]:
            if it["id"] in ids and it["status"] != "doubtful" and not it.get("verify"):
                if it.get("recheck"):
                    raise ValueError("识别文字已改动，请先编辑核实标有提示的事实")
                anc = build_item_source_anchor(c, d, it)
                it["status"] = "confirmed"
                it["source_anchor"] = anc
                it["human_verified"] = dict(
                    status="source_verified",
                    at=now_ts,
                    actor="律师",
                    content_fp=anc["content_fp"],
                    source_anchor=anc,
                    doc_version=c.get("version", 1),
                )
                confirmed_ids.append(it["id"])
                if it.get("rid"):
                    r = get(c["records"], it["rid"])
                    r["status"] = "confirmed"
                    r["fingerprint"] = skeleton.record_fp(r)
        d["doubtful"] = any(i["status"] == "doubtful" for i in d["items"])
        d["checked"] = bool(d["items"]) and all(i["status"] == "confirmed" for i in d["items"])
        c["confirmations"].append(
            dict(
                at=now_ts,
                target_type="doc",
                target_id=d["id"],
                action="confirm" if d["checked"] else "partial",
                reason="阅卷核对",
                page=body.get("page", 0),
                actor="律师",
                items=confirmed_ids,
            )
        )
    else:
        raise ValueError("未知操作")
