"""WP2 五层覆盖账本与统一异常队列专项回归测试（防假覆盖与静默漏证）：
1. 同行/邻行未吸收限定语假覆盖检出（含无限定语反例防误报）；
2. 通用文书（profile=None）未解释高风险原文检出；
3. photo.fuse 保留有框无字/低置信度手写盲区（blind_regions）+ 双引擎数字分歧检出；
4. 低可读性/空白页与截断长材料入队，五层 L1-L5 派生状态准确无冲突；
5. 人工处置必须留痕（confirm_irrelevant 缺理由拦截）、侧车 coverage.json 零改动 case.json、
   底层 OCR 修订后旧处置自动变 stale 重返队首（绝不错误继承）、且 external/client_checklist 快照零泄漏。
"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
import hashlib
import json
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

import app
from folio.facts import case_facts
from folio.trust import coverage
from folio.classic import pack as pack_mod
from folio.ingest import photo
from folio.trust import snapshot


def _mk_doc(eid, title, prof, spans, page_records=None):
    return dict(
        id=eid,
        title=title,
        filename=f"{eid}.pdf",
        category="合同协议",
        kind="其他",
        profile=prof,
        pages=1,
        page=0,
        checked=False,
        doubtful=False,
        refs=[[eid, 0]],
        page_records=page_records or [{"page": 0, "status": "parsed", "reason": "", "span_count": len(spans)}],
        spans=spans,
        text=["\n".join(s["text"] for s in spans)],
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
    )


def make_false_coverage_case():
    cid = uuid.uuid4().hex
    e01 = _mk_doc(
        "E01",
        "供货协议",
        None,
        [
            dict(
                id="E01-S1",
                page=0,
                box=[0.1, 0.10, 0.8, 0.03],
                text="2025年1月10日双方签订《供货协议》，约定货款总计 200,000.00 元，但须验收合格后方可付款。",
                score=0.98,
            ),
            dict(
                id="E01-S2",
                page=0,
                box=[0.1, 0.14, 0.8, 0.03],
                text="其中 30,000.00 元已以旧货抵扣，余款分期支付。",
                score=0.97,
            ),
        ],
    )
    e02 = _mk_doc(
        "E02",
        "签收单照片",
        "certificate",
        [
            dict(id="E02-S1", page=0, box=[0.1, 0.20, 0.6, 0.03], text="收到货款 12000 元", score=0.62),
        ],
    )
    photo.fuse(
        e02,
        {
            "reread": {"E02-S1": ["收到货款 120000 元", 0.78]},
            "detected": [
                {"box": [0.55, 0.72, 0.30, 0.05], "text": "已付", "score": 0.41},
                {"box": [0.12, 0.80, 0.25, 0.04], "text": "", "score": 0.0},
            ],
        },
    )
    e05 = _mk_doc(
        "E05",
        "对账函",
        None,
        [
            dict(
                id="E05-S1",
                page=0,
                box=[0.1, 0.15, 0.8, 0.03],
                text="2025年3月5日双方确认尚欠货款 85,000.00 元，买方主张扣减质量违约金 12,000.00 元。",
                score=0.96,
            ),
        ],
    )
    e06 = _mk_doc(
        "E06",
        "模糊附件页",
        None,
        [],
        page_records=[{"page": 0, "status": "low_quality", "reason": "清晰度过低", "span_count": 0}],
    )
    c = dict(
        id=cid,
        name="WP2假覆盖合成测试",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="",
        version=1,
        created="12-29 19:55",
        docs=[e01, e02, e05, e06],
        sources=[
            dict(id=d["id"], filename=d["filename"], pages=1, sha=str(i) * 64, page_records=d["page_records"])
            for i, d in enumerate([e01, e02, e05, e06], 1)
        ],
        records=[],
        confirmations=[],
        custom_facts=[],
        exports={},
        history=[],
    )
    raw = dict(
        cause="买卖合同纠纷",
        facts=[
            dict(
                id="F01",
                t="agree",
                title="约定货款总额20万元",
                state="agr",
                key=True,
                recs=[dict(d="E01", ln=1, q="约定货款总计 200,000.00 元", s="2025-01-10", p="day", amt=200000)],
            ),
        ],
    )
    b, _ = case_facts.verify_and_ground(c, raw, engine="test", covered_docs=["E01", "E02"], truncated_docs=["E01"])
    c["case_facts"] = b
    return c


def test_five_false_coverage_scenarios():
    c = make_false_coverage_case()
    # 1) photo.fuse 必须保留 2 个盲区（含 1 个空文字手写框），且不污染原有 span
    e02 = next(d for d in c["docs"] if d["id"] == "E02")
    assert len(e02.get("blind_regions") or []) == 2
    assert any(br["raw_text"] == "" and len(br["box"]) == 4 for br in e02["blind_regions"])

    ledger = coverage.build_coverage_ledger(c)
    excs = ledger["exceptions"]
    by_key = {x["key"]: x for x in excs}
    kinds = {x["kind"] for x in excs}

    # S1: 同行限定语 + 紧邻下一行抵扣句均检出
    assert "QUAL-SAME-E01-E01-S1-F01" in by_key
    assert "验收合格" in by_key["QUAL-SAME-E01-E01-S1-F01"]["qualifier_clause"]
    assert "QUAL-ADJ-E01-E01-S2-F01" in by_key
    assert "抵扣" in by_key["QUAL-ADJ-E01-E01-S2-F01"]["qualifier_clause"]

    # S2: 通用文书（profile=None）未进入 case_facts 的高风险行 E05-S1 检出
    assert "UNEXP-E05-E05-S1" in by_key
    assert by_key["UNEXP-E05-E05-S1"]["priority"] == "high"

    # S3: 2 个 OCR 盲区 + E02-S1 双引擎金额分歧（12000 vs 120000）检出
    blind_hits = [x for x in excs if x["kind"] == "ocr_blind_region"]
    assert len(blind_hits) == 2
    assert "DIV-E02-E02-S1" in by_key

    # S4: E06 模糊空白页 + E01 截断长材料检出
    assert "PAGE-E06-0" in by_key
    assert "TRUNC-E01" in by_key
    assert {"unabsorbed_qualifier", "unexplained_material", "ocr_blind_region", "ocr_divergence", "page_unreadable", "doc_truncated"}.issubset(kinds)

    # 五层派生状态校验
    layers = ledger["layers"]
    assert layers["l1_materials"]["total"] == 4 and layers["l1_materials"]["imported"] == 4
    assert layers["l2_pages"]["unreadable"] == 1  # E06
    assert layers["l2_pages"]["partial"] == 1  # E02
    assert layers["l3_regions"]["failed"] >= 2  # 至少含 2 个 blind_regions
    assert layers["l4_refs"]["qualify"] >= 2

    # 人工修订 E02-S1 后（写入 original），双引擎分歧告警自动消解
    c_fixed = copy.deepcopy(c)
    s_e02 = c_fixed["docs"][1]["spans"][0]
    s_e02["original"] = s_e02["text"]
    s_e02["text"] = "收到货款 120000 元"
    ledger_fixed = coverage.build_coverage_ledger(c_fixed)
    assert "DIV-E02-E02-S1" not in {x["key"] for x in ledger_fixed["exceptions"]}

    # 反例防误报：干净合同句（无限定词且已被引用）不误报 unabsorbed_qualifier
    c_clean = copy.deepcopy(c)
    c_clean["docs"][0]["spans"] = [
        dict(id="E01-S1", page=0, box=[0.1, 0.10, 0.8, 0.03], text="2025年1月10日双方签订《供货协议》，约定货款总计 200,000.00 元。", score=0.99)
    ]
    c_clean["docs"][0]["text"] = [c_clean["docs"][0]["spans"][0]["text"]]
    l_clean = coverage.build_coverage_ledger(c_clean)
    assert not any(x["kind"] == "unabsorbed_qualifier" for x in l_clean["exceptions"])


def test_disposition_stale_protection_sidecar_and_audience_isolation():
    c = make_false_coverage_case()
    with TemporaryDirectory() as td:
        root = Path(td)
        cid = c["id"]
        for d in c["docs"]:
            (root / cid / d["id"]).mkdir(parents=True)
        cpath = root / cid / "case.json"
        cpath.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        h0 = hashlib.sha256(cpath.read_bytes()).hexdigest()

        saved_root = app.ROOT
        app.ROOT = root
        try:
            client = app.app.test_client()
            hdr = {"X-Case": "local", "X-Version": "1"}

            # 1) GET /api/<cid>/coverage 只读且不改 case.json
            r_get = client.get(f"/api/{cid}/coverage")
            assert r_get.status_code == 200
            led1 = r_get.get_json()
            assert led1["queue_summary"]["active_total"] >= 7
            assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h0

            # 2) confirm_irrelevant 不填理由必须拦截（400）
            r_bad = client.post(
                f"/api/{cid}/coverage",
                headers=hdr,
                json=dict(key="UNEXP-E05-E05-S1", action="confirm_irrelevant", reason=""),
            )
            assert r_bad.status_code == 400

            # 3) 填理由处置后进入 resolved，落盘侧车 coverage.json，case.json 仍 1 字节未改
            r_ok = client.post(
                f"/api/{cid}/coverage",
                headers=hdr,
                json=dict(key="UNEXP-E05-E05-S1", action="confirm_irrelevant", reason="内部核实：属于另案对账单"),
            )
            assert r_ok.status_code == 200
            led2 = r_ok.get_json()
            assert "UNEXP-E05-E05-S1" not in {x["key"] for x in led2["exceptions"]}
            assert "UNEXP-E05-E05-S1" in {x["key"] for x in led2["resolved"]}
            assert (root / cid / "coverage.json").exists()
            assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h0, "异常处置走侧车，绝不改动 case.json"

            # 4) 底层 OCR 变动（E05-S1 金额改为 185,000 元并新增反证）→ 原“确认无关”绝不继承，自动标 stale 重返队首！
            c_mod = json.loads(cpath.read_text(encoding="utf-8"))
            c_mod["docs"][2]["spans"][0]["text"] = "2025年3月5日双方确认尚欠货款 185,000.00 元，买方拒绝付款并提出解除合同。"
            c_mod["docs"][2]["text"][0] = c_mod["docs"][2]["spans"][0]["text"]
            cpath.write_text(json.dumps(c_mod, ensure_ascii=False), encoding="utf-8")

            led3 = client.get(f"/api/{cid}/coverage").get_json()
            assert led3["queue_summary"]["stale_total"] == 1
            top = led3["exceptions"][0]
            assert top["key"] == "UNEXP-E05-E05-S1" and top["status"] == "stale" and top["stale"] is True

            # 5) external 与 client_checklist 快照绝不泄漏 coverage 内部异常或处置理由
            ext_txt = json.dumps(client.get(f"/api/{cid}/snapshot?audience=external").get_json(), ensure_ascii=False)
            cli_txt = json.dumps(client.get(f"/api/{cid}/snapshot?audience=client_checklist").get_json(), ensure_ascii=False)
            for forbidden in ("内部核实：属于另案对账单", "unabsorbed_qualifier", "ocr_blind_region", "coverage-ledger/1"):
                assert forbidden not in ext_txt, f"external 泄漏了 coverage 信息: {forbidden}"
                assert forbidden not in cli_txt, f"client_checklist 泄漏了 coverage 信息: {forbidden}"
        finally:
            app.ROOT = saved_root


if __name__ == "__main__":
    test_five_false_coverage_scenarios()
    test_disposition_stale_protection_sidecar_and_audience_isolation()
    print("PASS WP2 五层覆盖账本与统一异常队列全部回归测试通过（同段/邻行限定语、通用文书未解释、有框无字盲区、双引擎分歧、低可读页/截断、OCR改动stale防误继承、侧车零改case.json）")
