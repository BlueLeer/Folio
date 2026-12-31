"""阶段1隔离回归测试：唯一待核池与争点归属引用 + GPT 复现的 5 类高危漏洞修复。"""

import copy
import sys as _sys
from pathlib import Path as _Path

_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

from folio.deliverables import deliverables, drafts
from folio.facts import case_facts, decisions, exporter
from folio.trust import coverage, ledger, snapshot


def _make_doc(did, title, text, *, profile=None, spans=None, items=None, refs=None, ignored=False, checked=True):
    sp_list = spans if spans is not None else [dict(id=f"S-{did}-1", page=0, text=text, box=[0.1, 0.1, 0.8, 0.2], score=0.98)]
    return dict(
        id=did,
        title=title,
        filename=f"{title}.pdf",
        category="合同材料",
        kind="其他",
        pages=1,
        refs=refs if refs is not None else [[f"SRC-{did}", 0]],
        page_records=[dict(page=0, status="parsed")],
        text=[text],
        spans=sp_list,
        items=list(items or []),
        marks=[],
        ocr_ok=[0],
        profile=profile,
        profiles={},
        turns={},
        warnings=[],
        checked=checked,
        doubtful=False,
        ignored=ignored,
    )


def test_link_issue_keeps_exception_active_and_preserves_link():
    """GPT 高风险#1：link_issue 绝不把未核 OCR 异常当已处置销掉；后续 ocr_reviewed 也不抹除已关联争点。"""
    d1 = _make_doc(
        "E01",
        "解除通知",
        "载明缺勤 200 小时，扣款 12000 元",
        spans=[
            dict(
                id="S-E01-1",
                page=0,
                text="载明缺勤 200 小时，扣款 12000 元",
                alternative="载明缺勤 200 小时，扣款 120000 元",
                box=[0.1, 0.1, 0.8, 0.2],
                score=0.95,
            )
        ],
    )
    case = dict(
        id="a" * 32,
        name="合成劳动案",
        cause="劳动争议",
        cause_subtype="劳动合同解除纠纷",
        cause_confirmed=True,
        role="劳动者代理",
        version=1,
        docs=[d1],
        sources=[dict(id="SRC-E01", sha="sha1")],
        records=[],
        confirmations=[],
    )
    st = coverage.load_actions(None)
    led1 = coverage.build_coverage_ledger(case, actions_state=st)
    div_exc = next(x for x in led1["exceptions"] if x["kind"] == "ocr_divergence")

    # 1) 关联到 L-03：仍保持在 exceptions（未销账！）且带 linked_issue_id='L-03'
    led2 = coverage.apply_coverage_action(
        case,
        dict(key=div_exc["key"], action="link_issue", issue_id="L-03"),
        actions_state=st,
    )
    active_keys = {x["key"] for x in led2["exceptions"]}
    assert div_exc["key"] in active_keys, "关联争点后异常绝不能消失"
    linked_exc = next(x for x in led2["exceptions"] if x["key"] == div_exc["key"])
    assert linked_exc["linked_issue_id"] == "L-03"
    assert led2["queue_summary"]["high_priority"] >= 1

    # 2) 再核对原图 ocr_reviewed：进入 resolved，且 linked_issue_id 依然保留为 L-03
    led3 = coverage.apply_coverage_action(
        case,
        dict(key=div_exc["key"], action="ocr_reviewed", reason="已核原图确认12000元"),
        actions_state=st,
    )
    assert div_exc["key"] not in {x["key"] for x in led3["exceptions"]}
    res_exc = next(x for x in led3["resolved"] if x["key"] == div_exc["key"])
    assert res_exc["linked_issue_id"] == "L-03"


def test_three_state_backend_guard_est_and_decision_export_labels():
    """GPT 高风险#2 & #3：未核原文禁止越级采信；est 不可通过裁决升格采信；confirm/dismiss 不写成律师已采信。"""
    d1 = _make_doc("E01", "协议甲", "试算金额 10000 元")
    d2 = _make_doc("E02", "通知乙", "试算金额 20000 元")
    case = dict(
        id="b" * 32,
        name="合成三态案",
        cause="买卖合同纠纷",
        cause_confirmed=True,
        role="卖方代理",
        version=1,
        docs=[d1, d2],
        sources=[dict(id="SRC-E01", sha="s1"), dict(id="SRC-E02", sha="s2")],
        records=[],
        confirmations=[],
        decisions={},
        changes=[],
    )
    raw = dict(
        facts=[
            dict(
                id="F01",
                issue_id="I-01",
                t="other",
                title="合同普通事实",
                state="occ",
                key=True,
                recs=[dict(d="E01", ln=1)],
            ),
            dict(
                id="F02",
                issue_id="I-04",
                t="other",
                title="试算余额",
                state="est",
                key=True,
                recs=[dict(d="E01", ln=1, amt=10000), dict(d="E02", ln=1, amt=20000)],
            ),
        ]
    )
    case["case_facts"], rep = case_facts.verify_and_ground(case, raw)
    assert not rep["errors"], rep

    # 1) 未先标记 source_verified，直接 adopted 必须被后端拒绝
    st = coverage.load_actions(None)
    blocked = False
    try:
        coverage.apply_coverage_action(
            case,
            dict(op="row_verify", row_id="ROW-FACT-F01", stage="adopted"),
            actions_state=st,
        )
    except ValueError as e:
        blocked = "已核对原文" in str(e)
    assert blocked, "未核原文直接 adopted 必须被后端拦截"

    # 2) est 行即便通过 decision.adopt，也绝不变成 lawyer_adopted=True
    t0 = decisions.build_decision_targets(case)[0]
    decisions.apply_decision(
        case,
        dict(target_key=t0["target_key"], op="adopt", chosen_option_sig=t0["options"][0]["sig"], fingerprint=t0["fingerprint"]),
    )
    tbl = drafts.build_issue_table(case)
    f02_row = next(r for r in tbl["rows"] if r["row_id"] == "ROW-FACT-F02")
    assert f02_row["fact_kind"] == "est" and f02_row["lawyer_adopted"] is False

    # 3) confirm / dismiss 在交付模型中绝不写成“律师已采信”
    for op, expect in (("confirm", "律师已核知晓"), ("dismiss", "律师已标暂忽略")):
        c2 = copy.deepcopy(case)
        c2["decisions"] = {}
        t_cur = decisions.build_decision_targets(c2)[0]
        decisions.apply_decision(c2, dict(target_key=t_cur["target_key"], op=op, fingerprint=t_cur["fingerprint"]))
        dm = exporter.build_delivery_model(c2)
        f02_dm = next(x for x in dm["chronicle"] if x["id"] == "F02")
        assert expect in f02_dm["status_summary"], f02_dm["status_summary"]
        assert "律师已采信" not in f02_dm["status_summary"], f02_dm["status_summary"]


def test_add_gap_preserves_distinct_questions_under_same_matter_key():
    """GPT 高风险#4：同一 matter_key 下不同补证问句分别保存，相同问句才合并来源。"""
    case = dict(id="c" * 32, name="补证案", version=1, docs=[_make_doc("E01", "合同", "正文")], custom_gaps=[], gap_checks={})
    deliverables.apply_deliverable_op(
        case,
        dict(op="add_gap", matter_key="L-04", question="请补充外勤审批单。", why="理由1", targets=[dict(doc="E01", page=0)]),
    )
    deliverables.apply_deliverable_op(
        case,
        dict(op="add_gap", matter_key="L-04", question="请补充主管微信派工原截图。", why="理由2", targets=[dict(doc="E01", page=0)]),
    )
    assert len(case["custom_gaps"]) == 2
    assert {g["question"] for g in case["custom_gaps"]} == {"请补充外勤审批单。", "请补充主管微信派工原截图。"}

    # 相同问句仍合并来源，不重复造题
    deliverables.apply_deliverable_op(
        case,
        dict(op="add_gap", matter_key="L-04", question="请补充外勤审批单", why="理由3", targets=[dict(doc="E01", page=0)]),
    )
    assert len(case["custom_gaps"]) == 2


def test_stmt_only_guards_and_external_high_priority_coverage_gate():
    """GPT 高风险#5、#6、#9：聊天显式 stmt=false 仍强制单方陈述；聊天 agr 不入台账义务；忽略客观件后重算 stmt_only；高优 OCR 分歧进对外闸口。"""
    d_chat = _make_doc("E01", "微信记录", "我方称约定货款 100 元", profile="chat")
    d_bank = _make_doc(
        "E02",
        "银行回单",
        "收款 100 元",
        profile="bank",
        spans=[
            dict(
                id="S-E02-1",
                page=0,
                text="收款 100 元",
                alternative="收款 1000 元",
                box=[0.1, 0.1, 0.8, 0.2],
                score=0.95,
            )
        ],
    )
    case = dict(
        id="d" * 32,
        name="单方陈述与闸口案",
        cause="买卖合同纠纷",
        cause_confirmed=True,
        role="卖方代理",
        version=1,
        docs=[d_chat, d_bank],
        sources=[dict(id="SRC-E01", sha="s1"), dict(id="SRC-E02", sha="s2")],
        records=[],
        confirmations=[],
    )
    raw = dict(
        facts=[
            dict(id="F01", t="agree", title="聊天称约定货款", state="agr", recs=[dict(d="E01", ln=1, amt=100, stmt=False)]),
            dict(
                id="F02",
                t="pay",
                title="付款经过",
                state="occ",
                recs=[dict(d="E01", ln=1, amt=100, stmt=False), dict(d="E02", ln=1, amt=100, stmt=False)],
            ),
        ]
    )
    case["case_facts"], rep = case_facts.verify_and_ground(case, raw)
    assert not rep["errors"], rep
    f01 = case["case_facts"]["facts"][0]
    assert f01["recs"][0]["stmt"] is True and f01["stmt_only"] is True

    # 仅聊天 agr 不得生成台账合同义务
    led = ledger.build_ledger(case)
    assert led["obligations"] == [], led["obligations"]

    # 对外快照高优 OCR 分歧必须触发待核闸口
    ext_before = snapshot.resolve_case_snapshot(case, audience="external")
    assert ext_before["pending_gate"]["high_priority_coverage"] >= 1
    assert ext_before["pending_gate"]["has_pending_blockers"] is True

    # 将客观银行回单标为忽略后，混合事实 F02 在对外快照中必须重算为 stmt_only=True
    d_bank["ignored"] = True
    ext_after = snapshot.resolve_case_snapshot(case, audience="external")
    f02_ext = next(f for f in ext_after["facts"] if f["id"] == "F02")
    assert f02_ext["stmt_only"] is True


def test_unified_pending_pool_cross_issue_and_global_binding():
    """唯一待核池守恒：单争点、跨争点（只计1次、两争点皆可见）、全局体检与人工 link_issue 归属。"""
    d_con = _make_doc("E01", "劳动合同", "身份证号 110101199001011237 税前基本工资 12000 元/月")
    d_adj = _make_doc(
        "E02",
        "岗位调整通知书",
        "身份证号 11010119900101123b 薪酬标准为 6000 元/月",
        spans=[
            dict(
                id="S-E02-1",
                page=0,
                text="身份证号 11010119900101123b 薪酬标准为 6000 元/月",
                alternative="身份证号 11010119900101123b 薪酬标准为 60000 元/月",
                box=[0.1, 0.1, 0.8, 0.2],
                score=0.95,
            )
        ],
    )
    case = dict(
        id="e" * 32,
        name="自上而下融合案",
        cause="劳动争议",
        cause_subtype="劳动合同解除纠纷",
        cause_confirmed=True,
        role="劳动者代理",
        version=1,
        docs=[d_con, d_adj],
        sources=[dict(id="SRC-E01", sha="s1"), dict(id="SRC-E02", sha="s2")],
        records=[],
        confirmations=[],
    )
    raw = dict(
        facts=[
            dict(id="F01", issue_id="L-01", t="agree", title="劳动合同签订与基本工资", state="agr", recs=[dict(d="E01", ln=1)]),
            dict(id="F02", issue_id="L-05", t="notice", title="单方岗位调整与薪酬通知", state="occ", recs=[dict(d="E02", ln=1)]),
        ]
    )
    case["case_facts"], rep = case_facts.verify_and_ground(case, raw)
    assert not rep["errors"], rep

    tbl = drafts.build_issue_table(case)
    ps = tbl["pending_summary"]
    pool = tbl["pending_pool"]
    assert ps["total_unique"] == len(pool)
    assert ps["total_unique"] == ps["issue_bound_unique"] + ps["cross_issue_unique"] + ps["global_unique"]

    # 薪资标准差异跨越 E01(L-01) 与 E02(L-05) → 跨争点项只存 1 份，且同时出现在 L-01 与 L-05 的 blockers 中
    sal_blockers = [b for b in pool if b.get("rule_id") == "salary_standard_delta"]
    assert len(sal_blockers) == 1
    assert sal_blockers[0]["scope"] == "cross_issue"
    assert sal_blockers[0]["related_issue_ids"] == ["L-01", "L-05"]
    by_iid = {g["issue_id"]: g for g in tbl["issues"]}
    assert any(b["blocker_id"] == sal_blockers[0]["blocker_id"] for b in by_iid["L-01"]["blockers"])
    assert any(b["blocker_id"] == sal_blockers[0]["blocker_id"] for b in by_iid["L-05"]["blockers"])

    # 证件号 OCR 异常属于全卷通用体检，绝不强行归入单一争点
    id_blockers = [b for b in pool if b.get("rule_id") == "id_ocr_anomaly"]
    assert len(id_blockers) == 1 and id_blockers[0]["scope"] == "global"
    assert any(b["blocker_id"] == id_blockers[0]["blocker_id"] for b in tbl["global_blockers"])


if __name__ == "__main__":
    test_link_issue_keeps_exception_active_and_preserves_link()
    test_three_state_backend_guard_est_and_decision_export_labels()
    test_add_gap_preserves_distinct_questions_under_same_matter_key()
    test_stmt_only_guards_and_external_high_priority_coverage_gate()
    test_unified_pending_pool_cross_issue_and_global_binding()
    print("PASS 阶段1唯一待核池、争点归属引用与5类高危漏洞修复全部回归测试通过")
