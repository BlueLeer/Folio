"""第 1 步去强规则化回归测试：通用段落聚合 blocks、多行 sids OCR 联动、正向聊天判定、时间正则统一、文件名保护。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

from folio.reading import evidence
from folio.ingest import layout
from folio.classic import pack
from folio.reading import reading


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


def test_same_row_kv_join_and_watermark_noise_suppression():
    """验证通用视觉同行拼接（左右键值、同行日期）、两栏防误拼、以及印章底纹与英文装饰行降噪（不删原文）。"""
    spans = [
        dict(id="S01", page=0, box=[0.13, 0.21, 0.28, 0.035], text="合成资质认证文件", score=1.0),
        dict(id="S02", page=0, box=[0.10, 0.44, 0.34, 0.025], text="QUALIFICATION CERTIFICATE", score=0.5),
        dict(id="S03", page=0, box=[0.10, 0.49, 0.34, 0.020], text="FOR SAMPLE DEVELOPMENT ENTERPRISE", score=0.5),
        # 右栏左右键值（与左栏间隔 > 0.10，绝不能跨栏拼在一起）
        dict(id="S04", page=0, box=[0.52, 0.19, 0.09, 0.025], text="名称", score=0.3),
        dict(id="S05", page=0, box=[0.61, 0.185, 0.21, 0.025], text="合成实业有限公司", score=1.0),
        dict(id="S06", page=0, box=[0.51, 0.78, 0.10, 0.028], text="本证有效期至", score=1.0),
        dict(id="S07", page=0, box=[0.62, 0.785, 0.08, 0.022], text="2026-12-31", score=1.0),
        # 同行被印章隔开的 4 段日期碎片
        dict(id="S08", page=0, box=[0.63, 0.74, 0.05, 0.021], text="二0二四", score=0.3),
        dict(id="S09", page=0, box=[0.70, 0.739, 0.017, 0.025], text="年", score=1.0),
        dict(id="S10", page=0, box=[0.73, 0.742, 0.014, 0.019], text="四", score=0.5),
        dict(id="S11", page=0, box=[0.80, 0.741, 0.06, 0.024], text="二十三日", score=0.5),
        # 低置信压章/底纹碎噪与孤立空标签
        dict(id="S12", page=0, box=[0.72, 0.33, 0.04, 0.025], text="资素", score=0.3),
        dict(id="S13", page=0, box=[0.72, 0.72, 0.012, 0.016], text="爸", score=0.3),
        dict(id="S14", page=0, box=[0.60, 0.67, 0.07, 0.026], text="发证机关：", score=0.5),
        dict(id="S15", page=0, box=[0.15, 0.67, 0.15, 0.025], text="证书编号：99887766", score=0.5),
        dict(id="S16", page=0, box=[0.15, 0.85, 0.35, 0.025], text="备注说明：旧版无分数字段兼容行", score=None),
    ]
    d = dict(
        id="E01",
        title="合成资质证书",
        pages=1,
        spans=spans,
        text=["\n".join(s["text"] for s in spans)],
        items=[],
    )
    c = dict(docs=[d], records=[], confirmations=[], brief="")
    items = reading.candidates(c, d)
    texts = [it["text"] for it in items]

    # 1) 左右键值合并成单条且保留 2 个原图区域
    name_it = next((it for it in items if "合成实业有限公司" in it["text"]), None)
    assert name_it and name_it["title"] == "名称" and len(name_it["regions"]) == 2
    assert "合成资质认证文件" not in name_it["text"], "左右两栏间隙过大不得误拼"
    exp_it = next((it for it in items if "2026-12-31" in it["text"]), None)
    assert exp_it and exp_it["text"] == "本证有效期至：2026-12-31。" and len(exp_it["regions"]) == 2

    # 2) 同行 4 段日期碎片合成 1 条且保留 4 个区域
    date_it = next((it for it in items if "二0二四年四二十三日" in it["text"]), None)
    assert date_it and len(date_it["regions"]) == 4

    # 3) 英文装饰行、底纹/压章碎噪与孤立空标签均不进入待核事实（但原文 spans 完整保留）
    assert not any("QUALIFICATION" in t or "ENTERPRISE" in t for t in texts)
    assert not any(t in ("资素", "爸", "发证机关：") for t in texts)
    assert len(d["spans"]) == len(spans), "原始 OCR spans 不得被删除"


if __name__ == "__main__":
    test_paragraph_grouping_and_multi_sid_ocr()
    test_certificate_pdf_not_chat_and_chat_am_pm_time()
    test_date_filename_preserved()
    test_same_row_kv_join_and_watermark_noise_suppression()
    print("PASS 第1步回归测试全通过（通用段落聚合、同行键值拼接与底纹降噪、多行OCR联动、正向聊天判定、上午/下午时间解析、日期文件名保护）")
