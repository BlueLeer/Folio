"""模式 A 跨案由通用回归测试：民间借贷 + 建设工程（零业务正则）、原图坐标逐字回查、防幻觉硬拒收与 API 闭环。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import app
from folio.facts import case_facts
from folio.reading import evidence
from folio.classic import pack as pack_mod


def test_mode_a_lending_dispute_zero_regex_conflicts_and_bbox():
    """完全不同的案由（民间借贷纠纷）：无需任何借贷正则，自动绑定原图坐标并检出日期、金额与算式冲突。"""
    d1 = dict(
        id="E01",
        title="借条",
        filename="iou.jpg",
        pages=1,
        profile=None,
        spans=[
            dict(id="S1", page=0, box=[0.10, 0.20, 0.70, 0.03], text="今借到张三人民币500000元整，用于周转。", score=1.0),
            dict(id="S2", page=0, box=[0.10, 0.30, 0.40, 0.03], text="借款人：李四 2024年3月1日", score=1.0),
        ],
        text=["今借到张三人民币500000元整，用于周转。\n借款人：李四 2024年3月1日"],
        items=[dict(id="it1", page=0, title="借条", text="今借到张三人民币500000元整", sid="S1", sids=["S1"], regions=[[0.10, 0.20, 0.70, 0.03]], status="pending", key=True)],
    )
    d2 = dict(
        id="E02",
        title="银行回单",
        filename="bank.jpg",
        pages=1,
        profile=None,
        spans=[
            dict(id="B1", page=0, box=[0.12, 0.18, 0.65, 0.03], text="付款人：张三 收款人：李四 交易日期：2024-03-03", score=1.0),
            dict(id="B2", page=0, box=[0.12, 0.26, 0.55, 0.03], text="交易金额：480,000.00元 附言：借款（扣息15000元）", score=1.0),
        ],
        text=["付款人：张三 收款人：李四 交易日期：2024-03-03\n交易金额：480,000.00元 附言：借款（扣息15000元）"],
        items=[dict(id="it2", page=0, title="回单", text="交易金额：480,000.00元", sid="B2", sids=["B2"], regions=[[0.12, 0.26, 0.55, 0.03]], status="pending", key=True)],
    )
    case = dict(id="1" * 32, name="张三诉李四民间借贷", docs=[d1, d2], brief="")

    raw_facts = {
        "cause": "民间借贷纠纷",
        "summary": "张三与李四就50万元借款的交付日期、实付金额及扣息差额存在不同记载。",
        "parties": [{"name": "张三", "role": "出借人"}, {"name": "李四", "role": "借款人"}],
        "threads": [{"id": "T1", "title": "借款合意与交付", "facts": ["F01"]}],
        "facts": [
            {
                "id": "F01",
                "t": "pay",
                "title": "张三向李四交付借款",
                "state": "occ",
                "key": True,
                "recs": [
                    {
                        "d": "E01",
                        "page": 0,
                        "q": "今借到张三人民币500000元整",
                        "raw": "2024年3月1日",
                        "s": "2024-03-01",
                        "p": "day",
                        "amt": 500000,
                        "nature": "借条载明本金",
                        "stmt": False,
                    },
                    {
                        "d": "E02",
                        "page": 0,
                        "q": "交易金额：480,000.00元",
                        "raw": "2024-03-03",
                        "s": "2024-03-03",
                        "p": "day",
                        "amt": 480000,
                        "nature": "银行实际转账",
                        "stmt": False,
                    },
                ],
            }
        ],
        "checks": [
            {
                "title": "借条本金减实转金额应等于附言扣息",
                "expr": "500000 - 480000",
                "equals": 15000,
                "d": "E02",
                "page": 0,
                "q": "附言：借款（扣息15000元）",
            }
        ],
    }

    bundle, report = case_facts.verify_and_ground(case, raw_facts, engine="test-brain")
    assert report["errors"] == [], report["errors"]
    assert len(bundle["facts"]) == 1
    # 两条记载都必须自动绑定精确的 OCR sids + regions 归一化坐标
    r0, r1 = bundle["facts"][0]["recs"]
    assert r0["sids"] == ["S1"] and r0["regions"] == [[0.10, 0.20, 0.70, 0.03]]
    assert r1["sids"] == ["B2"] and r1["regions"] == [[0.12, 0.26, 0.55, 0.03]]

    # 零业务正则自动检出：日期分歧 + 金额/口径差异 + 算式核对不一致（差额 +5000）
    kinds = {c["kind"] for c in bundle["conflicts"]}
    assert kinds == {"date_conflict", "amount_conflict", "arith_mismatch"}, kinds

    # 接入 evidence.audit() 置于顶部
    case["case_facts"] = bundle
    aud = evidence.audit(case)
    assert len(aud) >= 3 and aud[0]["source"] == "case_facts"


def test_mode_a_construction_dispute_hallucination_guards():
    """建设工程签证场景：捏造引语硬拒收、捏造金额剔除、评价词自动去定性、空白签字栏进入 attention。"""
    d1 = dict(
        id="E01",
        title="工程签证单",
        filename="visa.pdf",
        pages=1,
        profile=None,
        spans=[
            dict(id="V1", page=0, box=[0.1, 0.2, 0.7, 0.03], text="增加桩基工程量签证，预算价款320000元。", score=1.0),
            dict(id="V2", page=0, box=[0.1, 0.5, 0.4, 0.03], text="监理单位意见：", score=1.0),
        ],
        text=["增加桩基工程量签证，预算价款320000元。\n监理单位意见："],
        items=[dict(id="iv1", page=0, title="签证", text="增加桩基工程量签证", sid="V1", sids=["V1"], regions=[[0.1, 0.2, 0.7, 0.03]], status="pending", key=True)],
    )
    case = dict(id="2" * 32, name="建工签证纠纷", docs=[d1], brief="")
    raw_facts = {
        "cause": "建设工程施工合同纠纷",
        "facts": [
            {
                "id": "F01",
                "t": "perf",
                "title": "发包方恶意违约拖欠签证款",  # 含禁用评价词
                "recs": [
                    {"d": "E01", "page": 0, "q": "增加桩基工程量签证，预算价款320000元", "amt": 9999999},  # 捏造金额
                    {"d": "E01", "page": 0, "q": "监理已签字确认竣工验收合格"},  # 捏造引语，原文不存在
                ],
            }
        ],
        "attention": [
            {"title": "监理意见栏空白", "why": "签证单监理意见栏无签字盖章", "d": "E01", "page": 0, "q": "监理单位意见："}
        ],
    }
    bundle, report = case_facts.verify_and_ground(case, raw_facts, engine="test-brain")
    assert report["stats"]["recs_rejected"] == 1, "捏造引语必须硬拒收"
    assert len(bundle["facts"]) == 1
    assert "恶意" not in bundle["facts"][0]["title"] and "违约" not in bundle["facts"][0]["title"]
    assert bundle["facts"][0]["recs"][0]["amt"] is None, "原文未出现的金额必须剔除"
    assert len(bundle["attention"]) == 1 and bundle["attention"][0]["sids"] == ["V2"]


def test_mode_a_http_api_packet_and_non_destructive_facts_import():
    """HTTP API: GET /packet + POST /facts 生成独立副本，原案零修改。"""
    cid = "b" * 32
    with TemporaryDirectory() as td:
        root = Path(td)
        (root / cid / "E01").mkdir(parents=True)
        case = dict(
            id=cid,
            name="接口测试案",
            pack=pack_mod.DEFAULT,
            demo=False,
            brief="",
            created="12-29 13:00",
            version=2,
            exports={},
            sources=[dict(id="E01", filename="doc.pdf", pages=1, sha="c" * 64)],
            docs=[
                dict(
                    id="E01",
                    title="通知书",
                    filename="doc.pdf",
                    kind="其他",
                    pages=1,
                    profile=None,
                    refs=[["E01", 0]],
                    spans=[dict(id="S1", page=0, box=[0.1, 0.2, 0.7, 0.03], text="本公司于2025年1月5日发出解除通知。", score=1.0)],
                    text=["本公司于2025年1月5日发出解除通知。"],
                    items=[dict(id="it1", page=0, title="通知", text="本公司于2025年1月5日发出解除通知。", sid="S1", sids=["S1"], regions=[[0.1, 0.2, 0.7, 0.03]], status="pending", key=True)],
                    warnings=[],
                    marks=[],
                    ocr_ok=[],
                    checked=False,
                    doubtful=False,
                )
            ],
            records=[],
            confirmations=[],
        )
        cpath = root / cid / "case.json"
        cpath.write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
        h_before = hashlib.sha256(cpath.read_bytes()).hexdigest()

        saved_root = app.ROOT
        try:
            app.ROOT = root
            client = app.app.test_client()
            pkt = client.get(f"/api/{cid}/packet")
            assert pkt.status_code == 200 and pkt.get_json()["docs_count"] == 1

            resp = client.post(
                f"/api/{cid}/facts",
                headers={"X-Case": "local", "X-Version": "2"},
                json={
                    "engine": "antigravity",
                    "create_copy": True,
                    "facts": {
                        "cause": "合同解除争议",
                        "facts": [
                            {
                                "id": "F01",
                                "t": "notice",
                                "title": "公司发出解除通知",
                                "recs": [{"d": "E01", "page": 0, "q": "本公司于2025年1月5日发出解除通知", "raw": "2025年1月5日", "s": "2025-01-05", "p": "day"}],
                            }
                        ],
                    },
                },
            )
            assert resp.status_code == 200, resp.get_data(as_text=True)
            data = resp.get_json()
            assert data["id"] != cid
            assert data["case_facts"]["facts"][0]["recs"][0]["sids"] == ["S1"]
            assert data["verify_report"]["stats"]["facts_accepted"] == 1
        finally:
            app.ROOT = saved_root

        assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h_before


if __name__ == "__main__":
    test_mode_a_lending_dispute_zero_regex_conflicts_and_bbox()
    test_mode_a_construction_dispute_hallucination_guards()
    test_mode_a_http_api_packet_and_non_destructive_facts_import()
    print("PASS 模式A跨案由测试全通过（民间借贷+建设工程零正则冲突检测、原图坐标绑定、防幻觉拒收与API闭环）")
