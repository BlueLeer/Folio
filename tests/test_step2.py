"""第2步回归测试：流式 JSONL 推理容错、短信版面识别、会话级归组与全量窗口分批、群聊防串人、部分锚点失效重建。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from folio.ai import runner as ai_runner
from folio.reading import chat_summary
from folio.reading import evidence


def make_doc(eid, filename, spans, profile=None):
    doc = dict(
        id=eid,
        title=eid,
        filename=filename,
        pages=1,
        profile=profile,
        refs=[[eid, 0]],
        spans=spans,
        text=["\n".join(s["text"] for s in spans)],
        items=[],
        warnings=[],
        marks=[],
        ocr_ok=[],
        page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": len(spans)}],
    )
    if profile is None:
        doc["profile"] = evidence.detect(doc)
    evidence.refresh(doc)
    return doc


def test_streaming_runner_preserves_partial_results_on_timeout():
    """流式 JSONL 调度器在后续任务卡住超时时，必须完整保留已完成的任务结果。"""
    with TemporaryDirectory() as td:
        root = Path(td)
        venv_bin = root / ".venv-ai/bin"
        venv_bin.mkdir(parents=True)
        os.symlink(sys.executable, venv_bin / "python")
        model_dir = root / ".models/qwen"
        model_dir.mkdir(parents=True)
        (model_dir / "model.safetensors").write_bytes(b"stub")

        # 模拟 local_ai.py --stream：前 2 条立刻流式输出，第 3 条卡死超时
        (root / "local_ai.py").write_text(
            """
import json, sys, time
jobs = json.loads(sys.stdin.read())
for idx, job in enumerate(jobs):
    if idx < 2:
        print(json.dumps({"idx": idx, "ok": True, "result": {"got": job["k"]}}, ensure_ascii=False), flush=True)
    else:
        time.sleep(10)
""".strip()
            + "\n",
            encoding="utf-8",
        )

        orig_base = ai_runner.BASE
        try:
            ai_runner.BASE = root
            assert ai_runner.available()
            res = ai_runner.run_jobs(
                [{"k": "a"}, {"k": "b"}, {"k": "c"}],
                per_job_timeout=0.6,
                load_grace=2.0,
                total_timeout=3.0,
            )
            assert res == [{"got": "a"}, {"got": "b"}, {}], f"意外流式结果: {res}"
        finally:
            ai_runner.BASE = orig_base


def test_sms_detection_and_conversation_meta():
    """手机短信截图识别：命中 chat(sms)，不把网关号/短信字样/日期时间当正文，多行短信正文合并。"""
    spans = [
        dict(id="S1", box=[0.05, 0.008, 0.16, 0.016], page=0, text="中国电信", score=1.0),
        dict(id="S2", box=[0.78, 0.008, 0.16, 0.016], page=0, text="上午8:49", score=1.0),
        dict(id="S3", box=[0.26, 0.120, 0.48, 0.022], page=0, text="106851234567890", score=1.0),
        dict(id="S4", box=[0.46, 0.170, 0.08, 0.018], page=0, text="短信", score=1.0),
        dict(id="S5", box=[0.30, 0.192, 0.40, 0.018], page=0, text="5月17日周五 上午9:54", score=1.0),
        dict(id="S6", box=[0.08, 0.240, 0.62, 0.022], page=0, text="【渝快办】您好，您提交的劳资纠纷调解申请", score=1.0),
        dict(id="S7", box=[0.08, 0.266, 0.58, 0.022], page=0, text="已经受理，请保持电话畅通等待通知。", score=1.0),
    ]
    doc = make_doc("E66", "IMG_066.PNG", spans)
    assert doc["profile"] == "chat"
    assert doc["conversation"]["channel"] == "sms"
    assert doc["conversation"]["type"] == "sms"
    assert doc["conversation"]["title"] == "渝快办"
    msgs = [it for it in doc["items"] if str(it.get("code", "")).startswith("msg:")]
    assert len(msgs) == 1, f"短信应合并为1条消息，实际: {msgs}"
    assert "渝快办" in msgs[0]["text"] and "等待通知" in msgs[0]["text"]
    assert msgs[0]["values"]["speaker"] == "左侧"
    assert msgs[0]["values"]["time_label"] == "5月17日周五上午9:54"
    assert not any("106851234567890" in it["text"] or it["text"].strip("“”") == "短信" for it in msgs)


def test_conversation_grouping_and_group_chat_safety():
    """不同会话绝不混组；群聊中未确认同一发言人的左侧消息绝不盲目合并。"""
    # 会话 1：单聊 陈甲（2张图）
    d1 = make_doc(
        "E01",
        "1.png",
        [
            dict(id="D1-0", box=[0.36, 0.065, 0.28, 0.022], page=0, text="陈甲（财务）", score=1.0),
            dict(id="D1-1", box=[0.44, 0.18, 0.12, 0.018], page=0, text="昨天 10:00", score=1.0),
            dict(id="D1-2", box=[0.18, 0.28, 0.48, 0.022], page=0, text="五月份工资核算表我发你核对一下", score=1.0, bubble="左侧"),
        ],
        profile="chat",
    )
    d2 = make_doc(
        "E02",
        "2.png",
        [
            dict(id="D2-0", box=[0.36, 0.065, 0.28, 0.022], page=0, text="陈甲（财务）", score=1.0),
            dict(id="D2-1", box=[0.44, 0.18, 0.12, 0.018], page=0, text="10:05", score=1.0),
            dict(id="D2-2", box=[0.34, 0.28, 0.48, 0.022], page=0, text="里面少算了四月份的加班补贴费用", score=1.0, bubble="右侧"),
        ],
        profile="chat",
    )
    # 会话 2：群聊 工程部（5人），两条不同左侧发言人的消息
    d3 = make_doc(
        "E03",
        "3.png",
        [
            dict(id="D3-0", box=[0.30, 0.065, 0.40, 0.022], page=0, text="工程部项目群（5人）", score=1.0),
            dict(id="D3-1", box=[0.44, 0.18, 0.12, 0.018], page=0, text="上午9:10", score=1.0),
            dict(id="D3-2", box=[0.18, 0.26, 0.50, 0.022], page=0, text="今天上午十点全体到会议室开协调会", score=1.0, bubble="左侧"),
            dict(id="D3-3", box=[0.18, 0.40, 0.52, 0.022], page=0, text="我这边去现场验收暂时无法按时参加", score=1.0, bubble="左侧"),
        ],
        profile="chat",
    )
    case = dict(docs=[d1, d2, d3], confirmations=[], records=[])
    convs = chat_summary.group_conversations(case)
    assert len(convs) == 2
    assert convs[0]["type"] == "direct" and convs[0]["docs"] == ["E01", "E02"]
    assert convs[1]["type"] == "group" and convs[1]["docs"] == ["E03"]

    # 群聊中模型企图把两条未标发言人的左侧消息合并成一条 claim → 必须拆成仅保留第1条，绝不串人
    grp_msgs = convs[1]["messages"]
    assert len(grp_msgs) == 2
    built_grp = chat_summary.validate_and_build(
        grp_msgs,
        {"claims": [{"ids": [1, 2], "kind": "自述", "topic": "提及上午十点开协调会且去现场验收"}]},
        conversation_type="group",
        conversation_id=convs[1]["id"],
        conversation_title=convs[1]["title"],
        id_field="conv_num",
    )
    assert len(built_grp) == 1
    assert len(built_grp[0]["anchors"]) == 1

    # 跨会话编号绝不合并
    mixed = [convs[0]["messages"][0], convs[1]["messages"][0]]
    mixed_built = chat_summary.validate_and_build(
        mixed,
        {"claims": [{"ids": [mixed[0]["num"], mixed[1]["num"]], "kind": "自述", "topic": "合并不同会话"}]},
        id_field="num",
    )
    assert all(len({a["doc"] for a in cl["anchors"]}) == 1 for cl in mixed_built)


    # 2) 单聊底部输入框 '@' 图标与邮箱地址不得误判为群聊，且 OCR 1-2 字标题抖动应自动归并
    d4 = make_doc(
        "E04",
        "4.png",
        [
            dict(id="D4-0", box=[0.30, 0.065, 0.40, 0.022], page=0, text="林某（项目经理）", score=1.0),
            dict(id="D4-1", box=[0.20, 0.30, 0.55, 0.022], page=0, text="资料请发到 finance@example.com 邮箱", score=1.0, bubble="左侧"),
            dict(id="D4-2", box=[0.85, 0.94, 0.05, 0.020], page=0, text="@", score=1.0),
        ],
        profile="chat",
    )
    d5 = make_doc(
        "E05",
        "5.png",
        [
            dict(id="D5-0", box=[0.30, 0.065, 0.40, 0.022], page=0, text="林某（项目经理）", score=1.0),
            dict(id="D5-1", box=[0.20, 0.30, 0.55, 0.022], page=0, text="下午两点把盖章扫描件发给我", score=1.0, bubble="左侧"),
        ],
        profile="chat",
    )
    d6 = make_doc(
        "E06",
        "6.png",
        [
            dict(id="D6-0", box=[0.30, 0.065, 0.40, 0.022], page=0, text="林某（项日经理）", score=1.0),
            dict(id="D6-1", box=[0.30, 0.30, 0.55, 0.022], page=0, text="已经扫描完成马上发送", score=1.0, bubble="右侧"),
        ],
        profile="chat",
    )
    assert d4["conversation"]["type"] == "direct", "邮箱与输入栏@图标不得误判为群聊"
    convs_fuzzy = chat_summary.group_conversations(dict(docs=[d4, d5, d6], confirmations=[], records=[]))
    assert len(convs_fuzzy) == 1 and convs_fuzzy[0]["docs"] == ["E04", "E05", "E06"]
    assert convs_fuzzy[0]["title"] == "林某（项目经理）"


def test_window_batches_full_coverage_and_strict_batch_id_validation():
    """取消 [:40] 硬截断：55条消息全量覆盖，且每批严格拒绝本批之外的编号。"""
    msgs = [
        dict(
            num=i,
            conv_num=i,
            doc=f"E{i:02d}",
            title=f"微信 · E{i:02d}",
            page=0,
            item=f"it-{i}",
            speaker="右侧",
            speaker_label="",
            time_label="",
            text=f"第{i}条实质性工作沟通记录，说明项目进度及工资结算相关事项",
            key=True,
            sids=[f"S-{i}"],
            regions=[[0.2, 0.2, 0.5, 0.03]],
            conversation_key="wechat:test",
            conversation_title="测试会话",
            conversation_type="direct",
        )
        for i in range(1, 56)
    ]
    batches = chat_summary.window_batches(msgs, max_msgs=20, max_chars=2200, overlap=2)
    assert len(batches) >= 3
    covered = {m["conv_num"] for b in batches for m in b}
    assert covered == set(range(1, 56)), "必须覆盖第1到第55条全部消息，不得截断尾部"

    # 仅给第1批（含 1..20）传入模型越界返回的 id=21 → 必须被拒绝
    first_batch = batches[0]
    first_nums = {m["conv_num"] for m in first_batch}
    out_of_batch = max(first_nums) + 1
    res = chat_summary.validate_and_build(
        first_batch,
        {"claims": [{"ids": [out_of_batch], "kind": "自述", "topic": "说明项目进度及工资结算相关事项"}]},
        id_field="conv_num",
    )
    assert res == [], "不得接受当前批次之外的编号"


def test_partial_anchor_invalidation_rebuilds_text():
    """多锚点摘要删掉其中1条原话后，必须用剩余有效原话重建，绝不残留已删内容。"""
    d1 = make_doc(
        "E10",
        "c1.png",
        [
            dict(id="A1", box=[0.36, 0.065, 0.28, 0.022], page=0, text="李乙", score=1.0),
            dict(id="A2", box=[0.30, 0.24, 0.52, 0.022], page=0, text="三月份绩效奖金公司尚未发放完毕", score=1.0, bubble="右侧"),
            dict(id="A3", box=[0.30, 0.36, 0.52, 0.022], page=0, text="另外四月份差旅报销单已经提交财务", score=1.0, bubble="右侧"),
        ],
        profile="chat",
    )
    case = dict(docs=[d1], confirmations=[], records=[])
    msgs = chat_summary.collect_messages(case)
    assert len(msgs) == 2
    built = chat_summary.validate_and_build(
        msgs,
        {"claims": [{"ids": [1, 2], "kind": "自述", "topic": "称三月绩效奖金尚未发放且四月差旅报销单已提交财务"}]},
        id_field="num",
    )
    assert len(built) == 1 and len(built[0]["anchors"]) == 2
    case["chat_claims"] = built

    # 删除第一条消息（三月份绩效奖金）
    d1["items"] = [it for it in d1["items"] if "绩效奖金" not in it["text"]]
    live = chat_summary.live_claims(case)
    assert len(live) == 1
    assert live[0]["guard_reason"] == "partial_anchor_invalidated"
    assert "绩效奖金" not in live[0]["text"], f"已删除消息的文本不得残留在摘要中: {live[0]['text']}"
    assert "差旅报销单" in live[0]["text"]
    assert len(live[0]["anchors"]) == 1

    # 再改写第二条消息正文 → 剩余锚点也失效，整条摘要剔除
    d1["items"][0]["values"]["message"] = "已改为完全不同的文本"
    d1["items"][0]["text"] = "“已改为完全不同的文本”"
    assert chat_summary.live_claims(case) == []


def test_audit_claims_balanced_display_across_many_conversations():
    """多会话大卷在前台核查区应按会话轮询均衡展示，且不超过上限。"""
    docs = []
    claims = []
    for c_idx in range(6):
        eid = f"E{c_idx + 1:02d}"
        d = make_doc(
            eid,
            f"conv_{c_idx}.png",
            [
                dict(id=f"H-{c_idx}", box=[0.36, 0.065, 0.28, 0.022], page=0, text=f"联系人{c_idx}", score=1.0),
                dict(id=f"M1-{c_idx}", box=[0.20, 0.25, 0.55, 0.022], page=0, text=f"会话{c_idx}第一条重要沟通陈述记录内容", score=1.0, bubble="左侧"),
                dict(id=f"M2-{c_idx}", box=[0.20, 0.38, 0.55, 0.022], page=0, text=f"会话{c_idx}第二条重要沟通陈述记录内容", score=1.0, bubble="左侧"),
                dict(id=f"M3-{c_idx}", box=[0.20, 0.51, 0.55, 0.022], page=0, text=f"会话{c_idx}第三条重要沟通陈述记录内容", score=1.0, bubble="左侧"),
            ],
            profile="chat",
        )
        docs.append(d)
        for it in d["items"]:
            if not str(it.get("code", "")).startswith("msg:"):
                continue
            claims.append(
                dict(
                    id=f"cl-{it['id']}",
                    conversation_id=f"C-{c_idx}",
                    conversation_title=f"联系人{c_idx}",
                    conversation_type="direct",
                    speaker="左侧",
                    kind="自述",
                    topic="左侧自述",
                    text=f"左侧发言者称：{it['text']}。待核。",
                    unknown="待核。",
                    fallback=True,
                    guard_reason="test",
                    anchors=[
                        dict(
                            doc=eid,
                            page=0,
                            item=it["id"],
                            title=d["title"],
                            speaker="左侧",
                            time_label="",
                            sids=it["sids"],
                            regions=it["regions"],
                            quote=it["values"]["message"],
                        )
                    ],
                )
            )
    case = dict(docs=docs, chat_claims=claims, confirmations=[], records=[])
    shown = chat_summary.audit_claims(case, max_display=12)
    assert len(shown) == 12
    assert all(x["show_conv"] for x in shown)
    # 6 个会话应各展示 2 条，绝不被前 2 个会话垄断
    counts = {}
    for x in shown:
        counts[x["conversation_id"]] = counts.get(x["conversation_id"], 0) + 1
    assert counts == {f"C-{i}": 2 for i in range(6)}, f"应均衡覆盖全部6个会话，实际: {counts}"


if __name__ == "__main__":
    test_streaming_runner_preserves_partial_results_on_timeout()
    test_sms_detection_and_conversation_meta()
    test_conversation_grouping_and_group_chat_safety()
    test_window_batches_full_coverage_and_strict_batch_id_validation()
    test_partial_anchor_invalidation_rebuilds_text()
    test_audit_claims_balanced_display_across_many_conversations()
    print("PASS 第2步回归测试全通过（流式超时保留、短信识别、会话归组与群聊防串人、全量分批、部分锚点重建、多会话均衡展示）")
