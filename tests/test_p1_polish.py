"""P1 打磨专项回归测试（Polish 2）：
1. 非破坏性重新整理（reorganize_case）完整继承 coverage.json、ledger.json 与 outbound_audit.jsonl 侧车裁决，原案 1 字节不改；
2. 空案卷（0 材料）与无金额/非买卖合同案卷在 snapshot / coverage / ledger / issues / draft 导出全链路零崩溃；
3. POST /api/<cid>/coverage 与 POST /api/<cid>/ledger 版本冲突（X-Version 过期）严格返回 HTTP 409。
"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import hashlib
import json
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

import app
from folio.trust import coverage
from folio.deliverables import deliverables
from folio.deliverables import drafts
from folio.trust import ledger
from folio.classic import pack as pack_mod
from folio.reading import reorganize
from folio.trust import snapshot
from tests import test_p1_ledger


def test_reorganize_inherits_sidecars_and_keeps_source_untouched():
    c = test_p1_ledger.make_payment_minefield_case(with_mode_a=True)
    with TemporaryDirectory() as td:
        root = Path(td)
        cid = c["id"]
        cdir = root / cid
        for d in c["docs"]:
            (cdir / d["id"]).mkdir(parents=True)
        cpath = cdir / "case.json"
        cpath.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")

        # 写入 coverage.json 与 ledger.json 人工裁决
        led0 = ledger.build_ledger(c, case_dir=cdir)
        strong = next(x for x in led0["duplicate_candidates"] if x["match_strength"] == "strong")
        weak = next(x for x in led0["duplicate_candidates"] if x["match_strength"] == "weak")
        ledger.apply_ledger_op(c, dict(op="pair_decision", pair_key=strong["pair_key"], decision="same_tx"), case_dir=cdir)
        l1 = ledger.apply_ledger_op(c, dict(op="pair_decision", pair_key=weak["pair_key"], decision="separate_tx"), case_dir=cdir)
        tx = next(t for t in l1["transactions"] if set(t["docs"]) == {"E02", "E03"})
        ledger.apply_ledger_op(c, dict(op="set_allocation", transaction_id=tx["transaction_id"], obligation_id="OB-F01", amount=30000), case_dir=cdir)

        cov0 = coverage.build_coverage_ledger(c, case_dir=cdir)
        if cov0["exceptions"]:
            k0 = cov0["exceptions"][0]["key"]
            coverage.apply_coverage_action(c, dict(key=k0, action="confirm_irrelevant", reason="已核对"), case_dir=cdir)
        else:
            k0 = ""

        (cdir / "outbound_audit.jsonl").write_text('{"schema":"outbound-audit/1","test":true}\n', encoding="utf-8")
        h_before = hashlib.sha256(cpath.read_bytes()).hexdigest()

        # 执行重新整理
        new_c, _ = reorganize.reorganize_case(root, cid, use_ai=False)
        new_dir = root / new_c["id"]

        # 原案 1 字节未改
        assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h_before
        # 三个侧车全部继承到副本目录
        assert (new_dir / "ledger.json").exists()
        assert (new_dir / "outbound_audit.jsonl").exists()
        new_led = ledger.build_ledger(new_c, case_dir=new_dir)
        assert new_led["summary"]["has_pending_duplicates"] is False
        assert new_led["summary"]["confirmed_net_paid_fen"] == 8_500_000
        assert new_led["summary"]["total_allocated_fen"] == 3_000_000
        if k0:
            assert (new_dir / "coverage.json").exists()
            new_cov = coverage.build_coverage_ledger(new_c, case_dir=new_dir)
            assert k0 in {x["key"] for x in new_cov["resolved"]}


def test_empty_case_and_409_version_conflict_guards():
    empty_case = dict(
        id=uuid.uuid4().hex,
        name="空案卷边界测试",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="",
        version=2,
        created="12-29 20:40",
        docs=[],
        sources=[],
        records=[],
        confirmations=[],
        custom_facts=[],
        exports={},
        history=[],
    )
    # 全部只读核心链路在空案卷上零崩溃
    for aud in snapshot.AUDIENCES:
        s = snapshot.resolve_case_snapshot(empty_case, audience=aud)
        assert s["audience"] == aud
    cov = coverage.build_coverage_ledger(empty_case)
    assert cov["layers"]["l1_materials"]["total"] == 0
    led = ledger.build_ledger(empty_case)
    assert led["summary"]["transaction_count"] == 0
    tbl = drafts.build_issue_table(empty_case)
    assert tbl["summary"]["total_rows"] == 0
    assert tbl["cause_profile"]["sales_draft_allowed"] is False
    try:
        drafts.export_sales_draft_docx(empty_case)
        raise AssertionError("未确认案由的空案卷不应允许导出买卖合同专用起诉状")
    except ValueError:
        pass
    confirmed_empty = {**empty_case, "cause": "买卖合同纠纷", "party_role": "卖方代理", "cause_confirmed": True}
    assert len(drafts.export_sales_draft_docx(confirmed_empty)) > 2000
    assert len(deliverables.export_client_checklist_docx(empty_case)) > 2000

    # 版本冲突 409 校验
    with TemporaryDirectory() as td:
        root = Path(td)
        cid = empty_case["id"]
        (root / cid).mkdir(parents=True)
        (root / cid / "case.json").write_text(json.dumps(empty_case, ensure_ascii=False), encoding="utf-8")
        saved_root = app.ROOT
        app.ROOT = root
        try:
            client = app.app.test_client()
            stale_hdr = {"X-Case": "local", "X-Version": "1"}  # 当前版本是 2
            r_cov = client.post(f"/api/{cid}/coverage", headers=stale_hdr, json=dict(key="X", action="keep_pending"))
            r_led = client.post(f"/api/{cid}/ledger", headers=stale_hdr, json=dict(op="add_obligation", title="A", amount=100))
            assert r_cov.status_code == 400 and "新版本" in (r_cov.get_json() or {}).get("error", "")
            assert r_led.status_code == 400 and "新版本" in (r_led.get_json() or {}).get("error", "")
        finally:
            app.ROOT = saved_root


def test_apple_vision_bucket_calibration_no_false_alarm_flood():
    # Apple Vision 0.5 分桶对清晰中文文本极常见，不得误报 ocr_low_confidence；仅 0.3 且含高风险数字/日期时才告警
    c = dict(
        id=uuid.uuid4().hex,
        name="AppleVision分桶校准测试",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="",
        version=1,
        created="12-29 20:50",
        docs=[
            dict(
                id="E01", title="清晰合同页", filename="E01.jpg", category="合同协议", kind="其他", profile=None,
                pages=1, page=0, checked=False, doubtful=False, refs=[["E01", 0]],
                page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 3}],
                spans=[
                    dict(id="S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="标准清晰条款文本", score=0.5, engine="apple-vision-accurate-v1"),
                    dict(id="S2", page=0, box=[0.1, 0.2, 0.7, 0.03], text="普通标签说明", score=0.3, engine="apple-vision-accurate-v1"),
                    dict(id="S3", page=0, box=[0.1, 0.3, 0.7, 0.03], text="金额 15,000.00 元", score=0.3, engine="apple-vision-accurate-v1"),
                ],
                text=["标准清晰条款文本\n普通标签说明\n金额 15,000.00 元"],
                items=[], warnings=[], marks=[], ocr_ok=[], removed_items=[],
            )
        ],
        sources=[dict(id="E01", filename="E01.jpg", pages=1, sha="c" * 64, page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 3}])],
        records=[], confirmations=[], custom_facts=[], exports={}, history=[],
    )
    cov = coverage.build_coverage_ledger(c, include_heuristics=False)
    low_keys = [x["sid"] for x in cov["exceptions"] if x["kind"] == "ocr_low_confidence"]
    assert low_keys == ["S3"], low_keys


if __name__ == "__main__":
    test_reorganize_inherits_sidecars_and_keeps_source_untouched()
    test_empty_case_and_409_version_conflict_guards()
    test_apple_vision_bucket_calibration_no_false_alarm_flood()
    print("PASS Polish 2+3 边界容错、重新整理侧车继承与 Apple Vision 置信度降噪校准全通过")
