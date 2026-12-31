"""隔离测试。使用本机 OCR 识别真实的模拟文件，无需读写用户案卷。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import hashlib
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from docx import Document
import pypdfium2 as pdf

import app
from folio.classic import skeleton


def run(root):
    app.ROOT = root
    api = app.app.test_client()
    case = {}
    samples = sorted(Path("samples").glob("*.pdf"))

    def post(path, **kwargs):
        return api.post(
            "/api/" + path,
            headers={"X-Case": "local", "X-Version": str(case.get("version", 0))},
            **kwargs,
        )

    def revise(op, doc="E01", **kwargs):
        response = post(case["id"] + "/reading", json=dict(op=op, doc=doc, **kwargs))
        assert response.status_code == 200, response.get_data(as_text=True)
        case.update(response.get_json())
        assert not skeleton.verify_invariants(case)
        refs = [tuple(ref) for d in case["docs"] for ref in d["refs"]]
        assert len(refs) == len(set(refs)) == sum(s["pages"] for s in case["sources"])

    def first():
        return case["docs"][0]

    def amount():
        return next(i for i in first()["items"] if i["title"] == "合同总价")

    def original():
        return api.get("/api/" + case["id"] + "/original/" + case["sources"][0]["id"]).data

    combined = BytesIO()
    with pdf.PdfDocument.new() as out:
        for sample in samples[:2]:
            with pdf.PdfDocument(sample) as doc:
                out.import_pages(doc)
        out.save(combined)
    raw = combined.getvalue()
    case.update(
        post(
            "import",
            data={
                "name": "合卷验证",
                "brief": "代理买方，关注质量异议",
                "files": (BytesIO(raw), "合卷.pdf"),
            },
        ).get_json()
    )
    assert case["display_name"] == "合卷验证" and len(case["sources"]) == 1 and len(case["docs"]) == 2
    assert [d["pages"] for d in case["docs"]] == [2, 1]
    assert first()["title"] == "买卖合同" and case["docs"][1]["title"] == "送货单"
    assert original() == raw
    assert any(x["key"] and "质量异议" in x["text"] for x in first()["items"])
    assert "代理买方" not in str(first())
    oldpage = api.get("/api/" + case["id"] + "/page/E01/1").data
    box = [0.12, 0.24, 0.31, 0.16]
    revise("mark", type="comment", box=box, page=1, quote="付款约定", text="核实付款期限")
    mid = first()["marks"][0]["id"]
    revise("mark", type="note", page=0, text="询问客户")
    revise("mark", id=mid, text="核实付款日期")
    revise("add", title="补充", text="查看付款条款", page=1, box=box)
    extra = first()["items"][-1]["id"]
    revise("edit", id=extra, title="修订", text="核对条款")
    revise("flag", id=extra)
    revise("confirm", ids=[i["id"] for i in first()["items"] if i["key"]])
    assert first()["doubtful"] and not first()["checked"]
    assert any(i["status"] == "pending" and not i["key"] for i in first()["items"])
    revise("flag", id=extra)
    revise("confirm", ids=[i["id"] for i in first()["items"]])
    assert first()["checked"] and not first()["ocr_ok"]
    revise("ocr", page=0, lines={amount()["sid"]: "合同总价：127,500.00元"})
    assert not first()["checked"] and first()["amount"] == "127500.00"
    assert "127,500" in amount()["text"] and original() == raw
    revise("ocr", page=0, confirm=True)
    assert first()["ocr_ok"] == [0]
    revise("edit", id=amount()["id"], value="128000")
    assert first()["amount"] == "128000"
    revise("split", at=1, title="付款约定")
    part = case["docs"][1]
    assert part["marks"][0]["text"] == "核实付款日期" and part["marks"][0]["page"] == 0
    assert part["items"][-1]["id"] == extra
    assert api.get("/api/" + case["id"] + "/page/" + part["id"] + "/0").data == oldpage
    revise("merge", other=part["id"])
    assert first()["marks"][-1]["box"] == box and first()["marks"][-1]["page"] == 1
    revise("remove", id=extra)
    revise("mark", id=mid, remove=True)
    revise("meta", title="主合同", category="合同材料")
    assert original() == raw and len(first()["marks"]) == 1
    assert app.load(case["id"])["docs"][0]["title"] == "主合同"
    # 乱序的两张图片按订单号、页码合并，保留各自原件
    imgs = [api.get("/api/" + case["id"] + "/page/E01/" + str(i)).data for i in (1, 0)]
    photos = post(
        "import", data={"files": [(BytesIO(x), f"IMG_{i}.png") for i, x in enumerate(imgs)]}
    ).get_json()
    assert len(photos["docs"]) == 1 and len(photos["sources"]) == 2
    assert photos["docs"][0]["refs"][0][0] == photos["sources"][1]["id"]
    # DOCX 本地渲染后可回取同一份原件
    file = BytesIO()
    doc = Document()
    doc.add_paragraph("送货单")
    doc.add_paragraph("送货日期：2026-10-10")
    doc.save(file)
    content = file.getvalue()
    case.update(post("import", data={"files": (BytesIO(content), "原始单据.docx")}).get_json())
    assert not case["errors"], case["errors"]
    assert original() == content and first()["text"][0].strip()
    assert first()["sha"] == hashlib.sha256(content).hexdigest()
    # 更新案情与案由：仅改案由时不重跑重点筛选，改案情时返回明确更新摘要且不污染 case.json
    res_cause_only = post(
        f"{case['id']}/reading",
        json={
            "op": "brief",
            "name": case["name"],
            "brief": case["brief"],
            "cause": "劳动争议",
            "party_role": "劳动者",
            "cause_subtype": "解除争议",
            "issue_template": "labor_termination",
            "cause_confirmed": True,
        },
    ).get_json()
    case.update(res_cause_only)
    s1 = res_cause_only["brief_update_summary"]
    assert s1["reranked"] is False and s1["brief_changed"] is False
    assert any("劳动争议" in x for x in s1["meta_changes"])
    assert "_brief_update_summary" not in json.loads((root / case["id"] / "case.json").read_text(encoding="utf-8"))

    res_brief_chg = post(
        f"{case['id']}/reading",
        json={
            "op": "brief",
            "name": case["name"],
            "brief": "代理买方，重点关注交付日期与签收验收",
            "cause": "买卖合同纠纷",
            "party_role": "买方代理",
            "cause_subtype": "",
            "issue_template": "",
            "cause_confirmed": True,
        },
    ).get_json()
    case.update(res_brief_chg)
    s2 = res_brief_chg["brief_update_summary"]
    assert s2["reranked"] is True and s2["brief_changed"] is True
    assert s2["docs_scanned"] >= 1
    # 删除案件：版本号不匹配应拒绝，匹配时彻底删除目录
    del_id = case["id"]
    bad_del = api.post(
        f"/api/{del_id}/delete",
        json={},
        headers={"X-Case": "local", "X-Version": "99999"},
    )
    assert bad_del.status_code == 400
    ok_del = post(f"{del_id}/delete", json={})
    assert ok_del.status_code == 200 and ok_del.get_json()["deleted"] == del_id
    assert not (root / del_id).exists()
    assert api.get(f"/api/{del_id}").status_code == 404
    assert all(x["id"] != del_id for x in api.get("/api/list").get_json())
    print("PASS 合卷拆分、倒序照片合并、Word 预览、原件保留、折叠核对、原文修订、笔记迁移、回读及删除案件")


if __name__ == "__main__":
    with TemporaryDirectory() as td:
        run(Path(td))
