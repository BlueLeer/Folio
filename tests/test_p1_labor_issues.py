"""P1 回归测试：全案由通用争点底座（issues/issue_id 透传、人工改归、缺口四态、反证版本化、补证合并）
与声明式「劳动争议 · 劳动合同解除」专项模板。

全部在 TemporaryDirectory 隔离目录中使用合成夹具运行，绝不触碰真实案卷。
"""

import sys as _sys
from pathlib import Path as _Path

_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

import app
from folio.classic import pack as pack_mod
from folio.deliverables import deliverables, drafts
from folio.facts import case_facts
from folio.reading import reorganize
from folio.trust import coverage, scope_guard, snapshot


def _seed_labor_termination_case(root, cid):
    """构造隔离的合成劳动合同解除争议测试卷（含解除通知、制度节选、考勤统计、工作微信、调岗降薪与无关会议通知）。"""
    cdir = root / cid
    docs_spec = [
        (
            "E01",
            "解除劳动合同通知书.pdf",
            None,
            [
                "关于解除劳动合同的通知书",
                "因你方在2025年8月期间多次未经许可离岗，依据员工手册第12条现通知解除劳动合同。",
                "落款日期：2025年9月1日，退还多发工资主张金额3000元。",
            ],
        ),
        (
            "E02",
            "工作群聊天截图.PNG",
            "chat",
            [
                "中国电信",
                "上午9:25",
                "项目工作群（5人）",
                "8月2日 上午9:25",
                "经理要求去服务大厅取件并办理公章盖章手续",
                "已沟通，等待盖章，合同档案调取进度同步中",
            ],
        ),
        (
            "E03",
            "公积金贷款业务工作会通知.pdf",
            None,
            [
                "公积金贷款业务工作会通知",
                "请各经办人员于2025年8月2日上午参加公积金贷款业务工作会。",
            ],
        ),
        (
            "E04",
            "调岗及薪资调整通知.pdf",
            None,
            [
                "关于岗位调整及薪资变更的通知",
                "自2025年7月1日起调整工作岗位，月基本工资由8000元调整为5000元。",
                "员工书面回复：不同意单方调岗降薪，提出明确异议。",
            ],
        ),
        (
            "E05",
            "杂项封面页.pdf",
            None,
            [
                "档案封皮编号2025-X99仅作装订用途",
            ],
        ),
    ]

    sources = []
    docs = []
    for eid, fname, prof, lines in docs_spec:
        sdir = cdir / eid
        sdir.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (200, 400), (255, 255, 255)).save(sdir / "0.png")
        raw_b = f"synthetic-{eid}-{fname}".encode("utf-8")
        (sdir / ("source.png" if fname.lower().endswith(".png") else "source.pdf")).write_bytes(raw_b)
        sha = hashlib.sha256(raw_b).hexdigest()
        sources.append(dict(id=eid, filename=fname, pages=1, sha=sha))

        spans = []
        for idx, txt in enumerate(lines, 1):
            y = 0.08 + idx * 0.08
            spans.append(dict(id=f"{eid}-S{idx}", page=0, box=[0.10, round(y, 3), 0.72, 0.03], text=txt, score=1.0))

        items = []
        if prof == "chat":
            items.append(
                dict(
                    id=f"{eid}-I1",
                    code=f"msg:{eid}-S5",
                    title="左侧消息",
                    text=lines[4],
                    page=0,
                    status="pending",
                    key=True,
                    sid=f"{eid}-S5",
                    sids=[f"{eid}-S5"],
                    regions=[spans[4]["box"]],
                    values=dict(speaker="左侧", message=lines[4]),
                )
            )
        else:
            items.append(
                dict(
                    id=f"{eid}-I1",
                    title=Path(fname).stem,
                    text=lines[1] if len(lines) > 1 else lines[0],
                    page=0,
                    status="pending",
                    key=True,
                    sid=spans[1]["id"] if len(spans) > 1 else spans[0]["id"],
                    sids=[spans[1]["id"] if len(spans) > 1 else spans[0]["id"]],
                    regions=[spans[1]["box"] if len(spans) > 1 else spans[0]["box"]],
                )
            )

        docs.append(
            dict(
                id=eid,
                title=Path(fname).stem,
                filename=fname,
                kind="其他",
                category="其他材料",
                pages=1,
                profile=prof,
                profiles={f"{eid}/0": prof} if prof else {},
                refs=[[eid, 0]],
                spans=spans,
                text=["\n".join(lines)],
                items=items,
                warnings=[],
                marks=[],
                ocr_ok=[],
                checked=False,
                doubtful=False,
                page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": len(spans)}],
            )
        )

    case = dict(
        id=cid,
        name="合成劳动解除测试卷",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="劳动者代理，核查用人单位以未经许可离岗为由解除劳动合同的事实与程序缺口",
        created="12-31 10:00",
        version=1,
        exports={},
        sources=sources,
        docs=docs,
        records=[],
        confirmations=[],
        chat_claims=[],
    )
    (cdir / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
    return case


def test_p1_case_facts_issues_lifecycle_and_validation():
    """1. case_facts 全链路保留 issues 与 issue_id（全量/增量/redo/重绑/重整），非法归属回待分配且保留原文。"""
    cid = "a" * 32
    with TemporaryDirectory() as td:
        root = Path(td)
        c = _seed_labor_termination_case(root, cid)

        payload = dict(
            cause="劳动争议",
            issues=[
                dict(id="D01", title="解除理由与通知"),
                dict(id="D01", title="重复编号应去重"),
                dict(id="D02", title="工作履行与外出"),
            ],
            facts=[
                dict(id="F01", t="notice", state="occ", title="公司发出解除劳动合同通知", issue_id="D01", recs=[dict(d="E01", ln=2)]),
                dict(id="F02", t="comm", state="occ", title="经理要求取件盖章", issue_id="D99_INVALID", recs=[dict(d="E02", ln=5)]),
                dict(id="F03", t="notice", state="occ", title="错误行号待redo", issue_id="D02", recs=[dict(d="E03", ln=999)]),
            ],
        )
        bundle, rep = case_facts.verify_and_ground(c, payload)
        assert [x["id"] for x in bundle.get("issues") or []] == ["D01", "D02"], f"应保留并去重 issues: {bundle.get('issues')}"
        f01 = next(f for f in bundle["facts"] if f["id"] == "F01")
        f02 = next(f for f in bundle["facts"] if f["id"] == "F02")
        assert f01.get("issue_id") == "D01"
        # 无效引用 D99_INVALID 回退待分配（""），但保留有效原文记载与 invalid_issue_id 提示！
        assert f02.get("issue_id") == "" and f02.get("invalid_issue_id") == "D99_INVALID"
        assert "取件" in f02["recs"][0]["q"]
        assert any("D99_INVALID" in w for w in rep["warnings"])

        # redo 补修 F03 必须保留原 issue_id="D02"
        redo_tickets = rep["redo"]
        assert len(redo_tickets) == 1
        fixed_bundle, redo_rep = case_facts.merge_redo_patch(
            c,
            bundle,
            dict(fixes=[dict(redo_id=redo_tickets[0]["redo_id"], entry=dict(d="E03", ln=2))]),
            redo_tickets,
        )
        assert redo_rep["fixed"] == 1
        f03 = next(f for f in fixed_bundle["facts"] if f["id"] == "F03")
        assert f03.get("issue_id") == "D02"

        # 增量合并新增争点 D03 与事实 F04
        inc_bundle, inc_rep = case_facts.merge_incremental(
            c,
            fixed_bundle,
            dict(
                issues=[dict(id="D03", title="调岗降薪与异议")],
                new_facts=[dict(id="F04", t="notice", state="occ", title="公司通知调岗降薪", issue_id="D03", recs=[dict(d="E04", ln=2)])],
            ),
            allowed_docs={"E04"},
        )
        assert inc_rep["added_facts"] == 1
        assert [x["id"] for x in inc_bundle["issues"]] == ["D01", "D02", "D03"]
        f04 = next(f for f in inc_bundle["facts"] if f["title"] == "公司通知调岗降薪")
        assert f04.get("issue_id") == "D03"

        # 保存、重开、快照、重整后 issues 和 issue_id 全部保留，且 0 假已核
        c["case_facts"] = inc_bundle
        (root / cid / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        c_reorg, _ = reorganize.reorganize_case(root, cid, use_ai=False)
        assert [x["id"] for x in c_reorg["case_facts"]["issues"]] == ["D01", "D02", "D03"]
        assert next(f for f in c_reorg["case_facts"]["facts"] if f["id"] == "F01")["issue_id"] == "D01"

        tbl = drafts.build_issue_table(c_reorg, case_dir=root / c_reorg["id"])
        assert tbl["catalog_source"] == "model"
        assert tbl["summary"]["human_verified_rows"] == 0
        assert all(r["status_label"] != "已核" for r in tbl["rows"])
        f02_row = next(r for r in tbl["rows"] if r.get("fact_id") == "F02")
        assert f02_row["issue_id"] == "I-99" and f02_row.get("invalid_issue_id") == "D99_INVALID"


def test_p1_template_scope_labor_termination_gaps_and_na():
    """2. 案由模板范围严格控制：劳动争议不默认启用解除模板；显式选定解除争议后展示专项槽位、四态缺口、不适用与补证合并。"""
    cid = "b" * 32
    with TemporaryDirectory() as td:
        root = Path(td)
        c = _seed_labor_termination_case(root, cid)
        cdir = root / cid

        # A) 仅确认劳动争议、未选解除争议 → 保持通用目录 generic
        c.update(cause="劳动争议", party_role="劳动者", cause_confirmed=True)
        prof_plain = scope_guard.resolve_cause_profile(c)
        assert prof_plain["labor_termination_enabled"] is False
        assert prof_plain["sales_draft_allowed"] is False
        tbl_plain = drafts.build_issue_table(c, case_dir=cdir)
        assert tbl_plain["catalog_source"] == "generic"

        # B) 显式选择「解除争议」专项模板 → 启用 labor_termination 专项流程，默认收起财务对账，文书不支持给出明确说明
        c.update(cause_subtype="解除争议", issue_template="labor_termination")
        payload = dict(
            cause="劳动争议",
            facts=[
                dict(id="F01", t="notice", state="occ", title="公司以未经许可离岗发出解除通知", recs=[dict(d="E01", ln=2)]),
                dict(id="F02", t="comm", state="occ", title="经理要求去服务大厅取件并盖章", recs=[dict(d="E02", ln=5)]),
                dict(id="F03", t="notice", state="occ", title="单方调岗并降薪至5000元", recs=[dict(d="E04", ln=2)]),
            ],
        )
        bundle, _ = case_facts.verify_and_ground(c, payload)
        c["case_facts"] = bundle
        (cdir / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")

        tbl = drafts.build_issue_table(c, case_dir=cdir)
        assert tbl["catalog_source"] == "labor_termination"
        assert tbl["default_show_ledger"] is False, "劳动解除视图默认应收起款项对账"
        assert tbl["cause_profile"]["draft_supported"] is False
        assert "暂未开放" in tbl["cause_profile"]["draft_support_note"]

        issue_map = {g["issue_id"]: g for g in tbl["issues"]}
        assert {"L-01", "L-02", "L-03", "L-04", "L-05", "L-06"}.issubset(issue_map.keys())
        # L-02（规章制度）和 L-04（外出授权）未见材料 → 明确显示「未见材料」
        assert issue_map["L-02"]["gap_status"] == "missing" and issue_map["L-02"]["gap_label"] == "未见材料"
        assert issue_map["L-04"]["gap_status"] == "missing"
        # L-03（违纪/离岗核验）仅有工作聊天且 L-04 无授权 → 出现「有工作沟通，外出授权待补」专项缺口提示
        l03_cues = " ".join(issue_map["L-03"].get("workflow_cues") or [])
        assert "有工作沟通" in l03_cues and "外出授权待补" in l03_cues, issue_map["L-03"]

        # C) 槽位标记「不适用」并留理由
        coverage.apply_coverage_action(
            c,
            dict(op="issue_slot_na", issue_id="L-05", na=True, reason="本案不涉及调岗降薪争议"),
            case_dir=cdir,
        )
        tbl_na = drafts.build_issue_table(c, case_dir=cdir)
        l05 = next(g for g in tbl_na["issues"] if g["issue_id"] == "L-05")
        assert l05["not_applicable"] is True and l05["na_reason"] == "本案不涉及调岗降薪争议"
        assert l05["gap_status"] == "not_applicable"

        # D) 同一事项从两处来源加入补证：对客清单合并为 1 条，内部保留两处出处
        deliverables.apply_deliverable_op(
            c,
            dict(
                op="add_gap",
                matter_key="L-04",
                category="外出授权补证",
                question="请补充8月2日外出取件与盖章的审批或主管授权记录。",
                why="来源1：解除通知指控未经许可离岗",
                targets=[dict(doc="E01", title="解除劳动合同通知书", page=0)],
            ),
        )
        deliverables.apply_deliverable_op(
            c,
            dict(
                op="add_gap",
                matter_key="L-04",
                category="外出授权补证",
                question="请补充8月2日外出取件与盖章的审批或主管授权记录。",
                why="来源2：工作群聊天仅见取件要求，未见外出批准",
                targets=[dict(doc="E02", title="工作群聊天截图", page=0)],
            ),
        )
        cli = snapshot.resolve_case_snapshot(c, audience="client_checklist", case_dir=cdir)
        ib = deliverables.build_internal_brief(c)
        l04_cli_qs = [q for q in cli["questions"] if "外出取件" in q["question"]]
        assert len(l04_cli_qs) == 1, f"给委托人的同事项补证应合并为1条: {l04_cli_qs}"
        l04_ib_q = next(q for q in ib["client_questions"] if "外出取件" in q["question"])
        assert {t["doc"] for t in l04_ib_q["targets"]} == {"E01", "E02"}, "内部底稿应保留每一处来源"


def test_p1_manual_reassignment_persistence_cross_ref_and_counter_version():
    """3. 律师手动改归争点 + 跨争点引用不重复计数 + 跨重整持久化 + OCR 变动失效 + counter_checks 版本防重用。"""
    cid = "c" * 32
    with TemporaryDirectory() as td:
        root = Path(td)
        c = _seed_labor_termination_case(root, cid)
        c.update(cause="劳动争议", party_role="劳动者", cause_confirmed=True, cause_subtype="解除争议", issue_template="labor_termination")
        payload = dict(
            cause="劳动争议",
            facts=[
                dict(id="F01", t="comm", state="occ", title="经理要求去服务大厅取件", recs=[dict(d="E02", ln=5)]),
                dict(id="F02", t="notice", state="occ", title="解除通知载明退还工资主张3000元", recs=[dict(d="E01", ln=3)]),
                dict(id="F03", t="comm", state="occ", title="公积金贷款业务工作会通知", recs=[dict(d="E03", ln=2)]),
            ],
        )
        bundle, _ = case_facts.verify_and_ground(c, payload)
        c["case_facts"] = bundle
        cdir = root / cid
        (cdir / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")

        tbl0 = drafts.build_issue_table(c, case_dir=cdir)
        total0 = tbl0["summary"]["total_rows"]
        f01_row = next(r for r in tbl0["rows"] if r.get("fact_id") == "F01")
        # 律师把 F01 主归属改归到 L-04（外出授权），并引用到 L-03（违纪核验）
        coverage.apply_coverage_action(
            c,
            dict(op="reassign_issue", row_id=f01_row["row_id"], issue_id="L-04", ref_issue_ids=["L-03"]),
            case_dir=cdir,
        )
        tbl1 = drafts.build_issue_table(c, case_dir=cdir)
        assert tbl1["summary"]["total_rows"] == total0, "引用到其他争点不得重复计数"
        f01_1 = next(r for r in tbl1["rows"] if r.get("fact_id") == "F01")
        assert f01_1["issue_id"] == "L-04" and f01_1["manual_issue_override"] is True
        assert f01_1["ref_issue_ids"] == ["L-03"]
        l03_grp = next(g for g in tbl1["issues"] if g["issue_id"] == "L-03")
        assert any(r["row_id"] == f01_row["row_id"] for r in l03_grp.get("referenced_rows") or [])

        # 校验 F02 的金额口径为「主张金额」，并对无反证项的 F03 标记「已核查，暂未发现」
        f02_row = next(r for r in tbl1["rows"] if r.get("fact_id") == "F02")
        assert f02_row.get("amount_role") == "claimed", f"退还工资主张应标为主张金额: {f02_row}"
        f03_row = next(r for r in tbl1["rows"] if r.get("fact_id") == "F03")
        coverage.apply_coverage_action(c, dict(op="counter_check", row_id=f03_row["row_id"], status="checked_none"), case_dir=cdir)
        tbl_cc = drafts.build_issue_table(c, case_dir=cdir)
        assert next(r for r in tbl_cc["rows"] if r["row_id"] == f03_row["row_id"])["counter_checked_none"] is True

        # 重整后再打开：原文未变时律师人工改归必须保留！
        c_reorg, _ = reorganize.reorganize_case(root, cid, use_ai=False)
        tbl_reorg = drafts.build_issue_table(c_reorg, case_dir=root / c_reorg["id"])
        f01_r = next(r for r in tbl_reorg["rows"] if r.get("fact_id") == "F01")
        assert f01_r["issue_id"] == "L-04" and f01_r["manual_issue_override"] is True

        # 修改 E03 第2行 OCR 原文 → 仅该行反证核查失效回到「未核查」，防止行号重用误继承！
        e03_doc = next(d for d in c["docs"] if d["id"] == "E03")
        e03_doc["spans"][1]["text"] = "请各经办人员于2025年8月3日上午参加公积金贷款业务工作会。"
        tbl_ocr = drafts.build_issue_table(c, case_dir=cdir)
        f03_after = next(r for r in tbl_ocr["rows"] if r["row_id"] == f03_row["row_id"])
        assert f03_after["counter_checked_none"] is False and f03_after["counter_check_label"] == "未核查"

        # 撤销人工改归
        coverage.apply_coverage_action(c, dict(op="reassign_issue", row_id=f01_row["row_id"], action="revert"), case_dir=cdir)
        tbl_rev = drafts.build_issue_table(c, case_dir=cdir)
        f01_rev = next(r for r in tbl_rev["rows"] if r.get("fact_id") == "F01")
        assert f01_rev["manual_issue_override"] is False


def test_p1_noise_reduction_classification_benchmark():
    """4. 降噪验证：业务会议不靠“公积金”误入薪酬，取件/盖章归工作履行，无明确归属条目不硬塞核心类。"""
    generic_titles = dict(drafts.GENERIC_ISSUES)
    assert drafts._classify_fact_issue(dict(title="公积金贷款业务工作会通知", t="comm"), generic_titles) == "G-02"
    assert drafts._classify_fact_issue(dict(title="经理要求去服务大厅取件", t="comm"), generic_titles) == "G-02"
    assert drafts._classify_fact_issue(dict(title="已沟通，等待盖章", t="comm"), generic_titles) == "G-02"
    assert drafts._classify_fact_issue(dict(title="合同档案调取进度", t="comm"), generic_titles) == "G-02"
    # 真正涉及薪酬/公积金缴存的仍应入款项 G-03
    assert drafts._classify_fact_issue(dict(title="2025年7月工资及公积金缴存明细", t="pay"), generic_titles) == "G-03"
    # 无法归属的杂项不硬塞，留在 G-99
    assert drafts._classify_fact_issue(dict(title="档案封皮编号2025-X99仅作装订用途", t="other"), generic_titles) == "G-99"


if __name__ == "__main__":
    test_p1_case_facts_issues_lifecycle_and_validation()
    test_p1_template_scope_labor_termination_gaps_and_na()
    test_p1_manual_reassignment_persistence_cross_ref_and_counter_version()
    test_p1_noise_reduction_classification_benchmark()
    print("PASS P1 劳动争议专项争点体系与全案由通用底座回归测试全通过")
