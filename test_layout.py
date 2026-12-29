"""第 1 步去强规则化回归测试：通用段落聚合 blocks、多行 sids OCR 联动、正向聊天判定、时间正则统一、文件名保护。"""

import evidence
import layout
import pack
import reading


def span(sid, x, y, w, h, text, page=0, bubble=""):
    return dict(id=sid, page=page, box=[x, y, w, h], text=text, score=1.0, bubble=bubble)


def test_paragraph_grouping_and_multi_sid_ocr():
    # 模拟拍照通知书：居中短标题 + 称呼行 + 3 行折行自然段 + 新条款 2 行折行 + 落款短行
    spans = [
        span("S1", 0.34, 0.08, 0.32, 0.032, "岗位调整通知书"),
        span("S2", 0.10, 0.16, 0.45, 0.024, "张甲 女士："),
        span("S3", 0.14, 0.21, 0.76, 0.024, "经公司研究决定，自2026年7月1日起将您的工作岗位由"),
        span("S4", 0.10, 0.242, 0.80, 0.024, "原开发报建岗调整至企划部企划专员岗位，薪酬标准为"),
        span("S5", 0.10, 0.274, 0.42, 0.024, "6000元/月，请按时报到。"),
        span("S6", 0.14, 0.315, 0.76, 0.024, "1. 请于2026年7月1日早上9:00向部门负责人报到，逾期"),
        span("S7", 0.10, 0.347, 0.50, 0.024, "未到岗将按公司规章制度处理。"),
        span("S8", 0.10, 0.42, 0.28, 0.024, "甲方名称：测试有限公司"),
        span("S9", 0.10, 0.46, 0.28, 0.024, "联系电话：023-12345678"),
    ]
    blocks = layout.group_blocks(spans, page=0)
    texts = [b["text"] for b in blocks]
    # 1) 居中短标题独立成块，不粘进正文
    assert blocks[0]["kind"] == "heading" and texts[0] == "岗位调整通知书"
    # 2) 三行折行正文聚合成一整段，携带全部 3 个 sids 与 3 个 regions
    para1 = next(b for b in blocks if "企划专员" in b["text"])
    assert para1["sids"] == ["S3", "S4", "S5"] and len(para1["regions"]) == 3
    assert "原开发报建岗调整至企划部企划专员岗位，薪酬标准为6000元/月" in para1["text"]
    # 3) 条款号 "1." 起新段且合并两行
    para2 = next(b for b in blocks if b["text"].startswith("1."))
    assert para2["sids"] == ["S6", "S7"] and len(para2["regions"]) == 2
    # 4) 短键值对不粘成一段
    assert any(b["text"] == "甲方名称：测试有限公司" and len(b["sids"]) == 1 for b in blocks)
    assert any(b["text"] == "联系电话：023-12345678" and len(b["sids"]) == 1 for b in blocks)

    # 5) 接入 reading.candidates + 修改段落第 2 行 OCR → 多行段落同步刷新；已手改则触发 recheck
    doc = dict(
        id="E01",
        title="岗位调整通知书",
        filename="IMG_9252.JPG",
        category="合同材料",
        kind="其他",
        pages=1,
        refs=[["F1", 0]],
        spans=spans,
        text=["\n".join(s["text"] for s in spans)],
        items=[],
        warnings=[],
        marks=[],
        ocr_ok=[],
        page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": len(spans)}],
        checked=False,
        doubtful=False,
    )
    c = dict(docs=[doc], records=[], confirmations=[], brief="")
    doc["items"] = reading.candidates(c, doc)
    p1_item = next(i for i in doc["items"] if "企划专员" in i["text"])
    assert p1_item["sids"] == ["S3", "S4", "S5"] and len(p1_item["regions"]) == 3

    # 修改第 2 行 S4（不是首行 sid!）→ 段落正文必须同步刷新
    reading.apply(
        c,
        dict(op="ocr", doc="E01", page=0, lines={"S4": "原开发报建岗调整至市场部专员岗位，薪酬标准为"}),
        pack.load(),
        str,
    )
    p1_after = next(i for i in doc["items"] if i["id"] == p1_item["id"])
    assert "市场部专员" in p1_after["text"] and p1_after["status"] == "pending"

    # 人工编辑该段落后，再改第 3 行 S5 → 保留人工编辑文字并标 recheck
    reading.apply(
        c,
        dict(op="edit", doc="E01", id=p1_after["id"], title="调岗薪酬", text="调整至市场部，月薪6000元"),
        pack.load(),
        str,
    )
    reading.apply(
        c,
        dict(op="ocr", doc="E01", page=0, lines={"S5": "6500元/月，请按时报到。"}),
        pack.load(),
        str,
    )
    p1_recheck = next(i for i in doc["items"] if i["id"] == p1_item["id"])
    assert p1_recheck["text"] == "调整至市场部，月薪6000元" and p1_recheck.get("recheck")


def test_certificate_pdf_not_chat_and_chat_am_pm_time():
    # 1) 资质证书扫描 PDF（无黑名单词，有偏右文字和双栏），绝不能误判为微信聊天
    cert_pdf = dict(
        id="E04",
        filename="企业资质证书-20240423.pdf",
        pages=1,
        refs=[["F4", 0]],
        spans=[
            span("C1", 0.30, 0.15, 0.40, 0.03, "中华人民共和国房地产开发企业"),
            span("C2", 0.36, 0.22, 0.28, 0.03, "QUALIFICATION CERTIFICATE"),
            span("C3", 0.18, 0.35, 0.12, 0.02, "名称"),
            span("C4", 0.45, 0.35, 0.38, 0.02, "测试文化传播有限公司"),
            span("C5", 0.18, 0.45, 0.18, 0.02, "证书编号"),
            span("C6", 0.50, 0.45, 0.30, 0.02, "14210689"),
        ],
        text=["中华人民共和国房地产开发企业\nQUALIFICATION CERTIFICATE\n名称\n测试文化传播有限公司\n证书编号\n14210689"],
    )
    assert evidence.detect(cert_pdf) is None

    # 2) 微信截图带「上午 / 下午 / 星期」时间分隔符：必须识别为时间标签，而非未分侧消息
    chat_doc = dict(
        id="E06",
        title="微信",
        filename="陈甲4-19.PNG",
        pages=1,
        profile="chat",
        refs=[["F6", 0]],
        spans=[
            span("T0", 0.05, 0.02, 0.10, 0.015, "09:30"),
            span("T1", 0.40, 0.07, 0.18, 0.024, "陈甲"),
            span("T2", 0.36, 0.18, 0.28, 0.016, "4月19日 上午9:28"),
            span("T3", 0.20, 0.24, 0.45, 0.024, "我没找到领导签字件", bubble="左侧"),
            span("T4", 0.36, 0.36, 0.28, 0.016, "5月21日 下午3:16"),
            span("T5", 0.35, 0.42, 0.45, 0.024, "资料已经盖章弄好了", bubble="右侧"),
        ],
        text=["09:30\n陈甲\n4月19日 上午9:28\n我没找到领导签字件\n5月21日 下午3:16\n资料已经盖章弄好了"],
        items=[],
        warnings=[],
        marks=[],
        ocr_ok=[],
        page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 6}],
    )
    assert evidence.detect(chat_doc) == "chat"
    evidence.refresh(chat_doc)
    assert len(chat_doc["items"]) == 2
    assert not any("上午9:28" in i["text"] or "下午3:16" in i["text"] for i in chat_doc["items"])
    assert "上午9:28" in chat_doc["items"][0]["title"]
    assert "下午3:16" in chat_doc["items"][1]["title"]


def test_date_filename_preserved():
    c = dict(docs=[], records=[], confirmations=[], next_doc=0, brief="")
    part_date = dict(
        source=dict(id="F1", filename="6-3会议通知.PNG", sha="a"),
        page=0,
        lines=[dict(text="关于召开业务培训会的通知", box=[0.2, 0.1, 0.6, 0.03], score=1.0)],
        head="",
        num=None,
        total=None,
        ref="",
    )
    d1 = reading.build(c, [part_date], pack.load())
    assert d1["title"] == "6-3会议通知"

    part_seq = dict(
        source=dict(id="F2", filename="01-买卖合同.pdf", sha="b"),
        page=0,
        lines=[dict(text="合同正文内容", box=[0.1, 0.1, 0.6, 0.03], score=1.0)],
        head="",
        num=None,
        total=None,
        ref="",
    )
    d2 = reading.build(c, [part_seq], pack.load())
    assert d2["title"] == "买卖合同"


if __name__ == "__main__":
    test_paragraph_grouping_and_multi_sid_ocr()
    test_certificate_pdf_not_chat_and_chat_am_pm_time()
    test_date_filename_preserved()
    print("PASS 第1步回归测试全通过（通用段落聚合、多行OCR联动、正向聊天判定、上午/下午时间解析、日期文件名保护）")
