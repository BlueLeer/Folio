"""第1/2/3步架构优化专项回归测试（覆盖 GPT 评审指出的全部守卫边界）。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

from folio.reading import chat_summary
from folio.reading import cross_audit
from folio.reading import evidence
from folio.reading import reading


def test_step1_chat_noise_tagged_not_deleted_and_sync_chat_keys_safeguards():
    """第1步：聊天系统提示/撤回/群昵称仅标级不删原文；sync_chat_keys 保护 pinned、短答上下文与转账卡片。"""
    spans = [
        dict(id="H", box=[0.30, 0.065, 0.40, 0.022], page=0, text="项目工程群（5人）", score=1.0),
        dict(id="S1", box=[0.20, 0.18, 0.50, 0.022], page=0, text="张三\"邀请\"Alex\"加入了群聊", score=1.0, bubble="左侧"),
        dict(id="S2", box=[0.20, 0.24, 0.30, 0.022], page=0, text="Alex Lin 林某（项目经理）", score=1.0, bubble="左侧"),
        dict(id="S3", box=[0.20, 0.32, 0.20, 0.022], page=0, text="¥500.00", score=1.0),
        dict(id="S3b", box=[0.20, 0.35, 0.15, 0.020], page=0, text="已收款", score=1.0),
        dict(id="T1", box=[0.44, 0.42, 0.12, 0.018], page=0, text="11:21", score=1.0),
        dict(id="S4", box=[0.20, 0.48, 0.55, 0.022], page=0, text="项目部正在帮你办工伤申报你在哪", score=1.0, bubble="左侧"),
        dict(id="S5", box=[0.65, 0.56, 0.12, 0.022], page=0, text="医院", score=1.0, bubble="右侧"),
        dict(id="S6", box=[0.60, 0.62, 0.18, 0.022], page=0, text="下午回来", score=1.0, bubble="右侧"),
        dict(id="S7", box=[0.20, 0.72, 0.45, 0.022], page=0, text="「王某」已回收一則訊息", score=1.0, bubble="左侧"),
    ]
    doc = dict(
        id="E01",
        title="微信",
        filename="chat.png",
        pages=1,
        profile="chat",
        refs=[["E01", 0]],
        spans=spans,
        text=["\n".join(s["text"] for s in spans)],
        items=[],
        warnings=[],
        marks=[],
        ocr_ok=[],
        page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": len(spans)}],
    )
    evidence.refresh(doc)

    # 1) 系统通知/撤回/群昵称保留在原始 items 中，但标为 meta_noise=True 且 key=False
    texts = [it["text"] for it in doc["items"]]
    assert any("加入了群聊" in t for t in texts), "系统通知必须保留在原文中"
    assert any("已回收" in t for t in texts), "撤回提示必须保留在原文中"
    assert any("林某" in t for t in texts), "群昵称行必须保留在原文中"
    noise_items = [it for it in doc["items"] if (it.get("values") or {}).get("meta_noise")]
    assert len(noise_items) == 3 and all(not it["key"] for it in noise_items)

    # 2) chat_summary 绝不把噪声行纳入核查陈述或 backfill
    case = dict(docs=[doc], confirmations=[], records=[])
    claims = chat_summary.summarize(case, use_ai=False)
    case["chat_claims"] = claims
    assert len(claims) == 1 and "工伤申报" in claims[0]["text"]
    assert not any("加入了群聊" in cl["text"] or "林某" in cl["text"] or "已回收" in cl["text"] for cl in claims)

    # 3) sync_chat_keys 反标重点：保留工伤申报 + 紧邻短答（医院、下午回来）+ 同屏转账卡片，且尊重人工 pinned
    pinned_item = next(it for it in doc["items"] if "已回收" in it["text"])
    pinned_item["pinned"] = True
    pinned_item["key"] = True
    chat_summary.sync_chat_keys(case)
    by_txt = {it["text"]: it for it in doc["items"]}
    assert by_txt["“项目部正在帮你办工伤申报你在哪”"]["key"] is True
    assert by_txt["“医院”"]["key"] is True, "紧邻短答必须随核心提问保留"
    assert by_txt["“下午回来”"]["key"] is True
    assert any(str(it.get("code", "")).startswith("transfer:") and it["key"] for it in doc["items"]), "同屏转账卡片必须保留"
    assert pinned_item["key"] is True, "人工 pinned 标记不得被覆盖"


def test_step1_scanner_noise_and_blank_template_penalties():
    """第1步：扫描条码噪声($003834)不腰斩正文段落也不当金额；空白模板行降权、薪资条款居前。"""
    # 模拟 E70 段落中间夹了 $003834 扫描条码噪声
    spans_e70 = [
        dict(id="A1", box=[0.20, 0.45, 0.56, 0.024], page=0, text="现公司正式通知你：将于2024年7月10日起，正式解", score=1.0),
        dict(id="A2", box=[0.20, 0.48, 0.56, 0.024], page=0, text="除与你的劳动合同关系，请你在7月10日当天办理完毕离", score=1.0),
        dict(id="A_NOISE", box=[0.70, 0.50, 0.12, 0.020], page=0, text="$003834", score=1.0),
        dict(id="A3", box=[0.20, 0.51, 0.56, 0.024], page=0, text="职交接手续。同时，请你在7月11日前退还工资 18123.44元。", score=1.0),
        dict(id="A4", box=[0.75, 0.95, 0.20, 0.020], page=0, text="扫描全能王 创建", score=1.0),
    ]
    doc_e70 = dict(
        id="E70",
        title="解除通知",
        filename="notice.pdf",
        pages=1,
        profile=None,
        refs=[["E70", 0]],
        spans=spans_e70,
        text=["\n".join(s["text"] for s in spans_e70)],
        items=[],
        warnings=[],
        marks=[],
        ocr_ok=[],
    )
    case = dict(docs=[doc_e70], brief="", records=[])
    items = reading.candidates(case, doc_e70)
    assert len(items) == 1, f"正文应完整合为1段且剔除$003834/水印，实际: {items}"
    assert "办理完毕离职交接手续" in items[0]["text"] and "18123.44元" in items[0]["text"]
    assert not any("$003834" in it["text"] or "扫描全能王" in it["text"] for it in items)

    # 模拟 E75：空白模板行 vs 真实月薪 13846元/月
    blank = dict(title="原文摘录", text="自年月")
    blank2 = dict(title="原文摘录", text="日起")
    salary = dict(title="段落摘录", text="1、税前基本工资13846元/月（含社会保险），具体薪资构成见员工入职薪资确认表。")
    assert reading.priority(salary, "") > reading.priority(blank, "") + 15
    assert reading.priority(salary, "") > reading.priority(blank2, "") + 15


def test_step2_multipage_typing_cross_cues_and_contract_grouping():
    """第2步：异构多页PDF逐页分型+表格备注、同日时刻对照、薪资差异、证件号OCR异常、同期沟通、拍照合同归组。"""
    # 1) 异构3页PDF（通知+快递单+缺勤表含备注）
    e70 = dict(
        id="E70",
        title="解除劳动合同通知",
        filename="notice.pdf",
        category="诉讼材料",
        pages=3,
        profile=None,
        refs=[["E70", 0], ["E70", 1], ["E70", 2]],
        text=[
            "关于解除劳动合同关系的通知\n甲某（身份证号 500383198903159306）：鉴于你于2024年4月1日至6月26日期间缺勤。",
            "寄 某公司 收 甲某 1201088927735 快递费用：元 取件员：张某 已验视",
            "脱岗缺勤情况统计表\n序号 日期 缺勤时间 小时 备注\n1 4月2日 13:45-14:20 0.58 当天通过钉钉提交下午半天外出建委办事的申请，扣除4小时后，实际缺岗2.33小时",
        ],
        spans=[
            dict(id="N0", page=0, box=[0.1, 0.2, 0.7, 0.03], text="甲某（身份证号 500383198903159306）：鉴于你于2024年4月1日至6月26日期间缺勤。", score=1.0),
            dict(id="N1", page=1, box=[0.1, 0.2, 0.7, 0.03], text="1201088927735 快递费用 取件员 已验视", score=1.0),
            dict(id="N2", page=2, box=[0.6, 0.4, 0.35, 0.03], text="当天通过钉钉提交下午半天外出建委办事的申请，扣除4小时后，实际缺岗2.33小时", score=1.0),
        ],
        items=[
            dict(id="it70-0", page=0, title="脱岗通知", text="甲某（身份证号 500383198903159306）：鉴于你于2024年4月1日至6月26日期间缺勤。", status="pending", key=True),
            dict(id="it70-1", page=1, title="原文摘录", text="1201088927735 快递费用 取件员", status="pending", key=False),
            dict(id="it70-2", page=2, title="原文摘录", text="当天通过钉钉提交下午半天外出建委办事的申请，扣除4小时后，实际缺岗2.33小时", status="pending", key=False),
        ],
        warnings=[],
        marks=[],
        ocr_ok=[],
    )
    cross_audit.enrich_multipage_doc(e70)
    assert [r["role"] for r in e70["page_roles"]] == ["通知正文", "快递底单", "明细统计表"]
    assert e70["page_roles"][1]["tracking_no"] == "1201088927735"
    assert e70["items"][2]["title"] == "表格备注" and e70["items"][2]["key"] is True

    # 2) 连续3张拍照合同（含坏身份证号 OCR 与月薪 13846）+ 1张调岗通知（月薪 6000）+ 2张同期微信
    e71 = dict(
        id="E71", title="合同1", filename="IMG_1.JPG", category="合同材料", pages=1, profile=None,
        text=["劳动合同书 甲方：某公司 乙方 身份证号码 5003831997021730b 第一条 合同期限"],
        spans=[dict(id="C1", page=0, box=[0.5, 0.90, 0.05, 0.02], text="2", score=1.0)],
        items=[dict(id="it71", page=0, title="身份证号", text="身份证号码 5003831997021730b", status="pending", key=True)],
    )
    e72 = dict(
        id="E72", title="合同2", filename="IMG_2.JPG", category="合同材料", pages=1, profile=None,
        text=["第二条 工作地点 第三条 工作岗位"],
        spans=[dict(id="C2", page=0, box=[0.5, 0.90, 0.05, 0.02], text="3", score=1.0)],
        items=[dict(id="it72", page=0, title="条款", text="第二条 工作地点", status="pending", key=True)],
    )
    e73 = dict(
        id="E73", title="合同3", filename="IMG_3.JPG", category="合同材料", pages=1, profile=None,
        text=["第五条 劳动报酬 税前基本工资13846元/月"],
        spans=[dict(id="C3", page=0, box=[0.5, 0.90, 0.05, 0.02], text="4", score=1.0)],
        items=[dict(id="it73", page=0, title="工资", text="税前基本工资13846元/月", status="pending", key=True)],
    )
    e83 = dict(
        id="E83", title="岗位调整通知书", filename="IMG_4.JPG", category="合同材料", pages=1, profile=None,
        text=["岗位调整通知书 薪酬标准为 6000元/月"],
        spans=[],
        items=[dict(id="it83", page=0, title="调岗", text="薪酬标准为 6000元/月", status="pending", key=True)],
    )
    chat1 = dict(
        id="E01", title="微信1", filename="c1.png", pages=1, profile="chat", text=[""], spans=[],
        items=[dict(id="m1", code="msg:1", page=0, title="左侧", text="“审批过了”", status="pending", key=True, values={"time_label": "5月17日上午9:54"})],
    )
    chat2 = dict(
        id="E02", title="微信2", filename="c2.png", pages=1, profile="chat", text=[""], spans=[],
        items=[dict(id="m2", code="msg:2", page=0, title="左侧", text="“已提交”", status="pending", key=True, values={"time_label": "5月24日下午3:56"})],
    )
    # 3) 考勤 vs 报告同日时刻 + 缺户名流水项目代号呼应
    att = dict(
        id="E06", title="考勤", filename="a.jpg", pages=1, profile="attendance", text=[""], spans=[],
        items=[
            dict(id="at1", code="team", page=0, title="班组", text="XM水电工程", status="pending", key=True, values={"project": "XM水电工程"}),
            dict(id="at2", code="punch:2026-09-19", page=0, title="考勤", text="04:56进场 18:39出场", status="pending", key=True, values={"date": "2026-09-19", "events": [["04:56:15", "进场"], ["18:39:51", "出场"]]}),
        ],
    )
    rep = dict(
        id="E13", title="DR报告", filename="r.jpg", pages=1, profile="report", text=[""], spans=[],
        items=[dict(id="rp1", code="reported", page=0, title="报告时间", text="2026-09-19 15:46:43", status="pending", key=True, values={"date": "2026-09-19", "time": "15:46:43"})],
    )
    bank_miss = dict(
        id="E03", title="银行 · 05/27", filename="b.jpg", pages=1, profile="bank", text=[""], spans=[],
        items=[dict(id="bk1", code="details", page=0, title="交易详情", text="二公司xm2026.4月", status="pending", key=True, values={"details": "二公司xm2026.4月"})],
    )

    case = dict(docs=[e70, e71, e72, e73, e83, chat1, chat2, att, rep, bank_miss])
    findings = cross_audit.audit(case)
    topics = [f["topic"] for f in findings]
    assert any("多页异构材料" in t for t in topics), topics
    assert any("同日时刻待核" in t for t in topics), topics
    assert any("项目代号候选呼应" in t for t in topics), topics
    assert any("薪资标准差异待核" in t for t in topics), topics
    assert any("证件号 OCR 异常待核" in t for t in topics), topics
    assert any("同期沟通记录线索" in t for t in topics), topics
    assert any("多页拍照合同归组建议" in t for t in topics), topics

    # 每条线索的每个 target 都必须指向真实存在的 doc + item（保证前端点击跳转不报错）
    by_doc = {d["id"]: {it["id"] for it in d["items"]} for d in case["docs"]}
    for f in findings:
        assert f["targets"]
        for t in f["targets"]:
            assert t["item"] in by_doc[t["doc"]], f"无效跳转锚点: {t}"
        # 严守法律中立：不得出现“矛盾/已证实/未脱岗”等断言
        assert "矛盾" not in f["text"] and "已证实" not in f["text"] and "未脱岗" not in f["text"]


def test_step3_structured_cues_and_audit_claim_ranking():
    """第3步：Stage-1 结构化线索带出处与待核状态，不升级定性；核查区 12 位自动将实质履职/争议排在极短琐事之前。"""
    e70 = dict(
        id="E70", title="解除劳动合同通知", filename="n.pdf", category="诉讼材料", pages=1, profile=None,
        text=["关于解除劳动合同关系的通知 鉴于你于2024年4月1日至6月26日期间私自脱岗缺勤204小时，退还工资18123.44元。"],
        items=[dict(id="it70", page=0, title="脱岗通知", text="鉴于你于2024年4月1日至6月26日期间私自脱岗缺勤204小时。", status="pending", key=True)],
    )
    e83 = dict(
        id="E83", title="岗位调整通知书", filename="t.jpg", category="合同材料", pages=1, profile=None,
        text=["岗位调整通知书 薪酬标准为 6000元/月，自2024年7月1日执行。"],
        items=[dict(id="it83", page=0, title="调岗通知", text="薪酬标准为 6000元/月", status="pending", key=True)],
    )
    c = dict(docs=[e70, e83])
    cues = cross_audit.build_structured_cues(c, use_ai=False)
    assert len(cues) >= 2
    assert all(x["doc"] in ("E70", "E83") and "待核" in x["source_status"] for x in cues)
    assert all("已证实" not in x["cue"] and "违约" not in x["cue"] for x in cues)

    # 核查区 12 位排序：同一会话里，实质业务沟通（审批/罚款）必须排在极短闲聊（“他们走了没得”）之前
    cl_short = dict(
        id="c1", conversation_id="C1", conversation_title="邹江", fallback=False, topic="右侧自述",
        text="右侧发言者他们走了没得（原话：“他们走了没得”）。",
        anchors=[dict(doc="E61", item="m1", title="微信", page=0, sids=["s1"], regions=[], quote="他们走了没得")],
    )
    cl_real = dict(
        id="c2", conversation_id="C1", conversation_title="邹江", fallback=False, topic="左侧自述",
        text="左侧发言者查出有限空间管理不完善要罚款（原话：“查出有问题，有限空间管理不完善，要罚款”）。",
        anchors=[dict(doc="E61", item="m2", title="微信", page=0, sids=["s2"], regions=[], quote="查出有问题，有限空间管理不完善，要罚款")],
    )
    chat_doc = dict(
        id="E61", title="微信", profile="chat",
        items=[
            dict(id="m1", code="msg:1", page=0, title="右", text="“他们走了没得”", status="pending", values={"message": "他们走了没得"}),
            dict(id="m2", code="msg:2", page=0, title="左", text="“查出有问题，有限空间管理不完善，要罚款”", status="pending", values={"message": "查出有问题，有限空间管理不完善，要罚款"}),
        ],
    )
    ranked = chat_summary.audit_claims(dict(docs=[chat_doc], chat_claims=[cl_short, cl_real], auto_cues=cues), max_display=1)
    assert ranked[0]["id"] == "c2", f"实质业务沟通应排在极短闲聊之前，实际: {ranked}"


if __name__ == "__main__":
    test_step1_chat_noise_tagged_not_deleted_and_sync_chat_keys_safeguards()
    test_step1_scanner_noise_and_blank_template_penalties()
    test_step2_multipage_typing_cross_cues_and_contract_grouping()
    test_step3_structured_cues_and_audit_claim_ranking()
    print("PASS 第1+2+3步优化专项测试全通过（提速清噪、异构PDF分型、确定性跨文档线索、结构化Stage-1线索与排序）")
