"""材料扫描（S1–S2）与基线记载抽取引擎（S3）。

引擎遵循统一契约：
  输入：页面 Span 列表 + 案由包
  输出：候选材料分类 + 候选记载列表（每条附来源定位、原文与置信度）+ 引擎版本
"""

import subprocess, json, re, shutil, threading, zipfile
from pathlib import Path
import pypdfium2 as pdf
import pypdfium2.raw as pdfium_c
from PIL import Image, ImageOps
from lxml import etree
from folio.classic import pack as pack_mod

from folio.core.config import PROJECT_ROOT, vision_binary

BASE = PROJECT_ROOT
OCR_ENGINE = "apple-vision-accurate-v1"
PDF_TEXT_ENGINE = "pdf-text-layer-v1"
EXTRACT_ENGINE = "regex-baseline-v1"

# PDFium C++ 库非线程安全，并发导入多份 PDF 时仅对极短的渲染/取字层临界区加锁；
# 占时 90% 的 Apple Vision 子进程与图片缩放完全无锁并发。
_PDFIUM_LOCK = threading.Lock()
_SOFFICE_LOCK = threading.Lock()

# 兼容旧引用：材料类型从默认案由包读取
KINDS = pack_mod.load()["_kinds"]


def is_clean_text_layer(text):
    """判别抽取出的 PDF 原生文字层是否可读且无明显乱码。"""
    if not text:
        return False
    non_ws = re.sub(r"\s+", "", text)
    if len(non_ws) < 20:
        return False
    ctrl = len(re.findall(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd]", text))
    if ctrl > max(2, len(non_ws) * 0.005):
        return False
    odd = sum(
        1
        for c in non_ws
        if not (
            c.isascii()
            or "\u4e00" <= c <= "\u9fff"
            or "\u3000" <= c <= "\u303f"
            or "\uff00" <= c <= "\uffef"
            or c in "“”‘’—…·×√•▪■●○◆◇□△▲①②③④⑤⑥⑦⑧⑨⑩"
        )
    )
    return odd <= len(non_ws) * 0.06


def extract_pdf_page_text(p):
    """三级分流探测：仅对干净、坐标可映射且无整页扫描图的电子页直读文字层，其余回退 OCR。"""
    w, h = p.get_size()
    if w <= 0 or h <= 0:
        return None, "invalid_size"
    page_area = w * h
    max_img_ratio = 0.0
    for obj in p.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE]):
        l, b, r, t = obj.get_bounds()
        ratio = max(0.0, r - l) * max(0.0, t - b) / page_area
        if ratio > max_img_ratio:
            max_img_ratio = ratio
    if max_img_ratio > 0.45:
        return None, "large_image"
    tobjs = list(p.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_TEXT]))
    if not tobjs:
        return None, "no_text_objs"
    invisible = sum(
        1 for o in tobjs if pdfium_c.FPDFTextObj_GetTextRenderMode(o.raw) == 3
    )
    if invisible > len(tobjs) * 0.1:
        return None, "invisible_text"
    tp = p.get_textpage()
    full = tp.get_text_bounded() or ""
    if not is_clean_text_layer(full):
        return None, "unclean_text"
    n_rects = tp.count_rects()
    if n_rects < max(5, len(tobjs) * 0.35):
        return None, "unmapped_glyphs"
    frags = []
    bad_coords = 0
    for i in range(n_rects):
        l, b, r, t = tp.get_rect(i)
        s = tp.get_text_bounded(l, b, r, t)
        if not s or not s.strip():
            continue
        nx, ny = l / w, (h - t) / h
        nw, nh = (r - l) / w, (t - b) / h
        if nw <= 0 or nh <= 0 or nx < -0.02 or ny < -0.02 or nx + nw > 1.02 or ny + nh > 1.02:
            bad_coords += 1
            continue
        nx = max(0.0, min(1.0, nx))
        ny = max(0.0, min(1.0, ny))
        nw = min(1.0 - nx, nw)
        nh = min(1.0 - ny, nh)
        frags.append((ny + nh / 2, nx, nx + nw, ny, ny + nh, nh, s))
    if not frags or bad_coords > len(frags) * 0.15:
        return None, "bad_coords"
    frags.sort(key=lambda f: (round(f[0], 3), f[1]))
    rows = []
    for f in frags:
        cy, _, _, _, _, fh, _ = f
        placed = False
        for row in reversed(rows[-6:]):
            if abs(cy - row["cy"]) <= max(fh, row["h"]) * 0.65:
                row["items"].append(f)
                row["cy"] = sum(it[0] for it in row["items"]) / len(row["items"])
                row["h"] = max(row["h"], fh)
                placed = True
                break
        if not placed:
            rows.append({"cy": cy, "h": fh, "items": [f]})
    rows.sort(key=lambda r: r["cy"])
    lines = []
    for row in rows:
        its = sorted(row["items"], key=lambda it: it[1])
        seg = [its[0]]
        for it in its[1:]:
            if it[1] - seg[-1][2] > max(0.06, seg[-1][5] * 3.5):
                lines.append(seg)
                seg = [it]
            else:
                seg.append(it)
        lines.append(seg)
    out = []
    for seg in lines:
        text = "".join(it[6] for it in seg).strip()
        if not text:
            continue
        x0 = min(it[1] for it in seg)
        y0 = min(it[3] for it in seg)
        x1 = max(it[2] for it in seg)
        y1 = max(it[4] for it in seg)
        out.append(
            {
                "text": text,
                "box": [round(x0, 5), round(y0, 5), round(x1 - x0, 5), round(y1 - y0, 5)],
                "score": 1.0,
                "engine": PDF_TEXT_ENGINE,
            }
        )
    if not out:
        return None, "empty_lines"
    return out, "text_layer"


def scan(file, root):
    """S1 收件清点 + S2 文字定位。

    返回 (page_records, spans, raw_pages)：
    - page_records: 每页状态（parsed/failed/excluded），满足页数守恒
    - spans: 全卷所有文字片段（保留页号、坐标、原点、置信度、引擎版本）
    - raw_pages: 兼容旧格式，每页的原始行列表
    """
    if file.suffix.lower() == ".docx":
        with zipfile.ZipFile(file) as doc:
            if (
                sum(f.file_size for f in doc.infolist()) > 100 * 1024**2
                or "word/document.xml" not in doc.namelist()
            ):
                raise ValueError("Word 文件无效或解压后过大")
            for name in doc.namelist():
                if name.endswith("vbaProject.bin"):
                    raise ValueError("含宏，请另存为 PDF 后导入")
                if name.endswith(".rels"):
                    tree = etree.fromstring(
                        doc.read(name), parser=etree.XMLParser(resolve_entities=False, no_network=True)
                    )
                    if any(
                        rel.get("TargetMode") == "External"
                        and not rel.get("Type", "").endswith("/hyperlink")
                        for rel in tree
                    ):
                        raise ValueError("含外部资源，请另存为 PDF 后导入")
        office = (
            shutil.which("soffice")
            or Path.home()
            / ".cache/codex-runtimes/codex-primary-runtime/dependencies/bin/override/soffice"
        )
        if not Path(office).exists():
            raise ValueError("未找到本地 Word 转换程序，请先另存为 PDF")
        with _SOFFICE_LOCK:
            subprocess.run(
                [office, "--headless", "--convert-to", "pdf", "--outdir", root, file],
                timeout=65,
                check=True,
                capture_output=True,
            )
        file.with_suffix(".pdf").rename(root / "preview.pdf")
        file = root / "preview.pdf"
    paths = []
    text_layer_pages = {}
    if file.suffix.lower() == ".pdf":
        with _PDFIUM_LOCK:
            with pdf.PdfDocument(file) as doc:
                if len(doc) > 80:
                    raise ValueError("单份 PDF 仅支持 80 页以内")
                for i in range(len(doc)):
                    p = doc[i]
                    path = root / f"{i}.png"
                    p.render(scale=1700 / max(p.get_size())).to_pil().save(path)
                    paths.append(path)
                    lines, mode = extract_pdf_page_text(p)
                    if mode == "text_layer" and lines:
                        text_layer_pages[i] = lines
    else:
        with Image.open(file) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((2000, 2000))
            paths = [root / "0.png"]
            im.convert("RGB").save(paths[0])
    if not paths:
        raise ValueError("文件中没有可用页面")
    raw_pages = [None] * len(paths)
    ocr_indices = [i for i in range(len(paths)) if i not in text_layer_pages]
    for i, lines in text_layer_pages.items():
        raw_pages[i] = lines
    if ocr_indices:
        ocr_paths = [paths[i] for i in ocr_indices]
        result = subprocess.check_output([vision_binary(BASE), *ocr_paths], timeout=180).decode().splitlines()
        if len(result) != len(ocr_paths):
            raise ValueError("页数不符，请检查文件")
        for i, line in zip(ocr_indices, result):
            raw_pages[i] = json.loads(line)
    return build_pages_and_spans(raw_pages)


def build_pages_and_spans(raw_pages, doc_id=""):
    """把 OCR 原始行转换为标准 Page 记录与 Span 列表。"""
    page_records = []
    spans = []
    for pno, lines in enumerate(raw_pages):
        page_spans = []
        for idx, item in enumerate(lines):
            sid = f"S-{doc_id}-{pno}-{idx}" if doc_id else f"S-{pno}-{idx}"
            page_spans.append(
                {
                    "id": sid,
                    "page": pno,
                    "text": item.get("text", ""),
                    "box": item.get("box"),
                    "origin": "top-left",
                    "score": item.get("score"),
                    "engine": item.get("engine") or OCR_ENGINE,
                }
            )
        spans.extend(page_spans)
        non_ws = "".join(re.sub(r"\s+", "", s["text"]) for s in page_spans)
        scores = [s["score"] for s in page_spans if isinstance(s.get("score"), (int, float))]
        source_mode = (
            "text_layer"
            if page_spans and all(s["engine"] == PDF_TEXT_ENGINE for s in page_spans)
            else "ocr"
        )
        if not page_spans:
            status = "failed"
            reason = "本页未识别到任何文字，请人工查看原件"
        elif (scores and max(scores) < 0.5) or (
            len(non_ws) < 6 and len(page_spans) <= 2 and scores and max(scores) < 0.75
        ):
            status = "low_quality"
            reason = "本页识别文字极少或清晰度偏低，请对照原件检查"
        else:
            status = "parsed"
            reason = ""
        page_records.append(
            {
                "page": pno,
                "status": status,
                "reason": reason,
                "span_count": len(page_spans),
                "source_mode": source_mode,
            }
        )
    return page_records, spans, raw_pages


def is_grounded(field, value, quote):
    """S3 不变式：检查抽出值是否能在来源原文中逐字（或金额逐位）找到。"""
    if not value:
        return True
    if not quote:
        return False
    compact_q = quote.replace(" ", "")
    compact_v = str(value).replace(" ", "")
    if field == "amount":
        q_norm = compact_q.replace(",", "").replace("，", "")
        v_norm = compact_v.replace(",", "").replace("，", "")
        if not v_norm:
            return False
        if re.search(rf"(?<![\d.]){re.escape(v_norm)}(?!\d)", q_norm):
            return True
        if "." not in v_norm and re.search(rf"(?<![\d.]){re.escape(v_norm)}\.00(?!\d)", q_norm):
            return True
        if v_norm.endswith(".00") and re.search(
            rf"(?<![\d.]){re.escape(v_norm[:-3])}(?![\d.])", q_norm
        ):
            return True
        return False
    return compact_v in compact_q


def extract_records(spans, p=None):
    """S3 记载抽取（基线正则引擎，实现统一引擎接口）。

    返回 dict:
      kind: 候选材料类别
      records: 候选记载列表（每条含 field/label/value/span_id/page/box/quote/score/grounded/engine）
      engine: 引擎版本标识
    """
    p = p or pack_mod.load()
    labels = p["_label"]
    lines = [(s, s["text"].replace(" ", "")) for s in spans]
    full_text = "\n".join(t for _, t in lines)

    kind_rules = [
        ("合同", r"买卖合同|合同总价"),
        ("送货单", r"送货单|送货日期"),
        ("发票", r"发票|价税合计"),
        ("回单", r"转账回单|转账金额"),
        ("退货单", r"退货确认|抵扣金额"),
    ]
    kind = next((k for k, pat in kind_rules if k in p["材料类型"] and re.search(pat, full_text)), "其他")

    field_patterns = {
        "order": r"订单编号[：:]?([A-Za-z0-9-]+)",
        "seller": r"(?:卖方|销售方|发货人|收款人|接收方)[：:](.+)",
        "buyer": r"(?:买方|购买方|收货人|付款人|退货方)[：:](.+)",
        "date": r"(20\d\d-\d\d-\d\d)",
        "amount": r"(?:总价|合计|金额)[：:]?[¥￥]?([\d,，]+(?:\.\d{1,2})?)元?$",
    }
    if kind == "送货单":
        field_patterns["note"] = r"签收人[：:](.+)"

    candidates = []
    seen = set()
    for s, compact in lines:
        for field, pat in field_patterns.items():
            m = re.search(pat, compact)
            if not m:
                continue
            val = m.group(1).strip()
            if field == "amount":
                val = val.replace(",", "").replace("，", "")
            # 同一份材料多页重复印有相同字段值时只保留首次出现的位置；不同金额保留多条
            key = (field, val)
            if key in seen:
                continue
            # 非金额字段只取首次出现的不同值，金额字段允许同材料多条不同金额
            if field != "amount" and any(c["field"] == field for c in candidates):
                continue
            seen.add(key)
            candidates.append(
                {
                    "field": field,
                    "label": labels.get(field, field),
                    "value": val,
                    "initial_value": val,
                    "span_id": s["id"],
                    "page": s["page"],
                    "box": s["box"],
                    "quote": s["text"],
                    "score": s.get("score"),
                    "grounded": is_grounded(field, val, s["text"]),
                    "engine": EXTRACT_ENGINE,
                    "status": "pending",
                }
            )

    return {
        "kind": kind,
        "records": candidates,
        "engine": EXTRACT_ENGINE,
    }


def extract(pages, p=None):
    """兼容旧调用签名，返回单层摘要字典 + 完整 candidates。"""
    _, spans, _ = build_pages_and_spans(pages)
    res = extract_records(spans, p)
    out = dict(
        kind=res["kind"], order="", seller="", buyer="", date="", amount="", page=0, box=None, note=""
    )
    for r in res["records"]:
        if not out[r["field"]]:
            out[r["field"]] = r["value"]
        if r["field"] == "amount" and out["box"] is None:
            out["page"], out["box"] = r["page"], r["box"]
        elif r["field"] == "note" and res["kind"] == "送货单" and out["box"] is None:
            out["page"], out["box"] = r["page"], r["box"]
    return out


if __name__ == "__main__":
    import tempfile

    for f in sorted(Path("samples").glob("*")):
        with tempfile.TemporaryDirectory() as d:
            page_recs, spans, raw = scan(f, Path(d))
            res = extract_records(spans)
            print(f, res["kind"], [(r["field"], r["value"], r["grounded"]) for r in res["records"]])
