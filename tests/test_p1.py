"""P1 回归测试：PDF 原生文字层三级分流、可追溯聊天陈述梳理（含防幻觉铁闸）、未覆盖高价值行检测。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

from pathlib import Path
from tempfile import TemporaryDirectory
import pypdfium2 as pdf

from folio.ingest import scanner as ingest
from folio.reading import evidence
from folio.reading import chat_summary


def make_chat_doc(eid, filename, rows):
    spans = []
    for j, (x, y, text, side) in enumerate(rows):
        w = 0.10 if not side else 0.45
        spans.append(
            dict(
                id=f"S-{eid}-{j}",
                box=[x, y, w, 0.025],
                page=0,
                text=text,
                score=1.0,
                bubble=side,
            )
        )
    doc = dict(
        id=eid,
        title="微信 · " + eid,
        filename=filename,
        pages=1,
        profile="chat",
        refs=[[eid, 0]],
        spans=spans,
        text=["\n".join(s["text"] for s in spans)],
        items=[],
        warnings=[],
        marks=[],
        ocr_ok=[],
        page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": len(spans)}],
    )
    evidence.refresh(doc)
    return doc


def test_pdf_text_layer_routing():
    # 1) 图片型模拟 PDF 必须识别为需要 OCR（large_image），走 Apple Vision
    sample_img_pdf = sorted(Path("samples").glob("*.pdf"))[0]
    with TemporaryDirectory() as td:
        prs, spans, _ = ingest.scan(sample_img_pdf, Path(td))
        assert prs and all(pr.get("source_mode") == "ocr" for pr in prs)
        assert spans and all(s["engine"] == ingest.OCR_ENGINE for s in spans)

    # 2) 真实电子中文 PDF 应直接走原生文字层，无需 OCR，且每条 span 带合法归一化坐标
    report_pdf = Path("../律师办案助手调研报告.pdf")
    if report_pdf.exists():
        with TemporaryDirectory() as td:
            # 抽第 1 页成独立临时 PDF 加速测试
            one_page = Path(td) / "electronic.pdf"
            with pdf.PdfDocument(report_pdf) as src, pdf.PdfDocument.new() as out:
                out.import_pages(src, pages=[0])
                out.save(one_page)
            prs, spans, _ = ingest.scan(one_page, Path(td))
            assert len(prs) == 1 and prs[0]["source_mode"] == "text_layer" and prs[0]["status"] == "parsed"
            assert len(spans) >= 20
            assert all(s["engine"] == ingest.PDF_TEXT_ENGINE for s in spans)
            assert all(
                s["box"] and 0 <= s["box"][0] <= 1 and 0 <= s["box"][1] <= 1 and s["box"][2] > 0 and s["box"][3] > 0
                for s in spans
            )
            assert any("律师办案助手" in s["text"] for s in spans)

    # 3) 乱码/控制字符文本质量判据直接拒绝原生文字层
    assert not ingest.is_clean_text_layer("\x00\x01\x02乱码\x07\x08测试" * 5)
    assert ingest.is_clean_text_layer("本合同由甲方与乙方于2026年10月1日签订，总价款人民币十万元整。")


def test_chat_summary_guards_and_cross_doc_anchors():
    e04 = make_chat_doc(
        "E04",
        "IMG_004.jpg",
        [
            (0.45, 0.20, "10:15", ""),
            (0.20, 0.28, "工地这边已经在帮你办理申报了", "左侧"),
            (0.60, 0.36, "好的谢谢", "右侧"),
        ],
    )
    e05 = make_chat_doc(
        "E05",
        "IMG_005.jpg",
        [
            (0.45, 0.20, "9月20日 14:30", ""),
            (0.18, 0.30, "我昨天干活时被石头砸伤了手指", "右侧"),
            (0.18, 0.33, "麻烦请公司帮忙申报工伤", "右侧"),
            (0.20, 0.45, "工资和报销款目前还没有收到", "右侧"),
        ],
    )
    case = dict(docs=[e04, e05], confirmations=[], records=[])
    msgs = chat_summary.collect_messages(case)
    assert len(msgs) == 4

    # 1) 受控模型合法输出：应保留跨图锚点、规范化字段、强制以真实气泡侧别为准（纠正模型错写侧别）
    raw_ok = {
        "claims": [
            {
                "ids": ["3"],  # 字符串编号应被 autofix 转为 int
                "speaker": "张三",  # 模型越权填人名，程序应强制改回真实气泡侧别“右侧”
                "kind": "陈述",  # 同义词应规范化为“自述”
                "topic": "称干活时被石头砸伤手指并请求公司申报工伤",
                "unknown": "尚未提供医院证明",  # 模拟小模型胡编跨材料事实，程序应忽略并改用标准待核提示
            },
            {
                "ids": [1],
                "speaker": "左侧",
                "kind": "办理中",
                "topic": "提及工地正在办理申报",
                "unknown": "办理进度及结果待核",
            },
        ]
    }
    claims = chat_summary.validate_and_build(msgs, raw_ok)
    assert len(claims) == 2
    assert claims[0]["speaker"] == "右侧" and claims[0]["kind"] == "自述"
    assert "尚未提供医院证明" not in claims[0]["text"] and "待核" in claims[0]["text"]
    assert claims[0]["anchors"][0]["doc"] == "E05" and claims[0]["anchors"][0]["sids"]
    assert claims[1]["speaker"] == "左侧" and claims[1]["anchors"][0]["doc"] == "E04"
    assert not claims[0]["fallback"]

    # 2) 防升级定性铁闸：把“自述/请求/办理中”升级为“已证实/已办成/构成工伤” → 拦截并回退原话
    raw_upgrade = {
        "claims": [
            {
                "ids": [3],
                "speaker": "右侧",
                "kind": "自述",
                "topic": "已证实干活时砸伤手指构成工伤",
            },
            {
                "ids": [1],
                "speaker": "左侧",
                "kind": "办理中",
                "topic": "工地已办成申报手续",
            },
        ]
    }
    guarded = chat_summary.validate_and_build(msgs, raw_upgrade)
    assert len(guarded) == 2
    assert all(x["fallback"] for x in guarded)
    assert all("已证实" not in x["text"] and "已办成" not in x["text"] and "构成工伤" not in x["text"] for x in guarded)

    # 3) 防删字改义铁闸：原话“还没有收到”，模型丢掉否定词写成“已收到工资和报销款” → 拦截并回退原话
    raw_neg_drop = {
        "claims": [
            {
                "ids": [4],
                "speaker": "右侧",
                "kind": "自述",
                "topic": "称工资和报销款已经收到",
            }
        ]
    }
    neg_guarded = chat_summary.validate_and_build(msgs, raw_neg_drop)
    assert len(neg_guarded) == 1 and neg_guarded[0]["fallback"]
    assert "还没有收到" in neg_guarded[0]["text"]

    # 4) 越界编号 / 混用左右侧编号 → 拒绝非法条目或拆离，绝不串侧
    raw_bad = {
        "claims": [
            {"ids": [99], "speaker": "右侧", "kind": "自述", "topic": "不存在的消息"},
            {"ids": [1, 3], "speaker": "右侧", "kind": "自述", "topic": "左右混写"},
        ]
    }
    bad_res = chat_summary.validate_and_build(msgs, raw_bad)
    assert all(len({a["speaker"] for a in c_["anchors"]}) == 1 for c_ in bad_res)

    # 4b) 覆盖守卫：模型只选了 1 条时，未被覆盖的关键原话应自动补齐，绝不漏掉核心陈述
    partial = chat_summary.validate_and_build(msgs, {"claims": [{"ids": [1], "speaker": "左侧", "kind": "办理中", "topic": "提及正在办理申报"}]})
    backfilled = chat_summary.ensure_key_coverage(msgs, partial)
    assert len(backfilled) >= 2
    assert any(a["doc"] == "E05" for cl in backfilled for a in cl["anchors"])

    # 5) 模型超时/无效 JSON → 安全回退为规则级原话陈述，且写入 case 后能在 audit 中逐条点回原文
    fb = chat_summary.summarize(case, use_ai=False)
    assert len(fb) >= 2
    case["chat_claims"] = fb
    checks = evidence.audit(case)
    chat_checks = [x for x in checks if x["topic"].startswith("聊天陈述")]
    assert len(chat_checks) >= 2
    assert all(x["targets"] and x["targets"][0]["doc"] in ("E04", "E05") for x in chat_checks)

    # 6) 删除原消息后，失效的 chat_claims 在 audit 中不得继续展示脏引用
    target_doc = next(d for d in case["docs"] if d["id"] == "E04")
    target_doc["items"] = [i for i in target_doc["items"] if "办理申报" not in i["text"]]
    checks_after = [x for x in evidence.audit(case) if x["topic"].startswith("聊天陈述")]
    assert not any(t["doc"] == "E04" for x in checks_after for t in x["targets"])


def test_uncovered_high_value_spans():
    # 银行截图存在一条未进入模板提取的重要附注（含否定词与金额）
    spans = [
        dict(id="S-1-0", box=[0.05, 0.02, 0.10, 0.015], page=0, text="10:12", score=1),
        dict(id="S-1-1", box=[0.10, 0.10, 0.25, 0.03], page=0, text="+15,000.00", score=1),
        dict(id="S-1-2", box=[0.10, 0.20, 0.15, 0.02], page=0, text="交易时间", score=1),
        dict(id="S-1-3", box=[0.65, 0.20, 0.25, 0.02], page=0, text="2026-09-20 14:30:12", score=1),
        dict(id="S-1-4", box=[0.10, 0.30, 0.15, 0.02], page=0, text="交易金额", score=1),
        dict(id="S-1-5", box=[0.65, 0.30, 0.20, 0.02], page=0, text="15,000.00", score=1),
        dict(id="S-1-5b", box=[0.10, 0.42, 0.30, 0.02], page=0, text="余额：25,000.00", score=1),
        dict(id="S-1-5c", box=[0.65, 0.50, 0.20, 0.02], page=0, text="15,000.00", score=1),
        dict(id="S-1-6", box=[0.10, 0.72, 0.75, 0.025], page=0, text="备注：尚欠尾款8,500.00元未支付", score=1),
        dict(id="S-1-7", box=[0.45, 0.96, 0.10, 0.015], page=0, text="第1页", score=1),
    ]
    doc = dict(
        id="E90",
        title="银行",
        filename="bank.jpg",
        pages=1,
        profile="bank",
        refs=[["90", 0]],
        spans=spans,
        text=["\n".join(s["text"] for s in spans)],
        items=[],
        warnings=[],
        marks=[],
        ocr_ok=[],
        page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": len(spans)}],
    )
    evidence.refresh(doc)
    assert "S-1-6" in doc.get("uncovered_spans", [])
    assert "S-1-5b" not in doc.get("uncovered_spans", [])
    assert "S-1-5c" not in doc.get("uncovered_spans", [])
    assert "S-1-0" not in doc.get("uncovered_spans", [])
    assert "S-1-7" not in doc.get("uncovered_spans", [])
    assert any("未进入提取事实" in w for w in doc["warnings"])


if __name__ == "__main__":
    test_pdf_text_layer_routing()
    test_chat_summary_guards_and_cross_doc_anchors()
    test_uncovered_high_value_spans()
    print("PASS P1 全部测试通过（PDF原生文字层三级分流、可追溯聊天陈述铁闸、未覆盖高价值行提示）")
