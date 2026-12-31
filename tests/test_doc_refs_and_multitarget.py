"""隔离回归测试：全系统物理源页锚点、去内部 E 编号、v2 解耦指纹兼容、台账/覆盖/重整防误判与全量多目标保留。"""

import copy
import hashlib
import json
import re
import sys as _sys
from pathlib import Path as _Path

_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

from folio.core import doc_refs
from folio.deliverables import deliverables
from folio.facts import case_facts, decisions
from folio.reading import cross_audit, evidence, organizer, reading
from folio.trust import coverage, ledger


def _make_doc(did, title, texts, refs, *, spans=None, items=None, profile=None, category="合同材料"):
    return dict(
        id=did,
        title=title,
        filename=f"{title}.pdf",
        category=category,
        kind="其他",
        pages=len(texts),
        refs=refs,
        page_records=[dict(page=i, status="parsed") for i in range(len(texts))],
        text=list(texts),
        spans=list(spans or []),
        items=list(items or []),
        marks=[],
        ocr_ok=list(range(len(texts))),
        profile=profile,
        profiles={},
        turns={},
        warnings=[],
        checked=False,
        doubtful=False,
    )


def test_cross_audit_exact_page_anchor_and_no_ecodes():
    """GPT 高风险#1：工资在第2页、第1页仅封面摘录时，必须精准指向第2页，绝不回退到第1页封面，且文案不含 E01/E02。"""
    d1 = _make_doc(
        "E01",
        "劳动合同",
        ["封面：劳动合同书", "第三条 税前基本工资 12000 元/月。"],
        [["SRC_A", 0], ["SRC_A", 1]],
        spans=[
            dict(id="S-A-0", page=0, text="封面：劳动合同书", box=[0.1, 0.1, 0.5, 0.15]),
            dict(id="S-A-1", page=1, text="第三条 税前基本工资 12000 元/月。", box=[0.1, 0.3, 0.8, 0.36]),
        ],
        items=[dict(id="IT-A-0", title="封面", text="封面：劳动合同书", page=0, sids=["S-A-0"], key=True, status="pending")],
    )
    d2 = _make_doc(
        "E02",
        "岗位调整通知书",
        ["通知封面", "调整后薪酬标准为 6000 元/月，次月起执行。"],
        [["SRC_B", 0], ["SRC_B", 1]],
        spans=[
            dict(id="S-B-0", page=0, text="通知封面", box=[0.1, 0.1, 0.5, 0.15]),
            dict(id="S-B-1", page=1, text="调整后薪酬标准为 6000 元/月，次月起执行。", box=[0.1, 0.4, 0.8, 0.46]),
        ],
        items=[dict(id="IT-B-0", title="封面", text="通知封面", page=0, sids=["S-B-0"], key=True, status="pending")],
    )
    case = dict(id="c1", name="测试案", version=1, docs=[d1, d2], sources=[], records=[], confirmations=[])
    hits = cross_audit._audit_salary_delta(case)
    assert len(hits) == 1
    h = hits[0]
    assert h["rule_id"] == "salary_standard_delta"
    assert "E01" not in h["text"] and "E02" not in h["text"], h["text"]
    assert "《劳动合同》" in h["text"] and "《岗位调整通知书》" in h["text"]
    assert len(h["targets"]) == 2
    assert all(tg["page"] == 1 for tg in h["targets"]), h["targets"]
    assert [tg["src"] for tg in h["targets"]] == [["SRC_A", 1], ["SRC_B", 1]]
    assert all(tg["precision"] == "span" and tg["sids"] for tg in h["targets"])


def test_duplicate_title_does_not_trigger_false_exclusion():
    """GPT 高风险#5：材料标题含「重复」字样，绝不能触发疑似重复自动排除。"""
    d1 = _make_doc("E01", "重复提交说明", ["税前基本工资 12000 元/月"], [["SA", 0]])
    d2 = _make_doc("E02", "岗位调整通知书", ["薪酬标准为 6000 元/月"], [["SB", 0]])
    fake_audits = [
        dict(
            rule_id="salary_standard_delta",
            topic="薪资标准差异待核 · 重复提交说明",
            text="两份材料薪资不同",
            targets=[dict(doc="E01", page=0), dict(doc="E02", page=0)],
        )
    ]
    case = dict(id="c2", name="测试案", version=1, docs=[d1, d2], sources=[], records=[], confirmations=[])
    dup_map = deliverables._detect_duplicate_exclusions(case, _audits=fake_audits)
    assert dup_map == {}, dup_map


def test_audit_v2_fingerprint_decoupled_from_rename_and_v1_compat():
    """GPT 高风险#6：v2 指纹与改名脱耦、改原文必 stale；存量 v1 处置平滑兼容且已撤销不复活。"""
    d1 = _make_doc(
        "E01",
        "劳动合同",
        ["税前基本工资 12000 元/月"],
        [["SRC_1", 0]],
        spans=[dict(id="S1", page=0, text="税前基本工资 12000 元/月", box=[0.1, 0.2, 0.8, 0.25])],
    )
    d2 = _make_doc(
        "E02",
        "岗位调整通知书",
        ["薪酬标准为 6000 元/月"],
        [["SRC_2", 0]],
        spans=[dict(id="S2", page=0, text="薪酬标准为 6000 元/月", box=[0.1, 0.2, 0.8, 0.25])],
    )
    case = dict(
        id="c3",
        name="测试案",
        version=1,
        docs=[d1, d2],
        sources=[dict(id="SRC_1", sha="aaa111"), dict(id="SRC_2", sha="bbb222")],
        records=[],
        confirmations=[],
    )
    audits = deliverables.reconcile_audit_checks(case)
    sal = next(a for a in audits if a["rule_id"] == "salary_standard_delta")

    # 1) 写入 v2 处置
    deliverables.apply_audit_disposition(
        case,
        dict(audit_id=sal["id"], action="verified", reason="已核工资流水确认", fingerprint=sal["fingerprint"]),
    )
    assert case["audit_dispositions"][sal["id"]]["fp_version"] == 2

    # 2) 普通重命名材料：不误报 stale
    d1["title"] = "2023年签字版劳动合同"
    after_rename = next(a for a in deliverables.reconcile_audit_checks(case) if a["rule_id"] == "salary_standard_delta")
    assert after_rename["state"] == "verified" and not after_rename["stale"]

    # 3) 修改底层薪资原文：立即触发 stale
    d2["text"][0] = "薪酬标准为 5500 元/月"
    d2["spans"][0]["text"] = "薪酬标准为 5500 元/月"
    after_ocr = next(a for a in deliverables.reconcile_audit_checks(case) if a["rule_id"] == "salary_standard_delta")
    assert after_ocr["state"] == "stale" and after_ocr["stale"]

    # 4) 存量 v1 记录兼容（精确命中 v1 指纹时不误报 stale；已撤销时绝不复活）
    d2["text"][0] = "薪酬标准为 6000 元/月"
    d2["spans"][0]["text"] = "薪酬标准为 6000 元/月"
    raw_sal = cross_audit._audit_salary_delta(case)[0]
    docs_by_id = {d["id"]: d for d in case["docs"]}
    src_by_id = {s["id"]: s for s in case["sources"]}
    aid, old_sha1, fp_v2, fp_v1 = deliverables._audit_id_and_fingerprint(case, raw_sal, docs_by_id, src_by_id)
    case["audit_dispositions"] = {
        aid: dict(audit_id=aid, status="verified", reason="历史已核", fingerprint=fp_v1, at="2026-01-01")
    }
    v1_ok = next(a for a in deliverables.reconcile_audit_checks(case) if a["rule_id"] == "salary_standard_delta")
    assert v1_ok["state"] == "verified" and not v1_ok["stale"]

    # 撤销新键时，旧 sha1 键绝不复活
    case["audit_dispositions"][old_sha1] = dict(audit_id=old_sha1, status="verified", reason="更老记录", fingerprint=fp_v1)
    case["audit_dispositions"][aid]["status"] = "reverted"
    after_rev = next(a for a in deliverables.reconcile_audit_checks(case) if a["rule_id"] == "salary_standard_delta")
    assert after_rev["state"] == "pending"


def test_rebind_custom_gaps_and_full_conflict_targets_across_merge_split():
    """合并/拆分/改名后 custom_gaps 与 linked_docs 自动跟随物理页；5条金额冲突不截断 targets。"""
    d1 = _make_doc(
        "E01",
        "第一份材料",
        ["合同封面"],
        [["F1", 0]],
        spans=[dict(id="SP1", page=0, text="合同封面", box=[0.1, 0.1, 0.5, 0.2])],
    )
    d2 = _make_doc(
        "E02",
        "第二份材料",
        ["工资条款页"],
        [["F2", 0]],
        spans=[dict(id="SP2", page=0, text="工资条款页", box=[0.1, 0.2, 0.6, 0.3])],
    )
    case = dict(
        id="c4",
        name="测试案",
        version=1,
        docs=[d1, d2],
        sources=[dict(id="F1", sha="111"), dict(id="F2", sha="222")],
        records=[],
        confirmations=[],
        gap_checks={"Q-CUSTOM-1": dict(status="received", done=False, linked_docs=["E02"])},
        custom_gaps=[
            dict(
                key="Q-CUSTOM-1",
                question="请核实工资条款",
                targets=[dict(doc="E02", title="第二份材料", page=0, item="", sids=["SP2"], src=["F2", 0])],
            )
        ],
    )
    # 合并 E01 + E02
    reading.organize(case, d1, dict(op="merge", other="E02", title="合并完整合同"))
    tg = case["custom_gaps"][0]["targets"][0]
    assert tg["doc"] == "E01" and tg["page"] == 1 and tg["title"] == "合并完整合同" and tg["src"] == ["F2", 0]
    assert case["gap_checks"]["Q-CUSTOM-1"]["linked_docs"] == ["E01"]

    # 拆回两份
    reading.organize(case, d1, dict(op="split", at=1, title="拆出条款页"))
    tg2 = case["custom_gaps"][0]["targets"][0]
    assert tg2["doc"] != "E01" and tg2["page"] == 0 and tg2["title"] == "拆出条款页" and tg2["src"] == ["F2", 0]

    # 5 条金额冲突不截断 targets，且正文无裸 E\d+
    recs = [
        dict(d=f"E0{i}", doc_title=f"凭证{i}", page=0, item="", sids=[f"SX{i}"], regions=[], amt=1000 * i, nature="实发")
        for i in range(1, 6)
    ]
    cfs = case_facts.detect_conflicts([dict(id="F01", title="工资结算", recs=recs)])
    assert len(cfs) == 1
    assert len(cfs[0]["targets"]) == 5
    assert not re.search(r"\bE0\d\b", cfs[0]["text"]), cfs[0]["text"]


def test_ledger_sid_miss_does_not_flip_sign():
    """GPT 高风险#3：SID 失配时不跨页拼接整份材料，防止他页「退款」字样把入账反转为负数。"""
    d = _make_doc(
        "E01",
        "银行流水合集",
        ["2024-05-01 转入货款 1000 元", "附注：另案退款说明，与本笔无关"],
        [["FB", 0], ["FB", 1]],
        spans=[dict(id="S_LIVE", page=0, text="2024-05-01 转入货款 1000 元", box=[0.1, 0.1, 0.8, 0.2])],
        profile="bank",
    )
    meta_miss = ledger._extract_span_meta(d, ["S_DELETED"], page=0)
    assert meta_miss["span_missing"] is True
    assert "退款" not in meta_miss["text"]
    assert ledger._infer_direction("货款入账", "收款", meta_miss["text"], 1000) == "in"


def test_coverage_swapped_blank_pages_and_decisions_cleared_ocr():
    """GPT 高风险#2 & #4：两张空白页换序后绝不串核销；裁决绑定的 OCR 清空后立即 stale。"""
    d = _make_doc(
        "E06",
        "扫描件",
        ["", ""],
        [["FA", 0], ["FB", 0]],
        spans=[],
    )
    d["page_records"] = [dict(page=0, status="blank"), dict(page=1, status="blank")]
    case = dict(id="c5", name="测试案", version=1, docs=[d], sources=[], records=[], confirmations=[])
    st = coverage.load_actions(None)
    coverage.apply_coverage_action(case, dict(key="PAGE-E06-0", action="confirm_irrelevant", reason="封面空白"), actions_state=st)

    # 交换物理页 FA 与 FB
    d["refs"] = [["FB", 0], ["FA", 0]]
    led = coverage.build_coverage_ledger(case, actions_state=st)
    exc_by_key = {x["key"]: x for x in led["exceptions"]}
    res_by_key = {x["key"]: x for x in led["resolved"]}
    # 原 PAGE-E06-0 现指向 FB，绝不能保持 resolved，必须 stale 重开
    assert "PAGE-E06-0" in exc_by_key and exc_by_key["PAGE-E06-0"]["stale"] is True
    # 原 FA 移到 PAGE-E06-1，凭借物理 src + content_rev 保持已排除
    assert "PAGE-E06-1" in res_by_key

    # Decisions OCR 清空必须 stale
    d_amt = _make_doc(
        "E01",
        "合同",
        ["价款 10000 元", "价款 20000 元"],
        [["FC", 0], ["FC", 1]],
        spans=[
            dict(id="S_C1", page=0, text="价款 10000 元", box=[0.1, 0.1, 0.5, 0.2]),
            dict(id="S_C2", page=1, text="价款 20000 元", box=[0.1, 0.1, 0.5, 0.2]),
        ],
    )
    f = dict(
        id="F01",
        title="合同价款",
        recs=[
            dict(d="E01", doc_title="合同", page=0, item="", sids=["S_C1"], regions=[], q="价款 10000 元", amt=10000),
            dict(d="E01", doc_title="合同", page=1, item="", sids=["S_C2"], regions=[], q="价款 20000 元", amt=20000),
        ],
    )
    c_dec = dict(
        id="c6",
        name="测试案",
        version=1,
        docs=[d_amt],
        case_facts=dict(facts=[f], conflicts=case_facts.detect_conflicts([f])),
        decisions={},
        changes=[],
    )
    t0 = decisions.build_decision_targets(c_dec)[0]
    decisions.apply_decision(
        c_dec,
        dict(target_key=t0["target_key"], op="adopt", chosen_option_sig=t0["options"][0]["sig"], note="采信第一条", fingerprint=t0["fingerprint"]),
    )
    # 清空 OCR 行文字，旧引语 q 仍在
    d_amt["spans"][0]["text"] = ""
    rec_after = decisions.reconcile(c_dec)
    assert rec_after["targets"][0]["decision"]["stale"] is True


def test_resolve_reorg_review_rejects_missing_target_and_disambiguation():
    """GPT 高风险#7：目标丢失时不假成功；同名材料输出可读消歧后缀且无 E 编号。"""
    d1 = _make_doc("E01", "银行流水", ["页1", "页2"], [["S1", 0], ["S1", 1]])
    d2 = _make_doc("E02", "银行流水", ["页1"], [["S2", 0]])
    idx = doc_refs.build_index(dict(docs=[d1, d2]))
    l1, l2 = idx.doc_label(d1), idx.doc_label(d2)
    assert l1 != l2 and "E01" not in l1 and "E02" not in l2

    case = dict(
        id="c7",
        name="测试案",
        version=1,
        docs=[d1],
        confirmations=[],
        reorg_manual_review=[
            dict(
                review_id="REV-1",
                status="unmatched",
                op_type="item_edit",
                doc="E99",
                page=3,
                item_id="MISSING",
                old_title="原摘录",
                old_value="原内容",
                source_anchor=dict(source_instance="GONE", source_page=9, sids=[]),
                resolved=False,
            )
        ],
    )
    failed = False
    try:
        reading.apply(case, dict(op="resolve_reorg_review", review_id="REV-1", action="restore_as_manual"), {}, None)
    except ValueError:
        failed = True
    assert failed, "目标无法定位时不应静默标记 resolved"
    assert case["reorg_manual_review"][0]["resolved"] is False


if __name__ == "__main__":
    test_cross_audit_exact_page_anchor_and_no_ecodes()
    test_duplicate_title_does_not_trigger_false_exclusion()
    test_audit_v2_fingerprint_decoupled_from_rename_and_v1_compat()
    test_rebind_custom_gaps_and_full_conflict_targets_across_merge_split()
    test_ledger_sid_miss_does_not_flip_sign()
    test_coverage_swapped_blank_pages_and_decisions_cleared_ocr()
    test_resolve_reorg_review_rejects_missing_target_and_disambiguation()
    print("PASS 物理源页锚点、去内部E编号、v2解耦指纹与防误判全量回归测试通过")
