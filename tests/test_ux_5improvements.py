"""回归测试：律师实测 5 项核心改进（降噪、委托人话术、自动分批上传、连续聊天合并、异构合同防误报）。"""

import io
import tempfile
from pathlib import Path
from PIL import Image

from folio.core import store
from folio.deliverables import deliverables, drafts
from folio.reading import cross_audit, organizer
from folio.web import create_app


def _make_png_bytes(color=(240, 240, 240)):
    buf = io.BytesIO()
    Image.new("RGB", (120, 80), color).save(buf, format="PNG")
    return buf.getvalue()


def test_multipage_roles_no_false_positive_on_contract():
    # 12 页劳动合同含通用页面 + 合同正文 + 1 页误判为通知正文 -> 不应误报多页异构材料
    contract_doc = {
        "id": "E10",
        "title": "劳动合同（共 12 页）",
        "pages": 12,
        "items": [{"id": f"c{i}", "page": i, "title": f"条款{i}", "text": "合同内容"} for i in range(12)],
        "page_roles": [
            {"page": 0, "role": "通用页面"},
            *[{"page": i, "role": "合同正文"} for i in range(1, 7)],
            {"page": 7, "role": "通用页面"},
            {"page": 8, "role": "通用页面"},
            {"page": 9, "role": "通知正文"},
            {"page": 10, "role": "合同正文"},
            {"page": 11, "role": "通用页面"},
        ],
    }
    mixed_doc = {
        "id": "E01",
        "title": "解除劳动合同通知",
        "pages": 3,
        "items": [
            {"id": "m0", "page": 0, "title": "解除通知", "text": "解除劳动合同通知"},
            {"id": "m1", "page": 1, "title": "快递底单", "text": "EMS 快递底单 1234567890"},
            {"id": "m2", "page": 2, "title": "缺勤统计表", "text": "脱岗缺勤情况统计表"},
        ],
        "page_roles": [
            {"page": 0, "role": "通知正文"},
            {"page": 1, "role": "快递底单", "tracking_no": "1234567890"},
            {"page": 2, "role": "明细统计表"},
        ],
    }
    res = cross_audit._audit_multipage_roles({"docs": [contract_doc, mixed_doc]})
    topics = [r["topic"] for r in res]
    assert topics == ["多页异构材料 · 解除劳动合同通知"], topics
    assert not any("E01" in t or "E10" in t for t in topics), topics
    e01_finding = next(r for r in res if r["topic"] == "多页异构材料 · 解除劳动合同通知")
    assert e01_finding["rule_id"] == "multipage_heterogeneous"
    assert "送达凭证与附表备注" in e01_finding["text"]


def test_issue_boilerplate_filter_and_labor_classification():
    assert drafts._is_boilerplate_issue_item("合同签订注意", "劳动合同签订注意事项")
    assert drafts._is_boilerplate_issue_item("合同附则", "第十四条 附则")
    assert drafts._is_boilerplate_issue_item("原文摘录", "短句")
    assert not drafts._is_boilerplate_issue_item("工资退还要求", "公司要求退还因脱岗缺勤发放的工资 15000 元。")

    generic_titles = {"G-01": "主体", "G-02": "履行", "G-03": "款项", "G-04": "异议", "G-99": "其他"}
    assert drafts._classify_fact_issue({"title": "解除依据 解除劳动合同关系"}, generic_titles) == "G-04"
    assert drafts._classify_fact_issue({"title": "加班工资标准 税前基本工资 10000 元"}, generic_titles) == "G-03"
    assert drafts._classify_fact_issue({"title": "脱岗缺勤情况 考勤打卡记录"}, generic_titles) == "G-02"


def test_client_checklist_plain_chinese_and_neutral_evidence_purpose():
    docs_by_id = {
        "E01": {"id": "E01", "title": "解除劳动合同通知", "pages": 3, "profile": None},
        "E72": {"id": "E72", "title": "劳动合同（共 12 页）", "pages": 12, "profile": None},
        "E83": {"id": "E83", "title": "岗位调整通知书", "pages": 1, "profile": None},
    }
    q_sal = deliverables._client_question_for_conflict(
        {
            "topic": "薪资标准差异待核",
            "text": "E72（合同约定）记载“税前基本工资10000元/月”，E83（单方通知）记载“薪酬标准为6000元/月”。请核实。",
            "targets": [{"doc": "E72", "page": 4}],
        },
        docs_by_id=docs_by_id,
    )
    assert "E72" not in q_sal and "E83" not in q_sal
    assert "《劳动合同（共 12 页）》" in q_sal and "《岗位调整通知书》" in q_sal
    assert "银行工资流水" in q_sal

    q_id = deliverables._client_question_for_conflict(
        {"topic": "证件号 OCR 异常待核 · E72", "text": "E72 身份证号栏识别异常", "targets": [{"doc": "E72", "page": 1}]},
        docs_by_id=docs_by_id,
    )
    assert "OCR" not in q_id and "E72" not in q_id and "《劳动合同（共 12 页）》" in q_id

    q_sync = deliverables._client_question_for_conflict(
        {
            "topic": "同期沟通记录线索 · E01",
            "text": "E01 涉及期间 2024-04-01 至 2024-06-26，卷内共有 12 份微信/短信截图正文时间标记落在该期间内。",
            "targets": [{"doc": "E01", "page": 0}],
        },
        docs_by_id=docs_by_id,
    )
    assert "E01" not in q_sync and "2024-04-01 至 2024-06-26" in q_sync and "12 份" in q_sync

    # 对外证据目录沟通记录不再自损证明力
    p_chat = deliverables._default_group_purpose("微信聊天记录（张某，共 4 页）", [{"profile": "chat", "pages": 4}], [])
    assert "单方陈述，待结合其他证据核实" not in p_chat
    assert p_chat.startswith("待律师核填")

    # 常规聊天陈述不自动灌入委托人补证清单
    fake_case = {
        "id": "c1",
        "name": "测试案",
        "version": 1,
        "docs": [
            {"id": "E01", "title": "解除劳动合同通知", "pages": 1, "items": [], "spans": [], "text": ["通知"], "refs": [], "category": "通知与函件"}
        ],
        "sources": [],
    }
    ib = deliverables.build_internal_brief(
        fake_case,
        _dv={"targets": [], "unmatched": [], "progress": {"stale": 0, "unmatched": 0}},
        _audits=[
            {"topic": "聊天陈述 · 工程部 · 右侧自述", "text": "右侧发言者称：抽水", "targets": [{"doc": "E01", "page": 0}]},
            {"topic": "薪资标准差异待核", "text": "E01 记载薪资差异。", "targets": [{"doc": "E01", "page": 0}]},
        ],
    )
    assert len(ib["conflicts"]) == 1
    assert len(ib["client_questions"]) == 1
    assert "聊天陈述" not in ib["client_questions"][0]["question"]


def test_continuous_chat_screenshot_merge_and_labor_caution():
    docs = [
        {"id": "E01", "title": "短信 · 短信办件-1", "filename": "z短信办件-1.PNG", "pages": 1, "profile": "sms", "text": ["短信1"], "items": []},
        {"id": "E02", "title": "短信 · 短信办件-2", "filename": "z短信办件-2.PNG", "pages": 1, "profile": "sms", "text": ["短信2"], "items": []},
        {"id": "E03", "title": "短信 · 短信办件-3", "filename": "z短信办件-3.PNG", "pages": 1, "profile": "sms", "text": ["短信3"], "items": []},
        {"id": "E04", "title": "微信 · 张三5-13", "filename": "张三5-13.PNG", "pages": 1, "profile": "chat", "text": ["图1"], "items": []},
        {"id": "E05", "title": "微信 · 张三5-13-2", "filename": "张三5-13-2.PNG", "pages": 1, "profile": "chat", "text": ["图2"], "items": []},
        {"id": "E06", "title": "微信 · 张三5-13-3", "filename": "张三5-13-3.PNG", "pages": 1, "profile": "chat", "text": ["图3"], "items": []},
        # 不同日期不应误合并
        {"id": "E07", "title": "微信 · 张三5-8", "filename": "张三5-8.PNG", "pages": 1, "profile": "chat", "text": ["5月8日"], "items": []},
        {"id": "E08", "title": "微信 · 张三5-21", "filename": "张三5-21.PNG", "pages": 1, "profile": "chat", "text": ["5月21日"], "items": []},
        # 劳动争议里的月度培训通知应带履职提示
        {"id": "E09", "title": "5-28月度培训", "filename": "5-28月度培训.PNG", "pages": 1, "profile": None, "text": ["月度培训通知 请准时参加"], "items": []},
    ]
    case = {"id": "c2", "name": "劳动案", "cause": "劳动争议", "brief": "脱岗考勤纠纷", "docs": docs, "sources": []}
    plan = organizer.build_rules_plan(case)
    merge_sets = [m["docs"] for m in plan["merge_proposals"]]
    assert ["E01", "E02", "E03"] in merge_sets, merge_sets
    assert ["E04", "E05", "E06"] in merge_sets, merge_sets
    assert not any("E07" in ds or "E08" in ds for ds in merge_sets), merge_sets
    e09_ign = [x for x in plan["ignore_proposals"] if x["doc"] == "E09"]
    assert e09_ign and "履职证明" in e09_ign[0]["reason"], e09_ign


def test_staged_multibatch_import():
    orig_root = store.ROOT
    with tempfile.TemporaryDirectory(prefix="folio-stage-test-") as td:
        store.ROOT = Path(td)
        try:
            app = create_app()
            client = app.test_client()
            hdrs = {"X-Case": "local"}
            # 第 1 批暂存
            r1 = client.post(
                "/api/import/stage",
                headers=hdrs,
                data={"files": (io.BytesIO(_make_png_bytes((250, 240, 240))), "batch1.png")},
                content_type="multipart/form-data",
            )
            assert r1.status_code == 200, (r1.status_code, r1.get_json())
            uid = r1.get_json()["upload_id"]
            assert r1.get_json()["total_files"] == 1

            # 第 2 批续传到同一 upload_id
            r2 = client.post(
                "/api/import/stage",
                headers=hdrs,
                data={
                    "upload_id": uid,
                    "files": (io.BytesIO(_make_png_bytes((240, 250, 240))), "batch2.png"),
                },
                content_type="multipart/form-data",
            )
            assert r2.status_code == 200, (r2.status_code, r2.get_json())
            assert r2.get_json()["total_files"] == 2

            # 提交合并（同步模式直接验证落盘与暂存清理）
            r3 = client.post(
                "/api/import/commit",
                headers=hdrs,
                data={
                    "upload_id": uid,
                    "mode": "upload",
                    "smart": "0",
                    "name": "分批上传测试案",
                    "cause": "劳动争议",
                    "party_role": "劳动者",
                    "cause_confirmed": "1",
                },
                content_type="multipart/form-data",
            )
            assert r3.status_code == 200, (r3.status_code, r3.get_json())
            body = r3.get_json()
            assert len(body["sources"]) == 2
            assert not (Path(td) / "_staging" / uid).exists()
        finally:
            store.ROOT = orig_root


if __name__ == "__main__":
    test_multipage_roles_no_false_positive_on_contract()
    test_issue_boilerplate_filter_and_labor_classification()
    test_client_checklist_plain_chinese_and_neutral_evidence_purpose()
    test_continuous_chat_screenshot_merge_and_labor_caution()
    test_staged_multibatch_import()
    print("PASS test_ux_5improvements 全部 5 项测试通过")
