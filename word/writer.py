"""中文法律文书 Word 生成模块（民事起诉状 / 证据目录）。"""
from io import BytesIO
from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

FONT, BLACK, GRAY = "宋体", RGBColor(0, 0, 0), RGBColor(96, 96, 96)
PURPOSES = {
    "合同": "拟初步证明双方就案涉订单达成交易合意及约定条款（履约情况待结合其他证据核实）",
    "送货单": "拟反映货物发出或流转记录（实际交付及签收效力待核验原件与签章）",
    "发票": "拟反映对应金额之开票情况（开票不等同于已交付或已付款，待结合其他材料复核）",
    "回单": "拟证明对应款项支付时间、金额及路径（待与双方对账记录核对）",
    "退货单": "拟反映部分货物退回及对应抵扣金额情况（待核验双方确认凭据）",
    "其他": "拟作为案涉交易及履约过程之辅助参考材料（具体证明力待复核）",
}
HEADERS = ["编号", "证据名称", "日期", "金额(元)", "原件页", "卷内页", "证明目的", "备注"]
WIDTHS = [Mm(12), Mm(23), Mm(23), Mm(23), Mm(14), Mm(14), Mm(43), Mm(18)]

_v = lambda val, fb="【待填】": (str(val).strip() if val is not None else "") or fb
_m = lambda val, fb="【待填】": (f"{s}元" if (s := (str(val).strip() if val is not None else "")) and not s.endswith("元") else s) or fb


def _set_rfonts(rpr):
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.insert(0, rf)
    for k in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rf.set(qn(k), FONT)


def _new_doc():
    doc = Document()
    s = doc.sections[0]
    s.page_width, s.page_height = Mm(210), Mm(297)
    s.top_margin = s.bottom_margin = Mm(16)
    s.left_margin = s.right_margin = Mm(20)
    n = doc.styles["Normal"]
    n.font.name, n.font.size, n.font.color.rgb = FONT, Pt(10), BLACK
    _set_rfonts(n.element.get_or_add_rPr())
    title = doc.styles["Title"].element.get_or_add_pPr()
    for border in title.findall(qn("w:pBdr")):title.remove(border)
    return doc


def _p(doc, text, size=12, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT, color=BLACK, indent=0, before=0, after=3):
    p = doc.add_paragraph(style="Title" if size==19 else "Normal")
    p.alignment = align
    pf = p.paragraph_format
    pf.space_before, pf.space_after, pf.line_spacing = Pt(before), Pt(after), 1.34
    if indent:
        pf.first_line_indent = Pt(indent)
    r = p.add_run(text)
    r.font.name, r.font.size, r.bold, r.font.color.rgb = FONT, Pt(size), bold, color
    _set_rfonts(r._r.get_or_add_rPr())


def _head(doc, title, version):
    ver = f"v{version}" if version is not None and str(version).strip() != "" else "【版本待填】"
    _p(doc, title, size=19, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=2)
    _p(doc, f"【内部草稿 · 仅供办案复核，未经律师核定不得对外提交 | {ver}】",
       size=9, align=WD_ALIGN_PARAGRAPH.CENTER, color=GRAY, after=6)


def _cell(cell, text, width, size=9, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT, shade=None):
    cell.width, cell.vertical_alignment = width, WD_ALIGN_VERTICAL.CENTER
    p = cell.paragraphs[0]
    p.alignment = align
    p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.line_spacing = 1.24
    r = p.add_run(text)
    r.font.name, r.font.size, r.bold, r.font.color.rgb = FONT, Pt(size), bold, BLACK
    _set_rfonts(r._r.get_or_add_rPr())
    if shade:
        shd = OxmlElement("w:shd")
        shd.set(qn("w:fill"), shade)
        cell._tc.get_or_add_tcPr().append(shd)


def _complaint(doc, d):
    seller, buyer, order = _v(d.get("seller")), _v(d.get("buyer")), _v(d.get("order"))
    total, paid, ret, bal = _m(d.get("total")), _m(d.get("paid")), _m(d.get("returned")), _m(d.get("balance"))
    delivery = _v(d.get("delivery"), "【交付及签收事实待核实补充，当前不作确认】")
    docs = d.get("docs") or []
    _head(doc, "民事起诉状", str(d.get("version")) + (" · 模拟案卷" if d.get("demo") else ""))
    _p(doc, f"原告：{seller}（统一社会信用代码/住所地/法定代表人/联系方式：【待填】）", after=2)
    _p(doc, f"被告：{buyer}（统一社会信用代码/住所地/法定代表人/联系方式：【待填】）", after=5)
    _p(doc, "诉讼请求：", bold=True, after=2)
    _p(doc, f"1. 请求判令被告向原告支付订单（{order}）项下暂计货款差额人民币{bal}（合同额{total}，已付{paid}，退货抵扣{ret}）。", indent=20, after=2)
    _p(doc, "2. 本案诉讼费用由被告承担。", indent=20, after=5)
    _p(doc, "事实与理由：", bold=True, after=2)
    _p(doc, f"原告（卖方）{seller}与被告（买方）{buyer}就订单号{order}存在买卖业务往来。据现有待复核材料显示，合同总额为{total}，已付款{paid}，退货抵扣{ret}，账面差额为{bal}。", indent=20)
    events = "、".join(f"{x['date']} {x['title']}（{x['id']}）" for x in sorted(docs,key=lambda x:x.get("date","")) if x.get("date"))
    if events: _p(doc, f"相关凭证按日期排列如下。{events}。",indent=20)
    _p(doc, f"送货及签收记载为“{delivery}”。【待核实签收人权限、实际交付数量、付款期限及催收经过】", indent=20)
    brief = "、".join(f"{_v(x.get('id'), '【编待填】')}{_v(x.get('title'), '【名待填】')}" for x in docs)
    _p(doc, f"现有随案整理材料共{len(docs)}份（{brief or '【暂无，待补充】'}），详见随附《证据目录》。原告现依据相关法律规定提起诉讼（【具体适用法条及违约责任依据待律师复核补充】），恳请贵院查明事实、依法裁判。", indent=20, after=8)
    _p(doc, "此致", indent=20, after=2)
    _p(doc, "【管辖法院名称待填】人民法院", after=8)
    _p(doc, f"具状人：{seller}（签章）", align=WD_ALIGN_PARAGRAPH.RIGHT, after=2)
    _p(doc, "日期：【____年__月__日 待填】", align=WD_ALIGN_PARAGRAPH.RIGHT, after=0)


def _evidence(doc, d):
    seller, buyer, order = _v(d.get("seller")), _v(d.get("buyer")), _v(d.get("order"))
    total, paid, ret, bal = _m(d.get("total")), _m(d.get("paid")), _m(d.get("returned")), _m(d.get("balance"))
    docs = d.get("docs") or []
    _head(doc, "证据目录", str(d.get("version")) + (" · 模拟案卷" if d.get("demo") else ""))
    _p(doc, f"订单号：{order} | 卖方（拟列原告）：{seller} | 买方（拟列被告）：{buyer}", size=9, after=2)
    _p(doc, f"账目摘要：合同额{total}，已付{paid}，退货抵扣{ret}，差额{bal}。签收记载：{_v(d.get('delivery'), '【待核实】')}", size=9, color=GRAY, after=5)
    t = doc.add_table(rows=1, cols=len(HEADERS))
    t.alignment, t.style, t.autofit = WD_TABLE_ALIGNMENT.CENTER, "Table Grid", False
    for i, (h, w) in enumerate(zip(HEADERS, WIDTHS)):
        t.columns[i].width = w
        _cell(t.rows[0].cells[i], h, w, size=9, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, shade="F2F2F2")
    t.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    purposes = d.get("purposes") or PURPOSES
    cur = 1
    for item in docs:
        try:
            pg = int(item.get("pages") or 0)
        except (TypeError, ValueError):
            pg = 0
        if pg > 0:
            end = cur + pg - 1
            pg_txt, cur = (str(cur) if pg == 1 else f"{cur}–{end}"), end + 1
        else:
            pg_txt = "【待核对】"
        k = _v(item.get("kind"), "其他")
        vals = [_v(item.get("id"), "—"), _v(item.get("title"), "【待填】"), _v(item.get("date"), "—"),
                _v(item.get("amount"), "—"), ("1" if pg==1 else f"1–{pg}"), pg_txt, purposes.get(k, purposes.get("其他", PURPOSES["其他"])), _v(item.get("note"), "—")]
        row = t.add_row()
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for i, (val, w) in enumerate(zip(vals, WIDTHS)):
            al = WD_ALIGN_PARAGRAPH.CENTER if i in (0, 2, 4, 5) else (WD_ALIGN_PARAGRAPH.RIGHT if i == 3 else WD_ALIGN_PARAGRAPH.LEFT)
            _cell(row.cells[i], val, w, align=al)
    if not docs:
        _cell(t.add_row().cells[0].merge(t.rows[-1].cells[-1]), "【暂无证据材料，待补充后复核】", sum(WIDTHS), size=9, align=WD_ALIGN_PARAGRAPH.CENTER)
    _p(doc, f"说明：以上材料共{len(docs)}份、原件计{cur - 1}页，均暂标为【原件/复印件待核对】。提交前请逐项核验原件及证明目的。", size=9, color=GRAY, before=5, after=4)
    _p(doc, f"提交人：{seller}（【签章待填】）    日期：【____年__月__日 待填】", size=9, align=WD_ALIGN_PARAGRAPH.RIGHT, after=0)


def render_docx(kind, data):
    """生成中文 A4 Word 文档并返回 bytes，kind 为 'complaint' 或 'evidence'。"""
    if kind not in ("complaint", "evidence"):
        raise ValueError(f"Unsupported kind: {kind!r}")
    if not isinstance(data, dict):
        raise TypeError("data must be a dict")
    doc = _new_doc()
    (_complaint if kind == "complaint" else _evidence)(doc, data)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()
