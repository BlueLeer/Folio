"""第一批验收回归测试：案由模板隔离、单方陈述与尚未核算、忽略材料全链路硬过滤、混合摘要阻断、三受众出稿隔离与待核草稿标识。"""

import sys as _sys
from pathlib import Path as _Path

_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
import json
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

import app
from folio.ai import llm_bridge
from folio.classic import pack as pack_mod
from folio.deliverables import deliverables, drafts
from folio.facts import case_facts, exporter as facts_export
from folio.reading import organizer
from folio.trust import coverage, ledger, scope_guard, snapshot
from tests import test_p1_deliverables


def _mk_doc(eid, title, cat, prof, text, *, ignored=False, items=None):
    sp = [dict(id=f"{eid}-S1", page=0, box=[0.1, 0.1, 0.8, 0.03], text=text, score=0.98)]
    return dict(
        id=eid,
        title=title,
        filename=f"{eid}.pdf",
        category=cat,
        kind="其他",
        profile=prof,
        ignored=ignored,
        ignored_reason="无实质价值" if ignored else "",
        pages=1,
        page=0,
        checked=False,
        doubtful=False,
        refs=[[eid, 0]],
        page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 1}],
        spans=sp,
        text=[text],
        items=items or [],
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


def _make_labor_case():
    cid = uuid.uuid4().hex
    docs = [
        _mk_doc("E01", "劳动合同", "合同协议", None, "2024年3月1日甲公司与张某签订劳动合同，月薪12000元。"),
        _mk_doc("E02", "解除劳动合同通知书", "履行交付", None, "2025年2月10日公司向张某出具解除劳动合同通知书。"),
        _mk_doc("E03", "微信聊天截图", "沟通记录", "chat", "张某自述：部门经理口头通知其无需到岗。"),
    ]
    return dict(
        id=cid,
        name="张某劳动争议合成测试",
        pack=pack_mod.DEFAULT,
        demo=False,
        cause="劳动争议",
        party_role="劳动者",
        cause_confirmed=True,
        brief="劳动者主张违法解除赔偿金。",
        version=1,
        created="12-30 10:00",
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


def test_cause_template_guard_labor_unknown_buyer_and_confirmed_seller():
    # 1) 劳动争议案件：绝不出现买卖合同卖方标题、默认争点和起诉状
    labor = _make_labor_case()
    tbl_labor = drafts.build_issue_table(labor)
    assert "买卖合同" not in tbl_labor["cause_template"]
    assert "卖方代理" not in tbl_labor["cause_template"]
    assert tbl_labor["cause_profile"]["sales_draft_allowed"] is False
    assert tbl_labor["catalog_source"] == "generic"
    assert not any(g["issue_id"].startswith("I-") for g in tbl_labor["issues"])

    # 2) 未知案由：绝不误套买卖合同卖方模板
    unknown = copy.deepcopy(labor)
    unknown.update(cause="", party_role="", cause_confirmed=False)
    tbl_unk = drafts.build_issue_table(unknown)
    assert "买卖合同" not in tbl_unk["cause_template"]
    assert tbl_unk["cause_profile"]["sales_draft_allowed"] is False

    # 3) 买卖合同买方代理：不得开放卖方起诉状初稿
    buyer_case = copy.deepcopy(labor)
    buyer_case.update(cause="买卖合同纠纷", party_role="买方代理", cause_confirmed=True)
    tbl_buyer = drafts.build_issue_table(buyer_case)
    assert tbl_buyer["cause_profile"]["sales_draft_allowed"] is False

    # 4) HTTP 导出闸口与前端 cause_profile 一致
    with TemporaryDirectory() as td:
        root = Path(td)
        cid = labor["id"]
        (root / cid).mkdir(parents=True)
        (root / cid / "case.json").write_text(json.dumps(labor, ensure_ascii=False), encoding="utf-8")
        saved_root = app.ROOT
        app.ROOT = root
        try:
            client = app.app.test_client()
            v = client.get(f"/api/{cid}").get_json()
            assert v["cause_profile"]["sales_draft_allowed"] is False
            r_draft = client.get(f"/api/{cid}/draft/export/docx")
            assert r_draft.status_code == 400
            assert "买卖合同" in (r_draft.get_json() or {}).get("error", "")

            # 确认为买卖合同卖方代理后开放
            r_upd = client.post(
                f"/api/{cid}/reading",
                headers={"X-Case": "local", "X-Version": "1"},
                json=dict(op="cause", cause="买卖合同纠纷", party_role="卖方代理", cause_confirmed=True),
            )
            assert r_upd.status_code == 200
            assert r_upd.get_json()["cause_profile"]["sales_draft_allowed"] is True
            r_ok = client.get(f"/api/{cid}/draft/export/docx")
            assert r_ok.status_code == 200
            assert "待核草稿" in test_p1_deliverables._docx_all_text(r_ok.data)
        finally:
            app.ROOT = saved_root


def test_stmt_only_label_and_ledger_not_accounted_vs_zero():
    c = _make_labor_case()
    raw = dict(
        cause="劳动争议",
        facts=[
            dict(
                id="F01",
                t="comm",
                title="张某微信自述被口头辞退",
                state="occ",
                key=True,
                recs=[dict(d="E03", ln=1, p="none", stmt=True)],
            )
        ],
    )
    bundle, _ = case_facts.verify_and_ground(c, raw, engine="test")
    c["case_facts"] = bundle
    # case_facts 中 stmt_only 主标签只留「单方陈述」，绝不标「已发生」
    assert bundle["facts"][0]["stmt_only"] is True
    assert bundle["facts"][0]["state_label"] == "单方陈述"

    dm = facts_export.build_delivery_model(c)
    fr0 = dm["chronicle"][0]
    assert fr0["state_label"] == "单方陈述"
    assert "已发生" not in fr0["status_summary"]
    html_out = facts_export.export_html(c)
    assert "class='tag warn'>单方陈述</span>" in html_out
    assert "class='tag occ'>已发生</span>" not in html_out

    # 账本无有效交易/合同时显示「尚未核算」
    led_empty = ledger.build_ledger(c)
    assert led_empty["summary"]["accounting_ready"] is False
    assert led_empty["summary"]["confirmed_net_paid_yuan"] == "尚未核算"
    assert led_empty["summary"]["total_allocated_yuan"] == "尚未核算"

    # 账本有真实收款 5000 且退款 5000 时，确实为零（与「尚未核算」区分）
    c_zero = copy.deepcopy(c)
    c_zero["docs"].extend(
        [
            _mk_doc(
                "E04",
                "入账流水",
                "收付款记录",
                "bank",
                "2025年1月5日 转入 5,000.00 元 流水号 Z001",
                items=[dict(id="I4", page=0, title="入账", text="转入5000", status="pending", sid="E04-S1", sids=["E04-S1"], values=dict(amount="5000", date="2025-01-05", direction="入账"))],
            ),
            _mk_doc(
                "E05",
                "退款回单",
                "收付款记录",
                "bank",
                "2025年1月6日 退回 5,000.00 元 流水号 Z002",
                items=[dict(id="I5", page=0, title="退款", text="退回5000", status="pending", sid="E05-S1", sids=["E05-S1"], values=dict(amount="-5000", date="2025-01-06", direction="退款"))],
            ),
        ]
    )
    c_zero.pop("case_facts", None)
    led_zero = ledger.build_ledger(c_zero)
    assert led_zero["summary"]["accounting_ready"] is True
    assert led_zero["summary"]["confirmed_net_paid_yuan"] == "0.00"


def test_ignored_doc_hard_filtering_11_docs_and_mixed_summary_guard():
    cid = uuid.uuid4().hex
    docs = [
        _mk_doc(f"E{i:02d}", f"有效材料{i}", "合同协议", None, f"第{i}份有效合同正文，编号 DOC_{i:02d}。")
        for i in range(1, 11)
    ]
    # 第 11 份标记为忽略，埋入唯一绝密测试标记
    secret_marker = "SECRET_IGNORED_TOKEN_9911"
    docs.append(_mk_doc("E11", "已忽略内部备忘", "其他材料", None, f"涉密草稿 {secret_marker}，不应外发。", ignored=True))
    c = dict(
        id=cid,
        name="11份忽略1份测试",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="",
        version=1,
        created="12-30 10:00",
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

    # 1) 全量 OCR 包：只含 10 份有效材料，绝不含 E11 与 secret_marker
    pkt = case_facts.export_ocr_packet(c)
    assert pkt["docs_count"] == 10
    assert pkt["excluded_ignored_count"] == 1
    assert "E11" not in [d["id"] for d in pkt["docs"]]
    assert secret_marker not in json.dumps(pkt, ensure_ascii=False)

    # 2) redo 包与争点审校包：同样硬排除 E11
    redo_pkt = llm_bridge.build_redo_packet(c, [dict(redo_id="R01", d="E11", reason="test"), dict(redo_id="R02", d="E01", reason="test")])
    assert "E11" not in redo_pkt["valid_doc_ids"]
    assert all(d["id"] != "E11" for d in redo_pkt["docs"])
    assert secret_marker not in json.dumps(redo_pkt, ensure_ascii=False)

    issue_pkt = llm_bridge.build_issue_packet(c, "G-01")
    assert "E11" not in issue_pkt["scope"]["included"]
    assert "E11" in issue_pkt["scope"]["ignored_excluded"]
    assert secret_marker not in json.dumps(issue_pkt, ensure_ascii=False)

    # 3) 混合摘要反例：原先 E01 与 E11 共同生成了摘要与混合事实，现 E11 被忽略
    c_before = copy.deepcopy(c)
    c_before["docs"][-1]["ignored"] = False
    raw = dict(
        cause="合同纠纷",
        summary=f"综合 E01 与 E11（含 {secret_marker}）形成的混合全案摘要。",
        facts=[
            dict(
                id="F01",
                t="other",
                title="混合来源事实",
                state="occ",
                key=True,
                recs=[dict(d="E01", ln=1), dict(d="E11", ln=1)],
            ),
            dict(
                id="F02",
                t="other",
                title="纯有效事实",
                state="occ",
                key=True,
                recs=[dict(d="E02", ln=1)],
            ),
        ],
    )
    bundle, _ = case_facts.verify_and_ground(c_before, raw, engine="test")
    c["case_facts"] = bundle
    # 内部历史留痕不删除
    assert len(c["case_facts"]["facts"]) == 2

    # 增量包必须检测到混合污染并阻断外发
    try:
        case_facts.export_incremental_packet(c, c["case_facts"])
        raise AssertionError("含混合忽略来源的增量包必须阻断发送")
    except ValueError as e:
        assert "已忽略" in str(e)

    # 外发前预览准确报告 10 份有效、1 份已排除忽略，且增量模式报告阻断
    prev_full = scope_guard.build_outbound_preview(c, service="http://127.0.0.1:11434/v1", model="qwen3", incremental=False)
    assert prev_full["active_doc_count"] == 10
    assert prev_full["ignored_excluded_count"] == 1
    assert prev_full["blocked"] is False

    prev_inc = scope_guard.build_outbound_preview(c, service="http://127.0.0.1:11434/v1", model="qwen3", incremental=True)
    assert prev_inc["blocked"] is True
    assert "已忽略" in prev_inc["blocked_reason"]

    # 无混合污染时（仅纯有效事实），uncovered_doc_ids 不把 E11 当作未覆盖材料
    c["case_facts"]["summary"] = ""
    c["case_facts"]["facts"] = [c["case_facts"]["facts"][1]]
    uncov = case_facts.uncovered_doc_ids(c, c["case_facts"])
    assert "E11" not in uncov

    # 4) 覆盖异常队列也不包含已忽略材料
    cov = coverage.build_coverage_ledger(c)
    assert all(ex["doc"] != "E11" for ex in cov["exceptions"])


def test_counter_check_manual_only_and_organizer_missing_hint_unchecked():
    c = _make_labor_case()
    with TemporaryDirectory() as td:
        cdir = Path(td)
        tbl0 = drafts.build_issue_table(c, case_dir=cdir)
        # 无反证项默认「未核查」，绝不默认显示「已核查」
        r0 = tbl0["rows"][0] if tbl0["rows"] else None
        if not r0:
            c["docs"][0]["items"] = [
                dict(id="I1", page=0, title="合同月薪", text="月薪12000元", key=True, status="pending", sid="E01-S1", sids=["E01-S1"])
            ]
            tbl0 = drafts.build_issue_table(c, case_dir=cdir)
            r0 = tbl0["rows"][0]
        assert r0["counter_checked_none"] is False
        assert r0["counter_check_label"] == "未核查"

        # 律师主动标记后才变为「已核查，暂未发现」
        coverage.apply_coverage_action(c, dict(op="counter_check", row_id=r0["row_id"], status="checked_none"), case_dir=cdir)
        tbl1 = drafts.build_issue_table(c, case_dir=cdir)
        r1 = next(r for r in tbl1["rows"] if r["row_id"] == r0["row_id"])
        assert r1["counter_checked_none"] is True
        assert r1["counter_check_label"] == "已核查，暂未发现"

    # 整理建议：存在页码缺口/疑点的合并组不得默认勾选
    raw_plan = dict(
        case_overview="测试",
        merge_proposals=[
            dict(title="拍照合同", category="合同协议", docs=["E01", "E02"], reason="多页合同", missing_hint="第 2 页未识出页脚数字")
        ],
    )
    guarded = organizer.validate_and_guard_plan(c, raw_plan, engine="rules")
    assert guarded["merge_proposals"][0]["default_checked"] is False


if __name__ == "__main__":
    test_cause_template_guard_labor_unknown_buyer_and_confirmed_seller()
    test_stmt_only_label_and_ledger_not_accounted_vs_zero()
    test_ignored_doc_hard_filtering_11_docs_and_mixed_summary_guard()
    test_counter_check_manual_only_and_organizer_missing_hint_unchecked()
    print("PASS 第一批全部回归测试通过（案由隔离、单方陈述、尚未核算、11份忽略1份硬过滤与混合摘要阻断、人工反证核查、缺页不预选）")
