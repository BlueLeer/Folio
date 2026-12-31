"""理卷 · Folio 集中配置与公共基础设施底座（单一事实来源）。

集中收口跨模块共享的品牌常量、设计令牌、防越权定性词表、原子 JSON 读写与 A4 Word 确定性封装，
避免在 app.py / deliverables.py / drafts.py / facts_export.py / snapshot.py 中多处重复实现或色值漂移。
"""

import io
import json
import os
import re
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Mm, Pt, RGBColor

BRAND_NAME = "理卷 · Folio"
PROJECT_ROOT = Path(os.environ.get("FOLIO_APP_ROOT") or Path(__file__).resolve().parents[2]).resolve()
FIXED_DOCX_DT = datetime(2020, 1, 1, 0, 0, 0)


def user_data_root() -> Path:
    """返回可写用户数据根目录：桌面端指向 ~/Library/Application Support/Folio，开发态默认回退到 PROJECT_ROOT。"""
    raw = os.environ.get("FOLIO_USER_DATA")
    return Path(raw).expanduser().resolve() if raw else PROJECT_ROOT


def vision_binary(base: Path | None = None) -> Path:
    """定位 Apple Vision 原生二进制：优先 FOLIO_VISION_BIN，其次 .app/Contents/MacOS/vision，最后开发根目录 vision。"""
    env_bin = os.environ.get("FOLIO_VISION_BIN")
    if env_bin:
        return Path(env_bin).expanduser()
    root = Path(base) if base is not None else PROJECT_ROOT
    direct = root / "vision"
    if direct.exists():
        return direct
    bundle_macos = root.parent / "MacOS/vision"
    if bundle_macos.exists():
        return bundle_macos
    return direct

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
HTML_MIME = "text/html; charset=utf-8"
MD_MIME = "text/markdown; charset=utf-8"

# 与 static/css/tokens.css :root 严格同步的品牌与语义色令牌（Quicksilver Alabaster + Obsidian + Acid Lime）
BRAND_COLORS = {
    "accent": "#08080A",
    "accent_hover": "#1D1E24",
    "lime": "#B8F200",
    "ink": "#0B0B0E",
    "sub": "#4E5058",
    "tint": "#EFEFF2",
    "line": "#E2E4EB",
    "surface": "#EFEFF2",
    "surface_soft": "#F7F7F9",
    "occ_bg": "#EAF0F4",
    "occ_fg": "#344657",
    "ok_bg": "#E8F5EC",
    "ok_fg": "#1B4D2E",
    "warn_bg": "#FCF3DE",
    "warn_fg": "#794D0C",
    "danger_bg": "#FCEBED",
    "danger_fg": "#962B36",
    "agr_bg": "#EAF1FC",
    "agr_fg": "#284F85",
    "est_bg": "#F3EDF8",
    "est_fg": "#60447D",
}

# 统一防越权定性词表（保留“违约金/违约责任/违约条款”等合同客观用语）
LOADED_GUARD_RE = re.compile(
    r"违约(?!金|责任|条款|成本|利息)|恶意|拒不|故意|非法|欺诈|虚假|抵赖|狡辩|无理|已证实|构成工伤|必然|确系|违法解除|合法解除"
)


def safe_export_stem(name, fallback):
    return re.sub(r"[^\w\u4e00-\u9fff-]+", "_", str(name or ""))[:40] or str(fallback)[:8]


def atomic_write_text(path, text):
    p = Path(path)
    tmp = p.with_name(f".{p.name}.{uuid.uuid4().hex[:8]}.tmp")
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
    """统一专业律所 Word 表格排版：显式 A4 列宽、雪花石膏冷灰表头、跨页自动重复表头行与清晰字号。"""
    tbl.autofit = False
    tr_pr = tbl.rows[0]._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:tblHeader"))
    fill_hex = BRAND_COLORS["tint"].lstrip("#").upper()
    ink_rgb = RGBColor(0x0B, 0x0B, 0x0E)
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
                        run.font.color.rgb = ink_rgb


def save_docx_bytes(doc):
    buf = io.BytesIO()
    doc.save(buf)
    return normalize_docx_zip(buf.getvalue())
