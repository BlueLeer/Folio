"""第三批后端验收回归测试：续办列表元信息（实际修改时间、待核数、补证三态）、就地补证来源保存、补入材料关联不自动等同核实与对客隔离。"""

import sys as _sys
from pathlib import Path as _Path

_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import json
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

import app
from folio.classic import pack as pack_mod
from folio.deliverables import deliverables
from folio.trust import snapshot


def _make_case():
    cid = uuid.uuid4().hex
    docs = [
        dict(
            id="E01",
            title="送货单",
            filename="delivery.pdf",
            category="履行交付",
            kind="其他",
            profile=None,
            ignored=False,
            pages=1,
            page=0,
            checked=False,
            doubtful=True,
            refs=[["E01", 0]],
            page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 1}],
            spans=[dict(id="E01-S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="2025年2月1日送货，签收人模糊。", score=0.7)],
            text=["2025年2月1日送货，签收人模糊。"],
            items=[
                dict(
                    id="I1",
                    page=0,
                    title="签收人",
                    text="签收人字迹模糊",
                    key=True,
                    status="doubtful",
                    verify="签字看不清",
                    sid="E01-S1",
                    sids=["E01-S1"],
                    box=[0.1, 0.1, 0.7, 0.03],
                )
            ],
            warnings=[],
            marks=[],
            ocr_ok=[],
            removed_items=[],
            seller="",
            buyer="",
            order="",
            date="",
            amount="",
            note="",
        ),
        dict(
            id="E02",
            title="补发的清晰签收单",
            filename="clear_sign.pdf",
            category="履行交付",
            kind="其他",
            profile=None,
            ignored=False,
            pages=1,
            page=0,
            checked=False,
            doubtful=False,
            refs=[["E02", 0]],
            page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 1}],
            spans=[dict(id="E02-S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="签收人：王五，2025年2月1日。", score=0.99)],
            text=["签收人：王五，2025年2月1日。"],
            items=[],
            warnings=[],
            marks=[],
            ocr_ok=[],
            removed_items=[],
            seller="",
            buyer="",
            order="",
            date="",
            amount="",
            note="",
        ),
    ]
    return dict(
        id=cid,
        name="续办与补证合成测试",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="",
        version=1,
        created="12-20 09:00",
        docs=docs,
        sources=[
            dict(id=d["id"], filename=d["filename"], pages=1, sha=f"{i:064x}", page_records=d["page_records"])
            for i, d in enumerate(docs, 1)
        ],
        records=[],
        confirmations=[],
        custom_facts=[],
        exports={},
        history=[],
    )


def test_supplement_three_states_and_resume_list_metadata():
    c = _make_case()
    with TemporaryDirectory() as td:
        root = Path(td)
        cid = c["id"]
        (root / cid).mkdir(parents=True)
        (root / cid / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        saved_root = app.ROOT
        app.ROOT = root
        try:
            client = app.app.test_client()
            # 1) 初始列表：无 updated_at 时不伪造修改时间，保留 created
            lst0 = client.get("/api/list").get_json()
            assert len(lst0) == 1
            assert lst0[0]["updated_at"] == ""
            assert lst0[0]["created"] == "12-20 09:00"
            assert lst0[0]["pending_items"] == 1
            assert lst0[0]["next_doc_id"] == "E01"

            # 2) 就地加入补证（带内部出处与内部理由，以及给委托人的独立问句）
            r_add = client.post(
                f"/api/{cid}/deliverables",
                headers={"X-Case": "local", "X-Version": "1"},
                json=dict(
                    op="add_gap",
                    category="原件补证",
                    question="请重新拍摄清晰版的2月1日送货单签收栏。",
                    why="INTERNAL_ONLY_REASON_7788：目前签收人无法辨认，恐对方否认收货",
                    targets=[dict(doc="E01", title="送货单", page=0, item="I1")],
                ),
            )
            assert r_add.status_code == 200
            v1 = r_add.get_json()
            # 实际修改后 updated_at 被写入
            lst1 = client.get("/api/list").get_json()
            assert lst1[0]["updated_at"] != ""
            assert lst1[0]["supplements"] == {"pending": 1, "received": 0, "verified": 0}

            # 验证对客快照严格剥离内部理由与内部出处
            cli_snap = snapshot.resolve_case_snapshot(
                json.loads((root / cid / "case.json").read_text(encoding="utf-8")), audience="client_checklist"
            )
            cli_dump = json.dumps(cli_snap, ensure_ascii=False)
            assert "INTERNAL_ONLY_REASON_7788" not in cli_dump
            assert "请重新拍摄清晰版的2月1日送货单签收栏" in cli_dump

            custom_q = next(q for q in v1["deliverables"]["internal"]["client_questions"] if q.get("custom"))
            assert custom_q["status"] == "pending"
            assert custom_q["done"] is False
            assert custom_q["targets"][0]["doc"] == "E01"

            # 3) 补入材料关联到原补证问题 → 状态变为「已收到」，绝不自动等同「已核实」！
            r_link = client.post(
                f"/api/{cid}/deliverables",
                headers={"X-Case": "local", "X-Version": str(v1["version"])},
                json=dict(op="gap_check", key=custom_q["key"], linked_doc="E02"),
            )
            assert r_link.status_code == 200
            v2 = r_link.get_json()
            q_after_link = next(q for q in v2["deliverables"]["internal"]["client_questions"] if q["key"] == custom_q["key"])
            assert q_after_link["status"] == "received"
            assert q_after_link["done"] is False, "收到补证材料不得自动等同已核实"
            assert "E02" in q_after_link["linked_docs"]

            lst2 = client.get("/api/list").get_json()
            assert lst2[0]["supplements"] == {"pending": 0, "received": 1, "verified": 0}

            # 4) 律师对照原问题核实后手动确认「已核实」
            r_ver = client.post(
                f"/api/{cid}/deliverables",
                headers={"X-Case": "local", "X-Version": str(v2["version"])},
                json=dict(op="gap_check", key=custom_q["key"], status="verified"),
            )
            assert r_ver.status_code == 200
            lst3 = client.get("/api/list").get_json()
            assert lst3[0]["supplements"] == {"pending": 0, "received": 0, "verified": 1}
        finally:
            app.ROOT = saved_root


if __name__ == "__main__":
    test_supplement_three_states_and_resume_list_metadata()
    print("PASS 第三批后端回归测试通过（真实修改时间、补证三态、收到不自动核实、对客零内部泄漏）")
