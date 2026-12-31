"""争点与待核优化综合合成回归测试（覆盖 P0-1、P0-2、P0-3 与 P1-4）：
1. P0-1: 规则型跨材料提醒分类（企业名称相符/入账核对归核对提示而非冲突）、稳定指纹、
   可持久/有理由/可撤销的「已核相符/已核说明」「转补证」「保留分歧」「暂不处理」、
   与 case.decisions 隔离、原文变更自动重开、转补证不重复造题/不覆写手编问题与历史/不升级采信、
   内部说明严禁泄漏到 external / client_checklist 快照与导出；
2. P0-2: 反证列「已核查，有限定」（必填内部说明、持久化、原文变更失效、可撤销、不泄漏对外稿）、
   已核原文单方陈述与真正未处理数区分、严禁单方陈述升级采信；
3. P0-3: 日期冲突按事件角色（就诊/检查/报告/打印/文书落款）区分，跨角色不同日不误判，
   同角色不同日及语义不明继续提示并保留原文与既有裁决轨迹；
4. P1-4: 劳动/工伤类默认展示入账、付款方证据及计薪期（非净实付/非默认合同分配，保留买卖场景），
   已确认且有原文定位的摘录不重复列为 unexplained_material 遗漏，原文分歧支持已核原图与关联争点，
   以及跨材料身份/证件差异导出提醒。
"""

import sys as _sys
from pathlib import Path as _Path

_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
import io
import json
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document

import app
from folio.classic import pack as pack_mod
from folio.deliverables import deliverables, drafts
from folio.facts import case_facts, decisions
from folio.trust import coverage, ledger, snapshot


def _docx_text(raw_bytes):
    doc = Document(io.BytesIO(raw_bytes))
    parts = [p.text for p in doc.paragraphs]
    for tbl in doc.tables:
        for row in tbl.rows:
            parts.extend(c.text for c in row.cells)
    return "\n".join(parts)


def _mk_doc(eid, title, cat, prof, spans, *, items=None, refs=None):
    return dict(
        id=eid,
        title=title,
        filename=f"{eid}.pdf",
        category=cat,
        kind="其他",
        profile=prof,
        ignored=False,
        pages=1,
        page=0,
        checked=False,
        doubtful=False,
        refs=refs or [[f"SRC-{eid}", 0]],
        page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": len(spans)}],
        spans=spans,
        text=["\n".join(s["text"] for s in spans)],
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


def _make_rule_audit_case():
    """构造同时包含：企业名称相符（核对提示）、入账核对（核对提示）、薪资标准差异待核（规则冲突）、证件号 OCR 异常的合成案卷。"""
    cid = uuid.uuid4().hex
    e01 = _mk_doc(
        "E01",
        "工商登记信息",
        "主体材料",
        "business",
        [dict(id="E01-S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="企业名称：华星建设有限公司", score=0.99)],
        items=[
            dict(
                id="I-BIZ",
                code="company",
                title="企业名称",
                text="华星建设有限公司",
                page=0,
                sid="E01-S1",
                sids=["E01-S1"],
                box=[0.1, 0.1, 0.7, 0.03],
                regions=[[0.1, 0.1, 0.7, 0.03]],
                status="confirmed",
                key=True,
                values={"company": "华星建设有限公司"},
            )
        ],
    )
    e02 = _mk_doc(
        "E02",
        "银行流水1月",
        "收付款记录",
        "bank",
        [
            dict(id="E02-S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="对方户名：华星建设有限公司工资专户", score=0.98),
            dict(id="E02-S2", page=0, box=[0.1, 0.16, 0.7, 0.03], text="2025-01-15 入账 8000.00 元 摘要：2024年12月工资", score=0.98),
        ],
        items=[
            dict(
                id="I-CP1",
                code="counterparty",
                title="对方户名",
                text="华星建设有限公司工资专户",
                page=0,
                sid="E02-S1",
                sids=["E02-S1"],
                box=[0.1, 0.1, 0.7, 0.03],
                regions=[[0.1, 0.1, 0.7, 0.03]],
                status="confirmed",
                key=True,
                values={"counterparty": "华星建设有限公司工资专户"},
            ),
            dict(
                id="I-TX1",
                code="transaction:1",
                title="入账记录",
                text="2025-01-15 入账 8000.00 元 2024年12月工资",
                page=0,
                sid="E02-S2",
                sids=["E02-S2"],
                box=[0.1, 0.16, 0.7, 0.03],
                regions=[[0.1, 0.16, 0.7, 0.03]],
                status="confirmed",
                key=True,
                values={"holder": "赵某", "date": "2025-01-15", "time": "09:30", "amount": "8000.00", "direction": "入账"},
            ),
        ],
    )
    e03 = _mk_doc(
        "E03",
        "银行流水2月",
        "收付款记录",
        "bank",
        [
            dict(id="E03-S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="2025-02-15 入账 8000.00 元 摘要：2025年1月工资", score=0.98),
        ],
        items=[
            dict(
                id="I-TX2",
                code="transaction:1",
                title="入账记录",
                text="2025-02-15 入账 8000.00 元 2025年1月工资",
                page=0,
                sid="E03-S1",
                sids=["E03-S1"],
                box=[0.1, 0.1, 0.7, 0.03],
                regions=[[0.1, 0.1, 0.7, 0.03]],
                status="confirmed",
                key=True,
                values={"holder": "赵某", "date": "2025-02-15", "time": "10:00", "amount": "8000.00", "direction": "入账"},
            ),
        ],
    )
    e04 = _mk_doc(
        "E04",
        "劳动合同",
        "合同协议",
        None,
        [
            dict(id="E04-S1", page=0, box=[0.1, 0.1, 0.8, 0.03], text="基本工资为 10000 元/月，身份证号：110101199001011237", score=0.98),
        ],
        items=[
            dict(
                id="I-SAL1",
                title="基本工资约定",
                text="基本工资为 10000 元/月",
                page=0,
                sid="E04-S1",
                sids=["E04-S1"],
                box=[0.1, 0.1, 0.8, 0.03],
                regions=[[0.1, 0.1, 0.8, 0.03]],
                status="pending",
                key=True,
            ),
        ],
    )
    e05 = _mk_doc(
        "E05",
        "岗位调整通知书",
        "履行交付",
        None,
        [
            dict(id="E05-S1", page=0, box=[0.1, 0.1, 0.8, 0.03], text="岗位调整通知书：自次月起岗位工资调整为 6000 元/月，身份证号：110101199001011239", score=0.96),
        ],
        items=[
            dict(
                id="I-SAL2",
                title="调岗薪资通知",
                text="自次月起岗位工资调整为 6000 元/月",
                page=0,
                sid="E05-S1",
                sids=["E05-S1"],
                box=[0.1, 0.1, 0.8, 0.03],
                regions=[[0.1, 0.1, 0.8, 0.03]],
                status="pending",
                key=True,
            ),
        ],
    )
    docs = [e01, e02, e03, e04, e05]
    return dict(
        id=cid,
        name="规则提醒闭环合成测试",
        pack=pack_mod.DEFAULT,
        demo=False,
        cause="劳动争议",
        cause_subtype="工伤待遇争议",
        party_role="劳动者",
        cause_confirmed=True,
        brief="劳动工伤合成测试。",
        version=1,
        created="12-31 11:00",
        docs=docs,
        sources=[
            dict(id=f"SRC-{d['id']}", filename=d["filename"], pages=1, sha=f"{i:064x}", page_records=d["page_records"])
            for i, d in enumerate(docs, 1)
        ],
        records=[],
        confirmations=[],
        custom_facts=[],
        exports={},
        history=[],
    )


def test_p0_1_rule_audit_dispositions_lifecycle_and_isolation():
    c = _make_rule_audit_case()
    ib0 = deliverables.build_internal_brief(c)
    by_topic = {x["topic"]: x for x in ib0["conflicts"]}

    # 1) 「企业名称相符」与「入账核对」必须归类为核对提示（notice），不算冲突、不自动塞进客户补证清单
    assert "企业名称相符" in by_topic and by_topic["企业名称相符"]["audit_kind"] == "notice"
    assert by_topic["企业名称相符"]["is_conflict"] is False
    assert "入账核对" in by_topic and by_topic["入账核对"]["audit_kind"] == "notice"
    assert by_topic["入账核对"]["is_conflict"] is False
    # 薪资标准差异待核为真实规则提醒（is_conflict=True）
    sal_item = by_topic["薪资标准差异待核"]
    assert sal_item["is_conflict"] is True
    assert sal_item["id"].startswith("AUD-") and len(sal_item["fingerprint"]) == 16
    assert not any("企业名称相符" in q["question"] for q in ib0["client_questions"])
    assert not any("入账核对" in q["question"] for q in ib0["client_questions"])

    # 2) 已核相符/说明（必须填理由），退出未处理数，且与 case["decisions"] 隔离
    try:
        deliverables.apply_deliverable_op(c, dict(op="audit_dispose", audit_id=sal_item["id"], action="verified", reason=""))
        raise AssertionError("缺少理由必须拦截")
    except ValueError:
        pass

    before_pending = ib0["summary"]["conflicts_pending"]
    deliverables.apply_deliverable_op(
        c,
        dict(
            op="audit_dispose",
            audit_id=sal_item["id"],
            action="verified",
            reason="内部说明：已核合同与调岗通知，确认以合同标准为主张口径",
        ),
    )
    assert not (c.get("decisions") or {}), "规则提醒处置不得混入全案 decisions"
    assert len(c.get("audit_changes") or []) == 1
    ib1 = deliverables.build_internal_brief(c)
    assert ib1["summary"]["conflicts_pending"] == before_pending - 1
    sal_after = next(x for x in ib1["conflicts"] if x["id"] == sal_item["id"])
    assert sal_after["state"] == "verified"

    # 内部说明绝不泄漏到 external 或 client_checklist 快照与 Word 导出
    ext_snap = snapshot.resolve_case_snapshot(c, audience="external")
    cli_snap = snapshot.resolve_case_snapshot(c, audience="client_checklist")
    assert "内部说明：已核合同与调岗通知" not in json.dumps(ext_snap, ensure_ascii=False)
    assert "内部说明：已核合同与调岗通知" not in json.dumps(cli_snap, ensure_ascii=False)
    ev_txt = _docx_text(deliverables.export_evidence_docx(c))
    cli_txt = _docx_text(deliverables.export_client_checklist_docx(c))
    assert "内部说明：已核合同与调岗通知" not in ev_txt
    assert "内部说明：已核合同与调岗通知" not in cli_txt
    ib_txt = _docx_text(deliverables.export_internal_docx(c))
    assert "已核相符/说明" in ib_txt and "内部说明：已核合同与调岗通知" in ib_txt

    # 3) 撤销 -> 回到待处理，且不可变历史保留
    deliverables.apply_deliverable_op(c, dict(op="audit_dispose", audit_id=sal_item["id"], action="revert"))
    ib_rev = deliverables.build_internal_brief(c)
    assert ib_rev["summary"]["conflicts_pending"] == before_pending

    # 4) 先手动改写该冲突对应的补证问句，再执行「转补证」：
    #    不得重复造问题、不得覆盖已手编问题及历史，且补证未完成绝不升级为事实采信
    q_sal = next(q for q in ib_rev["client_questions"] if "薪资" in q["question"] or "薪酬" in q["question"])
    hand_edited_q = "【手编问句】请确认2025年实发工资并补充近12个月银行流水。"
    deliverables.apply_deliverable_op(c, dict(op="gap_check", key=q_sal["key"], question=hand_edited_q, status="received"))
    q_count_before = len(deliverables.build_internal_brief(c)["client_questions"])

    deliverables.apply_deliverable_op(
        c,
        dict(
            op="audit_dispose",
            audit_id=sal_item["id"],
            action="to_gap",
            reason="内部说明：转委托人核实实际发薪流水",
            question="程序试图覆盖的新问句",
        ),
    )
    ib_gap = deliverables.build_internal_brief(c)
    assert len(ib_gap["client_questions"]) == q_count_before, "转补证不得重复造问题"
    q_sal_after = next(q for q in ib_gap["client_questions"] if q["key"] == q_sal["key"])
    assert q_sal_after["question"] == hand_edited_q, "转补证绝不得覆盖已手编问句"
    assert q_sal_after["status"] == "received", "转补证绝不得覆盖已有补证流转历史"
    sal_gap = next(x for x in ib_gap["conflicts"] if x["id"] == sal_item["id"])
    assert sal_gap["state"] == "to_gap"
    assert ib_gap["summary"]["questions_received"] >= 1
    assert not (c.get("decisions") or {}), "补证未完成绝不得升级为事实采信"

    # 5) 保留分歧 & 暂不处理
    deliverables.apply_deliverable_op(
        c,
        dict(op="audit_dispose", audit_id=sal_item["id"], action="keep_divergence", reason="内部留存：双方薪资口径分歧待庭审对质"),
    )
    ib_kd = deliverables.build_internal_brief(c)
    assert next(x for x in ib_kd["conflicts"] if x["id"] == sal_item["id"])["state"] == "keep_divergence"
    assert "保留分歧" in _docx_text(deliverables.export_internal_docx(c))

    deliverables.apply_deliverable_op(
        c,
        dict(op="audit_dispose", audit_id=sal_item["id"], action="defer", reason="暂待客户回复后再定"),
    )
    ib_def = deliverables.build_internal_brief(c)
    assert next(x for x in ib_def["conflicts"] if x["id"] == sal_item["id"])["state"] == "deferred"
    assert ib_def["summary"]["conflicts_pending"] == before_pending, "暂不处理不得从待核数隐藏"

    # 6) 标记已核后修改底层 OCR 原文 -> 指纹变化自动重开（stale），重新进入未处理数
    deliverables.apply_deliverable_op(
        c,
        dict(op="audit_dispose", audit_id=sal_item["id"], action="verified", reason="已核工资条款"),
    )
    assert deliverables.build_internal_brief(c)["summary"]["conflicts_pending"] == before_pending - 1
    e05 = next(d for d in c["docs"] if d["id"] == "E05")
    e05["spans"][0]["text"] = "岗位调整通知书：自次月起岗位工资调整为 5500 元/月，身份证号：110101199001011239"
    e05["text"] = [e05["spans"][0]["text"]]
    ib_stale = deliverables.build_internal_brief(c)
    sal_stale = next(x for x in ib_stale["conflicts"] if x["id"] == sal_item["id"])
    assert sal_stale["stale"] is True and sal_stale["state"] == "stale"
    assert ib_stale["summary"]["conflicts_pending"] == before_pending


def test_p0_2_counter_qualified_and_stmt_only_unhandled_separation():
    cid = uuid.uuid4().hex
    e01 = _mk_doc(
        "E01",
        "解除通知书",
        "履行交付",
        None,
        [dict(id="E01-S1", page=0, box=[0.1, 0.1, 0.8, 0.03], text="2025年2月10日公司向李某发出解除劳动合同通知书。", score=0.98)],
    )
    e02 = _mk_doc(
        "E02",
        "微信聊天记录",
        "沟通记录",
        "chat",
        [dict(id="E02-S1", page=0, box=[0.1, 0.1, 0.8, 0.03], text="李某自述：主管口头同意其当天外出办事。", score=0.97)],
    )
    c = dict(
        id=cid,
        name="反证有限定与单方陈述测试",
        pack=pack_mod.DEFAULT,
        demo=False,
        cause="劳动争议",
        cause_subtype="解除争议",
        party_role="劳动者",
        cause_confirmed=True,
        brief="",
        version=1,
        created="12-31 11:05",
        docs=[e01, e02],
        sources=[
            dict(id="SRC-E01", filename="E01.pdf", pages=1, sha="1" * 64, page_records=e01["page_records"]),
            dict(id="SRC-E02", filename="E02.pdf", pages=1, sha="2" * 64, page_records=e02["page_records"]),
        ],
        records=[],
        confirmations=[],
        custom_facts=[],
        exports={},
        history=[],
    )
    raw = dict(
        cause="劳动争议",
        facts=[
            dict(
                id="F01",
                t="notice",
                title="公司发出解除劳动合同通知书",
                state="occ",
                key=True,
                recs=[dict(d="E01", ln=1, s="2025-02-10", p="day")],
            ),
            dict(
                id="F02",
                t="comm",
                title="李某自述主管口头同意其外出办事",
                state="occ",
                key=True,
                recs=[dict(d="E02", ln=1, stmt=True)],
            ),
        ],
    )
    b, _ = case_facts.verify_and_ground(c, raw, engine="test")
    c["case_facts"] = b

    with TemporaryDirectory() as td:
        case_dir = Path(td)
        tbl0 = drafts.build_issue_table(c, case_dir=case_dir)
        f01_row = next(r for r in tbl0["rows"] if r.get("fact_id") == "F01")
        f02_row = next(r for r in tbl0["rows"] if r.get("fact_id") == "F02")
        assert tbl0["summary"]["unhandled_rows"] == 2
        assert tbl0["summary"]["stmt_only_verified_rows"] == 0

        # 1) 反证列「已核查，有限定」缺说明拦截，填说明后持久化且不泄漏对外稿
        try:
            coverage.apply_coverage_action(
                c, dict(op="counter_check", row_id=f01_row["row_id"], status="checked_qualified", note=""), case_dir=case_dir
            )
            raise AssertionError("有限定缺说明必须拦截")
        except ValueError:
            pass

        coverage.apply_coverage_action(
            c,
            dict(
                op="counter_check",
                row_id=f01_row["row_id"],
                status="checked_qualified",
                note="内部限定：该通知未附送达回执且未见通知工会记录",
            ),
            case_dir=case_dir,
        )
        tbl1 = drafts.build_issue_table(c, case_dir=case_dir)
        f01_q = next(r for r in tbl1["rows"] if r["row_id"] == f01_row["row_id"])
        assert f01_q["counter_checked_qualified"] is True
        assert f01_q["counter_check_label"] == "已核查，有限定"
        assert "未附送达回执" in f01_q["counter_qualification_note"]
        ext1 = snapshot.resolve_case_snapshot(c, audience="external", case_dir=case_dir)
        assert "内部限定：该通知未附送达回执" not in json.dumps(ext1, ensure_ascii=False)

        # 2) 原文变动 -> 「已核查，有限定」自动失效
        c_mod = copy.deepcopy(c)
        c_mod["docs"][0]["spans"][0]["text"] = "2025年2月12日公司向李某发出解除劳动合同通知书。"
        c_mod["docs"][0]["text"] = [c_mod["docs"][0]["spans"][0]["text"]]
        tbl_mod = drafts.build_issue_table(c_mod, case_dir=case_dir)
        f01_mod = next(r for r in tbl_mod["rows"] if r["row_id"] == f01_row["row_id"])
        assert f01_mod["counter_checked_qualified"] is False
        assert f01_mod["counter_check_stale"] is True

        # 3) 撤销「已核查，有限定」
        coverage.apply_coverage_action(
            c, dict(op="counter_check", row_id=f01_row["row_id"], status="unchecked"), case_dir=case_dir
        )
        tbl_u = drafts.build_issue_table(c, case_dir=case_dir)
        assert next(r for r in tbl_u["rows"] if r["row_id"] == f01_row["row_id"])["counter_checked_qualified"] is False

        # 4) 单方陈述 F02 标记「已核对原文」：
        #    - 仍保持 stmt_only，严禁升级为律师采信
        #    - stmt_only_verified_rows = 1，真正未处理数 unhandled_rows 从 2 降为 1
        coverage.apply_coverage_action(
            c, dict(op="row_verify", row_id=f02_row["row_id"], stage="source_verified"), case_dir=case_dir
        )
        tbl_sv = drafts.build_issue_table(c, case_dir=case_dir)
        f02_sv = next(r for r in tbl_sv["rows"] if r["row_id"] == f02_row["row_id"])
        assert f02_sv["fact_kind"] == "stmt_only"
        assert f02_sv["status"] == "stmt_only"
        assert f02_sv["source_verified"] is True
        assert f02_sv["lawyer_adopted"] is False
        assert tbl_sv["summary"]["stmt_only_verified_rows"] == 1
        assert tbl_sv["summary"]["unhandled_rows"] == 1

        try:
            coverage.apply_coverage_action(
                c, dict(op="row_verify", row_id=f02_row["row_id"], stage="adopted"), case_dir=case_dir
            )
            raise AssertionError("单方陈述严禁升级为律师采信")
        except ValueError:
            pass


def test_p0_3_date_conflict_event_roles_and_decision_trail():
    cid = uuid.uuid4().hex
    e01 = _mk_doc(
        "E01",
        "病情证明书",
        "医疗记录",
        "certificate",
        [
            dict(id="E01-S1", page=0, box=[0.1, 0.1, 0.8, 0.03], text="就诊日期：2025年3月1日，左踝扭伤。", score=0.98),
            dict(id="E01-S2", page=0, box=[0.1, 0.16, 0.8, 0.03], text="出具日期：2025年3月4日（医院盖章）", score=0.98),
        ],
    )
    e02 = _mk_doc(
        "E02",
        "DR检查报告",
        "医疗记录",
        "report",
        [
            dict(id="E02-S1", page=0, box=[0.1, 0.1, 0.8, 0.03], text="检查日期：2025年3月2日，左踝DR正侧位。", score=0.98),
            dict(id="E02-S2", page=0, box=[0.1, 0.16, 0.8, 0.03], text="报告日期：2025年3月3日，骨皮质连续。", score=0.98),
            dict(id="E02-S3", page=0, box=[0.1, 0.22, 0.8, 0.03], text="打印时间：2025年3月5日 14:20", score=0.98),
        ],
    )
    e03 = _mk_doc(
        "E03",
        "复诊病历",
        "医疗记录",
        None,
        [
            dict(id="E03-S1", page=0, box=[0.1, 0.1, 0.8, 0.03], text="就诊日期：2025年3月2日，患者主诉左踝疼痛。", score=0.98),
            dict(id="E03-S2", page=0, box=[0.1, 0.16, 0.8, 0.03], text="2025年3月6日记录，患者情况稳定。", score=0.98),
        ],
    )
    c = dict(
        id=cid,
        name="日期角色区分测试",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="",
        version=1,
        created="12-31 11:10",
        docs=[e01, e02, e03],
        sources=[
            dict(id=f"SRC-{d['id']}", filename=d["filename"], pages=1, sha=f"{i:064x}", page_records=d["page_records"])
            for i, d in enumerate([e01, e02, e03], 1)
        ],
        records=[],
        confirmations=[],
        custom_facts=[],
        exports={},
        history=[],
    )

    # A) 跨角色不同日（就诊 03-01 / 检查 03-02 / 报告 03-03 / 落款出具 03-04 / 打印 03-05）-> 绝不误判日期冲突
    raw_cross_role = dict(
        facts=[
            dict(
                id="F01",
                t="other",
                title="左踝就医及DR检查",
                state="occ",
                key=True,
                recs=[
                    dict(d="E01", ln=1, s="2025-03-01", p="day"),
                    dict(d="E02", ln=1, s="2025-03-02", p="day"),
                    dict(d="E02", ln=2, s="2025-03-03", p="day"),
                    dict(d="E01", ln=2, s="2025-03-04", p="day"),
                    dict(d="E02", ln=3, s="2025-03-05", p="day"),
                ],
            )
        ]
    )
    b_cross, _ = case_facts.verify_and_ground(c, raw_cross_role, engine="test")
    assert not any(x["kind"] == "date_conflict" for x in b_cross["conflicts"]), b_cross["conflicts"]

    # B) 同角色不同日（E01 就诊日期 03-01 vs E03 就诊日期 03-02）-> 必须继续提示并保留原文
    raw_same_role = dict(
        facts=[
            dict(
                id="F01",
                t="other",
                title="左踝就诊时间",
                state="occ",
                key=True,
                recs=[
                    dict(d="E01", ln=1, s="2025-03-01", p="day"),
                    dict(d="E03", ln=1, s="2025-03-02", p="day"),
                ],
            )
        ]
    )
    b_same, _ = case_facts.verify_and_ground(c, raw_same_role, engine="test")
    date_cfs = [x for x in b_same["conflicts"] if x["kind"] == "date_conflict"]
    assert len(date_cfs) == 1
    assert "就诊日期" in date_cfs[0]["text"]
    assert "左踝扭伤" in date_cfs[0]["text"] or any("左踝扭伤" in (t.get("q") or "") for t in date_cfs[0]["targets"])

    # 作出一条裁决后，若后续冲突消解，decisions 与 changes 历史轨迹仍完整保留
    c["case_facts"] = b_same
    dv0 = decisions.reconcile(c)
    dt0 = next(t for t in dv0["targets"] if t["kind"] == "date_conflict")
    decisions.apply_decision(
        c, dict(target_key=dt0["target_key"], op="adopt", chosen_option_sig=dt0["options"][0]["sig"], note="以病情证明书为准")
    )
    assert len(c["decisions"]) == 1 and len(c["changes"]) == 1
    # 当 E03 在新精读中被识别为同日（或跨角色）且原件页均仍被覆盖时，原裁决轨迹归入 resolved 且 decisions/changes 完整保留
    raw_resolved = dict(
        facts=[
            dict(
                id="F01",
                t="other",
                title="左踝就诊时间",
                state="occ",
                key=True,
                recs=[
                    dict(d="E01", ln=1, s="2025-03-01", p="day"),
                    dict(d="E03", ln=1, s="2025-03-02", p="day", date_role="print"),
                ],
            )
        ]
    )
    b_res, _ = case_facts.verify_and_ground(c, raw_resolved, engine="test")
    # 不可信的角色标签不能替代原文。只有改为真实打印行，冲突才消解。
    assert any(x["kind"] == "date_conflict" for x in b_res["conflicts"])
    e03["spans"][0]["text"] = "打印日期：2025年3月2日"
    b_res, _ = case_facts.verify_and_ground(c, raw_resolved, engine="test")
    assert not any(x["kind"] == "date_conflict" for x in b_res["conflicts"])
    c["case_facts"] = b_res
    dv1 = decisions.reconcile(c)
    assert len(c["decisions"]) == 1 and len(c["changes"]) == 1
    assert len(dv1["resolved"]) == 1

    # C) 语义不明（E03-S2 无明确角色词 "2025年3月6日记录" vs E01 就诊日期 2025-03-01）-> 必须继续提示
    raw_ambig = dict(
        facts=[
            dict(
                id="F01",
                t="other",
                title="左踝诊疗记录",
                state="occ",
                key=True,
                recs=[
                    dict(d="E01", ln=1, s="2025-03-01", p="day"),
                    dict(d="E03", ln=2, s="2025-03-06", p="day"),
                ],
            )
        ]
    )
    b_ambig, _ = case_facts.verify_and_ground(c, raw_ambig, engine="test")
    assert any(x["kind"] == "date_conflict" for x in b_ambig["conflicts"])


def test_p1_4_labor_income_display_and_coverage_dedup_and_id_reminder():
    # 1) 劳动/工伤类默认展示入账、付款方证据及计薪期，避免默认合同分配，同时保留买卖场景
    c_labor = _make_rule_audit_case()
    tbl_labor = drafts.build_issue_table(c_labor)
    assert tbl_labor["ledger_mode"] == "labor_income"
    tx_rows = [r for r in tbl_labor["rows"] if r.get("transaction_id")]
    assert len(tx_rows) >= 2
    assert all(r["status"] != "pending_allocation" for r in tx_rows)
    assert any("华星建设有限公司" in (r.get("counterparty") or "") or "华星建设有限公司" in r["proposition"] for r in tx_rows)
    assert any(r.get("pay_period") for r in tx_rows)

    # 买卖场景保持 sales_allocation
    c_sales = copy.deepcopy(c_labor)
    c_sales.update(cause="买卖合同纠纷", cause_subtype="货款追索", party_role="卖方代理", cause_confirmed=True)
    tbl_sales = drafts.build_issue_table(c_sales)
    assert tbl_sales["ledger_mode"] == "sales_allocation"

    # 2) 已确认且有原文定位的摘录不重复列为 unexplained_material 遗漏
    c_cov = copy.deepcopy(c_labor)
    raw_cf = dict(
        cause="劳动争议",
        facts=[
            dict(
                id="F01",
                t="agree",
                title="合同约定基本工资10000元",
                state="agr",
                key=True,
                recs=[dict(d="E04", ln=1, amt=10000)],
            )
        ],
    )
    b_cf, _ = case_facts.verify_and_ground(c_cov, raw_cf, engine="test")
    c_cov["case_facts"] = b_cf
    # E02-S2 已由 confirmed item I-TX1 定位，不应重复进入 unexplained_material
    cov = coverage.build_coverage_ledger(c_cov)
    unexp_keys = {x["key"] for x in cov["exceptions"] if x["kind"] == "unexplained_material"}
    assert "UNEXP-E02-E02-S2" not in unexp_keys

    # 3) 身份/证件号差异导出提醒出现在内部底稿摘要中（不泄漏到对外证据目录）
    ib = deliverables.build_internal_brief(c_labor)
    assert ib["summary"].get("identity_anomaly_count", 0) >= 1
    ib_docx_txt = _docx_text(deliverables.export_internal_docx(c_labor))
    assert "身份" in ib_docx_txt or "证件号" in ib_docx_txt


def test_http_api_audit_dispose_and_counter_qualified_and_export_staleness():
    c = _make_rule_audit_case()
    with TemporaryDirectory() as td:
        root = Path(td)
        cid = c["id"]
        for d in c["docs"]:
            (root / cid / d["id"]).mkdir(parents=True)
        cpath = root / cid / "case.json"
        cpath.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")

        saved_root = app.ROOT
        try:
            app.ROOT = root
            client = app.app.test_client()
            hdr = lambda ver: {"X-Case": "local", "X-Version": str(ver)}

            # 1) 初始导出内部底稿与证据目录
            r_int = client.get(f"/api/{cid}/deliverables/export/internal?v=1")
            r_ev = client.get(f"/api/{cid}/deliverables/export/evidence?v=1")
            assert r_int.status_code == 200 and r_ev.status_code == 200

            v0 = client.get(f"/api/{cid}").get_json()
            assert v0["deliverables"]["export_status"]["internal"]["is_stale"] is False
            sal = next(x for x in v0["deliverables"]["internal"]["audit_items"] if x["topic"] == "薪资标准差异待核")

            # 2) HTTP 处置规则提醒（已核相符/说明）-> 内部底稿标过期、未处理数下降、对外证据目录不受内部说明污染
            r_disp = client.post(
                f"/api/{cid}/deliverables",
                headers=hdr(v0["version"]),
                json=dict(
                    op="audit_dispose",
                    audit_id=sal["id"],
                    action="verified",
                    reason="HTTP内部核对说明：合同为准",
                    fingerprint=sal["fingerprint"],
                ),
            )
            assert r_disp.status_code == 200
            v1 = r_disp.get_json()
            assert v1["deliverables"]["export_status"]["internal"]["is_stale"] is True
            assert v1["deliverables"]["internal"]["summary"]["audit_verified"] == 1
            assert v1["deliverables"]["internal"]["summary"]["conflicts_pending"] == v0["deliverables"]["internal"]["summary"]["conflicts_pending"] - 1

            # 3) HTTP 争点表与反证列「已核查，有限定」
            tbl0 = client.get(f"/api/{cid}/issues").get_json()
            assert tbl0["ledger_mode"] == "labor_income"
            row0 = tbl0["rows"][0]
            r_cc = client.post(
                f"/api/{cid}/coverage",
                headers=hdr(v1["version"]),
                json=dict(op="counter_check", row_id=row0["row_id"], status="checked_qualified", note="HTTP内部限定：需核工资条"),
            )
            assert r_cc.status_code == 200
            tbl1 = client.get(f"/api/{cid}/issues").get_json()
            row1 = next(r for r in tbl1["rows"] if r["row_id"] == row0["row_id"])
            assert row1["counter_checked_qualified"] is True
            assert "需核工资条" in row1["counter_qualification_note"]
        finally:
            app.ROOT = saved_root


if __name__ == "__main__":
    test_p0_1_rule_audit_dispositions_lifecycle_and_isolation()
    test_p0_2_counter_qualified_and_stmt_only_unhandled_separation()
    test_p0_3_date_conflict_event_roles_and_decision_trail()
    test_p1_4_labor_income_display_and_coverage_dedup_and_id_reminder()
    test_http_api_audit_dispose_and_counter_qualified_and_export_staleness()
    print("PASS 争点与待核优化 P0-1/P0-2/P0-3/P1-4 综合回归测试全部通过")
