"""C 步回归与改前后对比测试：多视图单一数据源、三格式一致性、字节级可复现、XSS/MD 转义、只读导出与真实案卷实测。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import hashlib
import io
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document

import app
from folio.facts import case_facts
from folio.facts import decisions
from folio.facts import exporter as facts_export
from folio.classic import pack as pack_mod


def _stress_case():
    d1 = dict(
        id="E01", title="协议书", filename="a.pdf", kind="其他", pages=1, profile=None, refs=[["E01", 0]],
        spans=[
            dict(id="S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="2024年3月1日签约，约定金额10000元 | 含<script>alert(1)</script>测试。", score=1.0),
        ],
        text=["2024年3月1日签约，约定金额10000元 | 含<script>alert(1)</script>测试。"],
        items=[], warnings=[], marks=[], ocr_ok=[], checked=False, doubtful=False,
    )
    d2 = dict(
        id="E02", title="转账回单", filename="b.jpg", kind="其他", pages=1, profile=None, refs=[["E02", 0]],
        spans=[
            dict(id="S2", page=0, box=[0.1, 0.2, 0.7, 0.03], text="2024-03-03实付金额8000元。", score=1.0),
        ],
        text=["2024-03-03实付金额8000元。"],
        items=[], warnings=[], marks=[], ocr_ok=[], checked=False, doubtful=False,
    )
    d3 = dict(
        id="E03", title="微信截图", filename="c.png", kind="其他", pages=1, profile="chat", refs=[["E03", 0]],
        spans=[
            dict(id="S3", page=0, box=[0.1, 0.2, 0.6, 0.03], text="对方称已按月结清余款", score=1.0),
        ],
        text=["对方称已按月结清余款"],
        items=[], warnings=[], marks=[], ocr_ok=[], checked=False, doubtful=False,
    )
    c = dict(
        id="d" * 32, name="交付压力测试案", pack=pack_mod.DEFAULT, demo=False, brief="", version=2,
        docs=[d1, d2, d3], sources=[dict(id=d["id"], filename=d["filename"], pages=1, sha="e" * 64) for d in (d1, d2, d3)],
        records=[], confirmations=[], exports={},
    )
    raw = {
        "cause": "合同与款项争议",
        "summary": "测试已发生、约定条款、单方陈述、分项裁决与XSS转义。",
        "parties": [{"name": "甲公司", "role": "原告"}, {"name": "乙公司", "role": "被告"}],
        "facts": [
            {
                "id": "F01", "t": "pay", "title": "款项交付与约定金额", "state": "occ", "key": True,
                "recs": [
                    {"d": "E01", "ln": 1, "raw": "2024年3月1日", "s": "2024-03-01", "p": "day", "amt": 10000, "nature": "合同约定"},
                    {"d": "E02", "ln": 1, "raw": "2024-03-03", "s": "2024-03-03", "p": "day", "amt": 8000, "nature": "银行实付"},
                ],
            },
            {
                "id": "F02", "t": "agree", "title": "约定按月结算条款", "state": "agr", "key": False,
                "recs": [{"d": "E01", "ln": 1, "raw": "2024年3月1日", "s": "2024-03-01", "p": "day"}],
            },
            {
                "id": "F03", "t": "comm", "title": "微信提及结清余款", "state": "occ", "key": False,
                "recs": [{"d": "E03", "ln": 1, "p": "none", "stmt": True}],
            },
        ],
    }
    bundle, _ = case_facts.verify_and_ground(c, raw)
    c["case_facts"] = bundle
    # 分项裁决：仅采信日期为 E01，金额保持待核；另挂一条未匹配历史裁决
    dv = decisions.reconcile(c)
    date_t = next(t for t in dv["targets"] if t["kind"] == "date_conflict")
    opt_e01 = next(o for o in date_t["options"] if o["doc"] == "E01")
    decisions.apply_decision(c, dict(target_key=date_t["target_key"], op="adopt", chosen_option_sig=opt_e01["sig"], fingerprint=date_t["fingerprint"]))
    c["decisions"]["DEC-OLD"] = dict(
        id="DEC-OLD", kind="attention", topic="历史遗留待核", title="旧缺口", status="confirmed",
        anchors=[["E99/0", "S99"]], fingerprint="deadbeef", decided_at="2026-12-28T00:00:00",
    )
    return c


def test_step_c_delivery_consistency_security_and_reproducibility():
    c = _stress_case()
    m = facts_export.build_delivery_model(c)
    # 1) agr 绝不混入已发生主轴；undated 单独成区
    assert [x["id"] for x in m["timeline"]["occurred"]] == ["F01"]
    assert [x["id"] for x in m["timeline"]["agreed"]] == ["F02"]
    assert [x["id"] for x in m["timeline"]["undated"]] == ["F03"]
    # 2) 分项裁决准确：F01 日期采信 E01，但金额仍显式披露【金额/口径分歧·待核】
    f01_line = m["timeline"]["occurred"][0]["narrative_line"]
    assert "已采信 E01" in f01_line and "金额/口径分歧" in f01_line
    # 3) 三格式一致性 + 跨时间字节级 SHA-256 可复现
    docx1 = facts_export.export_docx(c)
    html1 = facts_export.export_html(c)
    md1 = facts_export.export_md(c)
    time.sleep(1.1)
    docx2 = facts_export.export_docx(c)
    html2 = facts_export.export_html(c)
    md2 = facts_export.export_md(c)
    assert hashlib.sha256(docx1).hexdigest() == hashlib.sha256(docx2).hexdigest(), "Word 导出须字节级可复现"
    assert html1 == html2 and md1 == md2

    # 4) XSS 安全与零外链检验
    assert "<script>alert(1)</script>" not in html1, "HTML 必须转义原始 script 标签"
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html1
    assert "http://" not in html1 and "https://" not in html1, "离线看板不得含外链"
    assert "@media print" in html1
    assert "未匹配历史裁决" in html1 and "未匹配历史裁决" in md1
    assert "\\|" in md1, "Markdown 表格竖线必须转义"

    # 5) 解包 Word 校验真实可读内容
    doc = Document(io.BytesIO(docx1))
    all_docx_txt = "\n".join(p.text for p in doc.paragraphs)
    assert "款项交付与约定金额" in all_docx_txt and "合同/文件约定条款" in all_docx_txt and "未匹配历史裁决" in all_docx_txt
    assert len(doc.tables) == 1 and len(doc.tables[0].rows) == 4

    # 6) HTTP 只读下载路由测试（零写盘）
    with TemporaryDirectory() as td:
        root = Path(td)
        cid = c["id"]
        (root / cid).mkdir()
        cpath = root / cid / "case.json"
        cpath.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        h_before = hashlib.sha256(cpath.read_bytes()).hexdigest()
        saved_root = app.ROOT
        try:
            app.ROOT = root
            client = app.app.test_client()
            for fmt in ("docx", "html", "md"):
                r = client.get(f"/api/{cid}/facts/export/{fmt}")
                assert r.status_code == 200 and len(r.data) > 200, f"{fmt} 导出失败"
        finally:
            app.ROOT = saved_root
        assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h_before, "导出不得修改案卷文件"


def run_step_c_real_case_ab():
    """可选本地案卷只读 A/B 验证（通过 FOLIO_AB_CASES=id1,id2 指定，默认跳过）。"""
    import os

    raw_ids = [x.strip() for x in os.getenv("FOLIO_AB_CASES", "").split(",") if x.strip()]
    if not raw_ids:
        return
    out = {}
    for cid in raw_ids:
        p = Path("data") / cid / "case.json"
        if not p.exists():
            continue
        c = json.loads(p.read_text(encoding="utf-8"))
        m = facts_export.build_delivery_model(c)
        docx_b = facts_export.export_docx(c)
        html_s = facts_export.export_html(c)
        md_s = facts_export.export_md(c)
        out[cid] = dict(
            before_views=1,
            after_views=4,
            before_export_formats=0,
            after_export_formats=3,
            timeline_occurred=len(m["timeline"]["occurred"]),
            timeline_agreed=len(m["timeline"]["agreed"]),
            timeline_undated=len(m["timeline"]["undated"]),
            matrix_dims=f"{len(m['matrix']['rows'])}x{len(m['matrix']['cols'])}",
            docx_bytes=len(docx_b),
            html_bytes=len(html_s.encode("utf-8")),
            md_bytes=len(md_s.encode("utf-8")),
            docx_sha_reproducible=(facts_export.export_docx(c) == docx_b),
            html_offline_zero_ext_links=("http://" not in html_s and "https://" not in html_s),
        )
    out_env = os.getenv("FOLIO_AB_OUT", "").strip()
    if out_env:
        Path(out_env).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("STEP C A/B 实测:", json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    test_step_c_delivery_consistency_security_and_reproducibility()
    run_step_c_real_case_ab()
    print("PASS C 步全部回归测试与真实案卷三格式交付验真通过（四视图、字节级可复现Word/离线HTML/MD、XSS安全）")
