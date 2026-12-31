"""Layout, linking and review tests using synthetic sources only."""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
from folio.reading import evidence
from folio.ingest import scanner as ingest
from folio.ingest import photo
from folio.reading import reading
from folio.classic import pack


def page(n, profile, rows, filename="测试.jpg"):
    spans = []
    for j, row in enumerate(rows):
        x, y, text = row[:3]
        side = row[3] if len(row) > 3 else ""
        w = row[4] if len(row) > 4 else 0.11
        h = row[5] if len(row) > 5 else 0.02
        spans.append(
            dict(
                id=f"S-{n}-{j}",
                box=[x, y, w, h],
                page=0,
                text=text,
                score=1,
                bubble=side,
            )
        )
    doc = dict(
        id=f"E{n:02}",
        title="材料",
        filename=filename,
        pages=1,
        profile=profile,
        refs=[[str(n), 0]],
        spans=spans,
        text=["\n".join(s["text"] for s in spans)],
        items=[],
        warnings=[],
        marks=[],
        ocr_ok=[],
        page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": len(spans)}],
    )
    if profile:
        evidence.refresh(doc)
    return doc


def test_certificate_duration_and_advice():
    # 1) 疑似括号模糊时长（类 E10/E11）：不截断丢失，也不擅自认定为 2 小时或 12 小时
    ambiguous = page(
        10,
        "certificate",
        [
            (0.35, 0.20, "病情证明书", "", 0.30, 0.04),
            (0.10, 0.30, "兹证明张甲", "", 0.25, 0.04),
            (0.40, 0.32, "同志于2026年9月19日曾在我院急诊", "", 0.50, 0.04),
            (0.10, 0.40, "因重物砸伤致左手疼痛（2小时.", "", 0.65, 0.04),
            (0.10, 0.48, "1.左手中指骨折。", "", 0.55, 0.04),
            (0.10, 0.55, "理或建议：", "", 0.22, 0.03),
            (0.10, 0.60, "完善相关检查后外科随诊。", "", 0.60, 0.04),
            (0.0, 0.72, "藏某县人民医院", "", 0.28, 0.03),
            (0.60, 0.80, "2026年9月21日", "", 0.25, 0.03),
        ],
    )
    injury = next(i for i in ambiguous["items"] if i["code"] == "injury")
    assert "持续时间待辨" in injury["text"] and "（2小时." in injury["text"]
    assert "2小时。" not in injury["text"] and "12小时" not in injury["text"]
    assert injury["verify"] and injury["sids"] == ["S-10-3"] and len(injury["regions"]) == 1
    advice = next(i for i in ambiguous["items"] if i["code"] == "advice")
    assert "完善相关检查后外科随诊" in advice["text"] and advice["verify"]
    hospital = next(i for i in ambiguous["items"] if i["code"] == "hospital")
    assert hospital["verify"]

    # 2) 明确时长：完整照录不截断
    clear = page(
        11,
        "certificate",
        [
            (0.35, 0.20, "病情证明书", "", 0.30, 0.04),
            (0.10, 0.32, "同志于2026年9月19日在我院就诊", "", 0.50, 0.04),
            (0.10, 0.40, "因摔伤致右腕肿痛3小时", "", 0.55, 0.04),
        ],
    )
    clear_injury = next(i for i in clear["items"] if i["code"] == "injury")
    assert "3小时" in clear_injury["text"] and "待辨" not in clear_injury["text"]

    # 3) 无时长表述：照录明确部分，不凭空补字
    nodur = page(
        12,
        "certificate",
        [
            (0.35, 0.20, "病情证明书", "", 0.30, 0.04),
            (0.10, 0.40, "因外伤致右膝疼痛", "", 0.45, 0.04),
        ],
    )
    nodur_injury = next(i for i in nodur["items"] if i["code"] == "injury")
    assert nodur_injury["text"] == "因外伤致右膝疼痛" and "待辨" not in nodur_injury["text"]

    # 4) 手工更正 OCR + 人工修改保留 + 冲突 recheck + 已删不重生 + 未核实跳过批量确认
    c = dict(docs=[ambiguous], confirmations=[], records=[])

    def apply(op, **kw):
        reading.apply(c, dict(op=op, doc=ambiguous["id"], **kw), pack.load(), str)

    # 未核实项跳过批量确认
    apply("confirm", ids=[i["id"] for i in ambiguous["items"]])
    assert not ambiguous["checked"] and injury["status"] == "pending"
    # 删除落款日期，后续改 OCR 不应重生
    issued = next(i for i in ambiguous["items"] if i["code"] == "issued")
    apply("remove", id=issued["id"])
    # 手工编辑临床印象，然后改其 OCR 行应触发 recheck 但保留手改文字
    imp = next(i for i in ambiguous["items"] if i["code"] == "impression")
    apply("edit", id=imp["id"], title="临床印象", text="左手中指末节骨折")
    apply("ocr", page=0, lines={"S-10-4": "1.左手中指远节骨折。"})
    imp_after = next(i for i in ambiguous["items"] if i["code"] == "impression")
    assert imp_after["text"] == "左手中指末节骨折" and imp_after.get("recheck") and imp_after["status"] == "pending"
    assert issued["id"] not in [i["id"] for i in ambiguous["items"]]
    # 手工更正病情行 OCR 为明确时长，条目应刷新且不再截断
    apply("ocr", page=0, lines={"S-10-3": "因重物砸伤致左手疼痛12小时"})
    inj_after = next(i for i in ambiguous["items"] if i["code"] == "injury")
    assert "12小时" in inj_after["text"] and "待辨" not in inj_after["text"]


def test_chat_detection_generic_and_negatives():
    # 1) 通用文件名 + 无输入栏 + 居中时间分隔 + 左右气泡布局（模拟 E05 改名）
    generic_chat = page(
        20,
        None,
        [
            (0.045, 0.022, "15:32", "", 0.10, 0.016),
            (0.362, 0.070, "项目负责人", "", 0.20, 0.025),
            (0.436, 0.151, "今天材料发你", "", 0.34, 0.025),
            (0.215, 0.219, "收到", "", 0.10, 0.025),
            (0.385, 0.299, "9月20日 14:30", "", 0.23, 0.015),
            (0.721, 0.363, "好的", "", 0.07, 0.020),
            (0.452, 0.440, "15:01", "", 0.09, 0.015),
            (0.167, 0.503, "我昨天在现场干活受伤了", "", 0.61, 0.025),
            (0.167, 0.531, "麻烦帮我向公司报一下", "", 0.61, 0.025),
            (0.452, 0.811, "16:20", "", 0.09, 0.015),
            (0.167, 0.873, "明天上午把病历发过去", "", 0.61, 0.025),
        ],
        filename="IMG_001.jpg",
    )
    assert evidence.detect(generic_chat) == "chat"

    # 2) 不同主题（无绿色气泡、无输入栏、仅单时间戳+明显左右对话气泡）
    dark_chat = page(
        21,
        None,
        [
            (0.05, 0.02, "09:15", "", 0.10, 0.018),
            (0.40, 0.07, "采购对接", "", 0.18, 0.025),
            (0.44, 0.18, "昨天 18:05", "", 0.14, 0.015),
            (0.19, 0.25, "货已经送到仓库了", "", 0.42, 0.024),
            (0.50, 0.34, "我们明天核对入库单", "", 0.33, 0.024),
            (0.19, 0.43, "好的，回单稍后发你", "", 0.45, 0.024),
        ],
        filename="Screenshot_20261001.png",
    )
    assert evidence.detect(dark_chat) == "chat"

    # 3) 反例：银行截图（含多个时间戳但不是聊天）
    bank_neg = page(
        22,
        None,
        [
            (0.05, 0.02, "10:12", "", 0.09, 0.016),
            (0.10, 0.10, "+15,000.00", "", 0.25, 0.03),
            (0.10, 0.22, "交易时间", "", 0.15, 0.02),
            (0.65, 0.22, "2026-09-20 14:30:12", "", 0.25, 0.02),
            (0.10, 0.30, "交易金额", "", 0.15, 0.02),
            (0.65, 0.30, "15,000.00", "", 0.20, 0.02),
        ],
        filename="IMG_002.jpg",
    )
    assert evidence.detect(bank_neg) == "bank"

    # 4) 反例：考勤截图（含多个时间但非聊天）
    att_neg = page(
        23,
        None,
        [
            (0.05, 0.02, "10:12", "", 0.09, 0.016),
            (0.10, 0.20, "考勤明细", "", 0.18, 0.02),
            (0.10, 0.40, "2026年09月19日 04:56:15", "", 0.35, 0.02),
            (0.75, 0.40, "进场", "", 0.10, 0.02),
            (0.10, 0.50, "2026年09月19日 18:39:51", "", 0.35, 0.02),
            (0.75, 0.50, "出场", "", 0.10, 0.02),
        ],
        filename="IMG_003.jpg",
    )
    assert evidence.detect(att_neg) == "attendance"

    # 5) 反例：普通文档截图，即使文件名误含“聊天”也不能无依据强判
    plain_doc = page(
        24,
        None,
        [
            (0.08, 0.12, "合作协议补充条款", "", 0.45, 0.03),
            (0.08, 0.20, "甲方应于收到发票后十五日内支付尾款。", "", 0.80, 0.025),
            (0.08, 0.26, "双方如发生争议协商解决。", "", 0.72, 0.025),
        ],
        filename="微信截图_补充条款.jpg",
    )
    assert evidence.detect(plain_doc) is None


def test_p0_hazards_and_audit_split():
    # 1) is_grounded 金额数字边界校验：100 不得误匹配 1100
    assert not ingest.is_grounded("amount", "100", "应付金额：1100元")
    assert ingest.is_grounded("amount", "100", "应付金额：100.00元") or ingest.is_grounded(
        "amount", "100.00", "应付金额：100.00元"
    )
    assert ingest.is_grounded("amount", "1000", "合计：1,000元")

    # 2) 空材料不能被标成 checked=True
    empty_doc = page(30, None, [])
    c_empty = dict(docs=[empty_doc], confirmations=[], records=[])
    reading.apply(c_empty, dict(op="confirm", doc=empty_doc["id"], ids=[]), pack.load(), str)
    assert not empty_doc["checked"]

    # 3) 混合材料合并（普通页 + 专用版面页）后修改专用页 OCR 不得抛 KeyError
    plain = page(31, None, [(0.1, 0.2, "补充说明正文", "", 0.4, 0.02)])
    plain["items"] = [
        dict(
            id="plain-item-1",
            title="原文摘录",
            text="补充说明正文",
            page=0,
            box=[0.1, 0.2, 0.4, 0.02],
            sid="S-31-0",
            rid=None,
            status="pending",
            key=True,
        )
    ]
    bank = page(
        32,
        "bank",
        [
            (0.1, 0.1, "+5,000.00"),
            (0.1, 0.2, "交易时间"),
            (0.7, 0.2, "2026-09-01 10:00:00"),
            (0.1, 0.3, "交易金额"),
            (0.7, 0.3, "5,000.00"),
            (0.1, 0.4, "交易户名"),
            (0.7, 0.4, "张甲"),
        ],
    )
    bank["profiles"] = {evidence.ref_key(bank["refs"][0]): "bank"}
    c_mix = dict(docs=[plain, bank], confirmations=[], records=[])
    reading.apply(c_mix, dict(op="merge", doc=plain["id"], other=bank["id"]), pack.load(), str)
    reading.apply(
        c_mix,
        dict(op="ocr", doc=plain["id"], page=1, lines={"S-32-4": "6,000.00"}),
        pack.load(),
        str,
    )
    assert any("6,000.00" in i["text"] for i in plain["items"])

    # 4) photo.fuse 空结果不置 second_pass=True；有结果时保留 readings[] 原始候选
    d_ocr = page(33, "certificate", [(0.1, 0.2, "兹证明张甲", "", 0.3, 0.04)])
    d_ocr["spans"][0]["score"] = 0.65
    d_ocr["spans"][0]["engine"] = "apple-vision-accurate-v1"
    photo.fuse(d_ocr, {"reread": {}, "detected": []})
    assert not d_ocr.get("second_pass")
    photo.fuse(d_ocr, {"reread": {"S-33-0": ["兹证明张乙", 0.91]}, "detected": []})
    assert d_ocr.get("second_pass")
    assert len(d_ocr["spans"][0].get("readings", [])) == 2
    assert d_ocr["spans"][0]["readings"][0]["text"] == "兹证明张甲"
    assert d_ocr["spans"][0]["readings"][1]["text"] == "兹证明张乙"

    # 5) 银行入账审计区分「识别试算」与「已核金额」
    b1 = page(
        34,
        "bank",
        [
            (0.1, 0.1, "+10,000.00"),
            (0.1, 0.2, "交易时间"),
            (0.7, 0.2, "2026-08-01 10:00:00"),
            (0.1, 0.3, "交易金额"),
            (0.7, 0.3, "10,000.00"),
            (0.1, 0.4, "交易户名"),
            (0.7, 0.4, "张甲"),
        ],
    )
    b2 = page(
        35,
        "bank",
        [
            (0.1, 0.1, "+5,000.00"),
            (0.1, 0.2, "交易时间"),
            (0.7, 0.2, "2026-09-01 10:00:00"),
            (0.1, 0.3, "交易金额"),
            (0.7, 0.3, "5,000.00"),
            (0.1, 0.4, "交易户名"),
            (0.7, 0.4, "张甲"),
        ],
    )
    b1["items"][0]["status"] = "confirmed"
    c_bank = dict(docs=[b1, b2], confirmations=[], records=[])
    audit_res = evidence.audit(c_bank)
    income = next(x for x in audit_res if x["topic"] == "入账核对")
    assert "识别试算" in income["text"] and "15,000.00" in income["text"]
    assert "已核 1 笔" in income["text"] and "10,000.00" in income["text"]

    # 6) Qwen 返回编号校验只接受实际发送且未排除的编号
    sent = reading.allowed_ai_indices(
        dict(
            profile="idfront",
            items=[
                dict(code="name", text="张甲"),
                dict(code="identity", text="尾号1234"),
                dict(code="address", text="某地址"),
                dict(code="birth", text="1990-01-01"),
            ]
            + [dict(code=f"extra:{k}", text=f"条目{k}") for k in range(65)],
        )
    )
    assert 0 in sent and 1 not in sent and 2 not in sent and 3 not in sent and 60 not in sent

    # 7) 身份证号完整显示 + GB 11643 校验位检查
    id_ok = page(
        36,
        "idfront",
        [
            (0.1, 0.2, "姓名 张甲"),
            (0.1, 0.7, "公民身份号码 11010519491231002X"),
        ],
    )
    id_item_ok = next(i for i in id_ok["items"] if i["code"] == "identity")
    assert id_item_ok["text"] == "11010519491231002X" and not id_item_ok["verify"]
    id_bad = page(
        37,
        "idfront",
        [
            (0.1, 0.2, "姓名 张甲"),
            (0.1, 0.7, "公民身份号码 110105194912310021"),
        ],
    )
    id_item_bad = next(i for i in id_bad["items"] if i["code"] == "identity")
    assert id_item_bad["text"] == "110105194912310021" and "校验位" in id_item_bad["verify"]

    # 8) 工商登记信息提取联系电话 + 微信转账卡片附带接收状态 + 微信改名保留 speaker
    biz = page(
        38,
        "business",
        [
            (0.1, 0.15, "测试工程有限公司", "", 0.5, 0.03),
            (0.1, 0.25, "法定代表人：王甲", "", 0.4, 0.025),
            (0.1, 0.35, "统一社会信用代码：91610000220523604B", "", 0.6, 0.025),
            (0.1, 0.45, "电话：C 029-86178686 更多电话150〉", "", 0.6, 0.025),
        ],
    )
    phone_it = next(i for i in biz["items"] if i["code"] == "phone")
    assert phone_it["text"] == "029-86178686"

    chat_tx = page(
        39,
        "chat",
        [
            (0.42, 0.15, "11:21", "", 0.10, 0.015),
            (0.35, 0.22, "¥500.00", "", 0.18, 0.022),
            (0.35, 0.25, "已被接收", "", 0.14, 0.020),
            (0.20, 0.35, "工地正在帮你办申报", "左侧", 0.45, 0.024),
        ],
    )
    tx_it = next(i for i in chat_tx["items"] if i["code"].startswith("transfer:"))
    assert "已被接收" in tx_it["text"] and len(tx_it["regions"]) == 2
    msg_it = next(i for i in chat_tx["items"] if i["code"].startswith("msg:"))
    c_chat = dict(docs=[chat_tx], confirmations=[], records=[])
    reading.apply(
        c_chat,
        dict(op="edit", doc=chat_tx["id"], id=msg_it["id"], title="行政 · 11:21", text="“工地正在帮你办申报”"),
        pack.load(),
        str,
    )
    assert msg_it["values"]["speaker"] == "左侧" and msg_it["values"]["speaker_label"] == "行政"


def run():
    a = page(
        1,
        "attendance",
        [
            (0.82, 0.02, "188%"),
            (0.2, 0.16, "所在班组：测试班组"),
            (0.1, 0.46, "考勤明细"),
            (0.6, 0.46, "2025年10月"),
            (0.1, 0.6, "2025年10月12日 18:38:27"),
            (0.75, 0.6, "出场"),
            (0.1, 0.70, "2025年10月12日 06:28:16"),
            (0.75, 0.70, "进场"),
        ],
    )
    item = a["items"][-1]
    assert item["values"]["events"] == [["06:28:16", "进场"], ["18:38:27", "出场"]]
    assert len(item["regions"]) == 4 and not any("%" in x["text"] for x in a["items"])
    b = page(
        2,
        "bank",
        [
            (0.1, 0.1, "+3,578.21"),
            (0.1, 0.2, "交易时间"),
            (0.1, 0.3, "交易金额"),
            (0.1, 0.4, "交易户名"),
            (0.1, 0.52, "对方户名"),
            (0.75, 0.2, "2025-10-04 12:03:59"),
            (0.7, 0.3, "3,578.21"),
            (0.7, 0.4, "张甲"),
            (0.55, 0.50, "测试服务有限公司"),
            (0.6, 0.53, "工资专户"),
        ],
    )
    assert b["items"][1]["text"] == "测试服务有限公司工资专户"
    assert b["items"][0]["values"]["amount"] == "3578.21" and len(b["items"]) == 2
    chat = page(
        3,
        "chat",
        [
            (0.08, 0.02, "15:32"),
            (0.4, 0.15, "14:31"),
            (0.2, 0.3, "请于今天", "左侧"),
            (0.2, 0.33, "提交材料", "左侧"),
            (0.7, 0.41, "好的", "右侧"),
        ],
    )
    assert (
        len(chat["items"]) == 2
        and chat["items"][0]["text"] == "“请于今天提交材料”"
        and chat["items"][1]["values"]["speaker"] == "右侧"
    )
    report = page(
        4,
        "report",
        [
            (0.1, 0.1, "DR检查报告单"),
            (0.1, 0.18, "姓名："),
            (0.35, 0.18, "张乙"),
            (0.6, 0.2, "检查日期：2025.10.12"),
            (0.1, 0.55, "打印时间：2025-11-01 14:03:00"),
        ],
    )
    report["spans"][2]["alternative"] = "张甲"
    evidence.refresh(report)
    idcard = page(5, "idfront", [(0.1, 0.2, "姓名 张甲")])
    c = dict(docs=[a, b, chat, report, idcard], confirmations=[], records=[])
    assert {i["topic"] for i in evidence.audit(c)} == {"姓名待核", "同日记录 · 2025-10-12"}

    def apply(op, **kw):
        reading.apply(c, dict(op=op, doc=report["id"], **kw), pack.load(), str)

    ids = [i["id"] for i in report["items"]]
    apply("confirm", ids=ids)
    assert not report["checked"] and report["items"][0]["verify"]
    try:
        apply("verify", id=ids[0])
    except ValueError:
        pass
    else:
        raise AssertionError("姓名不能批量确认")
    apply("edit", id=ids[0], title="报告姓名", text="张甲")
    assert len(evidence.audit(c)) == 1
    apply("ocr", page=0, lines={"S-4-3": "检查日期：2025.10.13"})
    assert not evidence.audit(c) and report["items"][0]["text"] == "张甲"
    apply("remove", id=ids[-1])
    apply("ocr", page=0, lines={"S-4-3": "检查日期：2025.10.14"})
    assert ids[-1] not in [i["id"] for i in report["items"]]
    dup = copy.deepcopy(b)
    dup["id"] = "E06"
    c["docs"].append(dup)
    assert [x["topic"] for x in evidence.audit(c)] == ["可能为同一笔交易"]
    test_certificate_duration_and_advice()
    test_chat_detection_generic_and_negatives()
    test_p0_hazards_and_audit_split()
    print("PASS 考勤配对、微信分侧、交易去重、姓名人工核实、同日关联、OCR 联动、证明时长/建议、通用名聊天分类及 P0 守卫全通过")


if __name__ == "__main__":
    run()
