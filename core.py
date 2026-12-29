"""理卷 · Folio 集中配置与公共基础设施底座（单一事实来源）。

集中收口跨模块共享的品牌常量、设计令牌、防越权定性词表、原子 JSON 读写与 A4 Word 确定性封装，
避免在 app.py / deliverables.py / drafts.py / facts_export.py / snapshot.py 中多处重复实现或色值漂移。
"""

import io
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Mm, Pt

BRAND_NAME = "理卷 · Folio"
FIXED_DOCX_DT = datetime(2020, 1, 1, 0, 0, 0)

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
HTML_MIME = "text/html; charset=utf-8"
MD_MIME = "text/markdown; charset=utf-8"

# 与 static/reader.css :root 严格同步的品牌与语义色令牌
BRAND_COLORS = {
    "accent": "#116151",
    "accent_hover": "#0d4f42",
    "ink": "#1d302c",
    "sub": "#677a75",
    "tint": "#e8f3ef",
    "line": "#e2e9e5",
    "surface": "#f5f7f5",
    "surface_soft": "#fafbf9",
    "ok_bg": "#e3f4ec",
    "ok_fg": "#166534",
    "warn_bg": "#fcf4e3",
    "warn_fg": "#8a5612",
    "danger_bg": "#fde8e8",
    "danger_fg": "#9b1c1c",
    "agr_bg": "#ebf1f8",
    "agr_fg": "#2b547e",
    "est_bg": "#f3e8ff",
    "est_fg": "#6b21a8",
}

# 统一防越权定性词表（保留“违约金/违约责任/违约条款”等合同客观用语）
LOADED_GUARD_RE = re.compile(
    r"违约(?!金|责任|条款|成本|利息)|恶意|拒不|故意|非法|欺诈|虚假|抵赖|狡辩|无理|已证实|构成工伤|必然|确系|违法解除|合法解除"
)


def safe_export_stem(name, fallback):
    return re.sub(r"[^\w\u4e00-\u9fff-]+", "_", str(name or ""))[:40] or str(fallback)[:8]


def atomic_write_text(path, text):
    p = Path(path)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


def atomic_write_json(path, obj, *, indent=None):
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent))


def read_json_safe(path, default):
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def normalize_docx_zip(raw_bytes):
    """固定 ZIP 成员时间戳与顺序，使同输入跨时间生成的 .docx 文件 SHA-256 字节级一致。"""
    src = io.BytesIO(raw_bytes)
    dst = io.BytesIO()
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name in sorted(zin.namelist()):
            data = zin.read(name)
            zi = zipfile.ZipInfo(filename=name, date_time=(2020, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(zi, data)
    return dst.getvalue()


def new_a4_doc(title, *, lr_mm=22.0, tb_mm=25.4):
    """创建统一样式、显式 A4（210×297mm）且核心属性固定的 Word 文档。"""
    doc = Document()
    for sec in doc.sections:
        sec.page_width = Mm(210)
        sec.page_height = Mm(297)
        sec.top_margin = Mm(tb_mm)
        sec.bottom_margin = Mm(tb_mm)
        sec.left_margin = Mm(lr_mm)
        sec.right_margin = Mm(lr_mm)
    doc.core_properties.author = BRAND_NAME
    doc.core_properties.title = title
    doc.core_properties.created = FIXED_DOCX_DT
    doc.core_properties.modified = FIXED_DOCX_DT
    style = doc.styles["Normal"]
    style.font.name = "Songti SC"
    style.font.size = Pt(10.5)
    return doc


def style_docx_table(tbl, col_widths_mm):
    """统一专业律所 Word 表格排版：显式 A4 列宽、墨绿浅底表头、跨页自动重复表头行与清晰字号。"""
    tbl.autofit = False
    tr_pr = tbl.rows[0]._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:tblHeader"))
    fill_hex = BRAND_COLORS["tint"].lstrip("#").upper()
    for r_idx, row in enumerate(tbl.rows):
        for c_idx, cell in enumerate(row.cells):
            if c_idx < len(col_widths_mm):
                cell.width = Mm(col_widths_mm[c_idx])
            if r_idx == 0:
                tc_pr = cell._tc.get_or_add_tcPr()
                tc_pr.append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>'))
            for para in cell.paragraphs:
                for run in para.runs:
                    run.font.name = "Songti SC"
                    run.font.size = Pt(9.5)
                    if r_idx == 0:
                        run.bold = True


def save_docx_bytes(doc):
    buf = io.BytesIO()
    doc.save(buf)
    return normalize_docx_zip(buf.getvalue())
