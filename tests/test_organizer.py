"""材料目录提效与自上而下智能整理回归测试（全部使用合成样例，绝不接触真实案卷）。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
import json
import tempfile
from pathlib import Path
from unittest import mock

import app as app_mod
from folio.facts import case_facts
from folio.trust import coverage
from folio.deliverables import deliverables
from folio.reading import evidence
from folio.trust import ledger
from folio.reading import organizer
from folio.classic import pack as pack_mod
from folio.reading import reading
from folio.reading import reorganize
from folio.trust import snapshot


def _make_span(sid, page, text, box=None, score=0.95):
    return dict(
        id=sid,
        page=page,
        text=text,
        box=box or [0.08, 0.12, 0.80, 0.05],
        engine="vision",
        score=score,
        origin="top-left",
    )


def _make_doc(
    eid,
    filename,
    title,
    category,
    lines,
    *,
    profile=None,
    blind_regions=None,
    footer_num=None,
    score=0.95,
    sha=None,
    items=None,
):
    spans = []
    for idx, ln in enumerate(lines):
        spans.append(
            _make_span(
                f"{eid}-S{idx + 1}",
                0,
                ln,
                box=[0.08, min(0.75, 0.1 + idx * 0.08), 0.80, 0.05],
                score=score,
            )
        )
    if footer_num is not None:
        spans.append(_make_span(f"{eid}-PF", 0, str(footer_num), box=[0.46, 0.88, 0.06, 0.03], score=0.96))
    text = "\n".join(s["text"] for s in spans)
    doc = dict(
        id=eid,
        sha=sha or f"sha-{eid}",
        filename=filename,
        title=title,
        category=category,
        kind="合同" if category == "合同材料" else "其他",
        refs=[[f"SRC-{eid}", 0]],
        pages=1,
        page_records=[dict(page=0, status="parsed", span_count=len(spans), reason="")],
        spans=spans,
        text=[text],
        items=items or [],
        marks=[],
        ocr_ok=[],
        warnings=[],
        checked=False,
        doubtful=False,
        ignored=False,
        profile=profile,
        seller="",
        buyer="",
        order="",
        date="",
        amount="",
        note="",
        page=0,
        box=None,
        initial={},
    )
    if blind_regions:
        doc["blind_regions"] = blind_regions
    return doc


def _build_synthetic_case():
    docs = [
        # 故意打乱且令第 3 页（第一条）无页脚数字，验证锚点插值排序！
        _make_doc(
            "E01",
            "IMG_9004.JPG",
            "IMG_9004",
            "合同材料",
            ["第六条 劳动报酬：甲方每月支付基本工资 8000 元。", "第七条 社会保险按国家规定缴纳。"],
            footer_num=6,
            blind_regions=[dict(id="BR-1", page=0, box=[0.6, 0.6, 0.2, 0.1], raw_text="", reason="手写批注")],
        ),
        _make_doc(
            "E02",
            "IMG_9001.JPG",
            "IMG_9001",
            "合同材料",
            ["劳动合同书", "甲方：星辰测试科技有限公司", "乙方：张样本 身份证号 110101 19900101 1234"],
        ),
        _make_doc(
            "E03",
            "IMG_9002.JPG",
            "IMG_9002",
            "合同材料",
            ["第一条 合同期限自2024年1月1日至2026年12月31日。", "第二条 工作内容和工作地点为研发部。"],
            # 无印刷页码！但应在页码 2 之后、页码 6（第六条）之前
        ),
        _make_doc(
            "E04",
            "IMG_9001B.JPG",
            "IMG_9001B",
            "合同材料",
            ["签订劳动合同注意事项：请双方仔细阅读本合同全部条款。"],
            footer_num=2,
        ),
        _make_doc(
            "E10",
            "2.JPG",
            "2",
            "合同材料",
            ["本人已收到劳动合同书及相关通知书文本一份。", "乙方（签字）：张样本"],
            # 含“通知书”字样但实为合同尾页签收页，不得被误判为独立通知书！
        ),
        _make_doc(
            "E05",
            "通知书_清晰.PNG",
            "解除劳动合同通知书",
            "其他材料",
            ["关于解除劳动合同关系的通知书", "张样本：因岗位调整协商未果，自2025年6月1日解除劳动合同，结算工资 12000 元。联系电话 138 0013 8000。"],
            score=0.97,
        ),
        _make_doc(
            "E06",
            "通知书_重复完全一致.PNG",
            "通知书_重复完全一致",
            "其他材料",
            ["关于解除劳动合同关系的通知书", "张样本：因岗位调整协商未果，自2025年6月1日解除劳动合同，结算工资 12000 元。联系电话 138 0013 8000。"],
            score=0.61,
        ),
        _make_doc(
            "E11",
            "通知书_差金额.PNG",
            "通知书_差金额",
            "其他材料",
            ["关于解除劳动合同关系的通知书", "张样本：因岗位调整协商未果，自2025年6月1日解除劳动合同，结算工资 15000 元。联系电话 138 0013 8000。"],
            score=0.92,
        ),
        _make_doc(
            "E07",
            "调岗通知.PNG",
            "岗位调整通知书",
            "其他材料",
            ["岗位调整通知书", "现通知张样本自2025年5月10日起调整至新岗位，请于三日内报到。"],
        ),
        _make_doc(
            "E08",
            "空白噪点.PNG",
            "空白噪点",
            "其他材料",
            ["."],
            score=0.2,
        ),
        _make_doc(
            "E09",
            "5-28月度培训.PNG",
            "5-28月度培训",
            "沟通记录",
            ["全体同事大家好，本周五下午三点开展月度培训和羽毛球团建活动，请自愿报名参加。"],
            profile="chat",
        ),
    ]
    sources = [dict(id=f"SRC-{d['id']}", filename=d["filename"], sha=d["sha"], pages=1) for d in docs]
    case = dict(
        id="0" * 32,
        name="张样本与星辰测试科技有限公司劳动争议",
        brief="代理劳动者张样本，核心争议为星辰测试科技有限公司单方调岗及解除劳动合同，涉及工资 8000 元及结算 12000 元。",
        created="12-30 00:00",
        version=1,
        demo=False,
        pack=pack_mod.DEFAULT,
        sources=sources,
        docs=docs,
        records=[],
        confirmations=[],
        custom_groups=["张样本专属分类"],
        exports={},
    )
    return reading.prepare(case)


def test_custom_groups_batch_move_and_atomic_undo():
    c = _build_synthetic_case()
    reading.apply(c, dict(op="group_op", action="create", name="人事与通知"), None, lambda x: x)
    groups = reading.case_groups(c)
    assert "人事与通知" in groups and groups[-1] == "其他材料"

    # 含冒号分类名也合法（前端通过 data-cat 而非冒号拆分传递）
    reading.apply(c, dict(op="batch_move", docs=["E05", "E07"], category="合同:补充通知"), None, lambda x: x)
    assert reading.get(c["docs"], "E05")["category"] == "合同:补充通知"

    # 原子批量撤销 restore_categories
    reading.apply(
        c,
        dict(
            op="restore_categories",
            items=[
                dict(doc="E05", category="其他材料", manual=False),
                dict(doc="E07", category="其他材料", manual=False),
            ],
            remove_empty_groups=["合同:补充通知"],
        ),
        None,
        lambda x: x,
    )
    assert reading.get(c["docs"], "E05")["category"] == "其他材料"
    assert "合同:补充通知" not in c["custom_groups"]


def test_multi_merge_chat_rebind_ledger_and_split():
    c = _build_synthetic_case()
    # 模拟银行交易与聊天转账凭证用于测试混合合并 + 稳定 voucher_id
    d_bank = _make_doc(
        "E20",
        "银行回单.PNG",
        "银行回单",
        "收付款记录",
        ["银行电子回单 交易流水号 REF998877 金额 5000.00 元 2025-05-01"],
        profile="bank",
        items=[
            dict(
                id="IT-BANK-1",
                code="transaction:1",
                title="转账入账",
                text="2025-05-01 转账 5000 元",
                page=0,
                box=[0.1, 0.1, 0.5, 0.1],
                sids=["E20-S1"],
                status="pending",
                values=dict(amount="5000.00", date="2025-05-01", direction="入账", counterparty="星辰测试科技有限公司"),
            )
        ],
    )
    d_chat = _make_doc(
        "E21",
        "聊天转账.PNG",
        "聊天转账",
        "沟通记录",
        ["微信转账 3000 元 2025-05-02"],
        profile="chat",
        items=[
            dict(
                id="IT-CHAT-1",
                code="msg:1",
                title="右侧消息",
                text="我转你 3000 元",
                page=0,
                box=[0.1, 0.1, 0.5, 0.1],
                sids=["E21-S1"],
                status="pending",
                values=dict(amount="3000.00", date="2025-05-02", direction="入账", speaker="右侧", message="我转你 3000 元"),
            )
        ],
    )
    c["docs"].extend([d_bank, d_chat])
    c["sources"].extend([
        dict(id="SRC-E20", filename="银行回单.PNG", sha="sha-E20", pages=1),
        dict(id="SRC-E21", filename="聊天转账.PNG", sha="sha-E21", pages=1),
    ])
    c["chat_claims"] = [
        dict(
            id="CL1",
            conversation_id="C1",
            topic="转账沟通",
            anchors=[dict(doc="E21", item="IT-CHAT-1", page=0, sids=["E21-S1"])],
        )
    ]

    led_before = ledger.build_ledger(c)
    bank_vid_before = led_before["transaction_refs"][0]["voucher_id"]
    chat_vid_before = led_before["stmt_only_vouchers"][0]["voucher_id"]

    # 将银行回单(首件)与聊天截图(后件)合并：离线台账必须按原件页区分 stmt_only，且 voucher_id 保持不变！
    reading.apply(c, dict(op="merge", docs=["E20", "E21"], title="混合收款材料", category="收付款记录"), None, lambda x: x)
    led_after = ledger.build_ledger(c)
    assert len(led_after["transaction_refs"]) == 1 and led_after["transaction_refs"][0]["voucher_id"] == bank_vid_before
    assert len(led_after["stmt_only_vouchers"]) == 1 and led_after["stmt_only_vouchers"][0]["voucher_id"] == chat_vid_before
    # chat_claims 锚点应已重绑到 E20 第 1 页
    assert c["chat_claims"][0]["anchors"][0]["doc"] == "E20"
    assert c["chat_claims"][0]["anchors"][0]["page"] == 1

    # 2) 验证混合合并后 chat_summary.live_claims 仍保留被并入银行回单内的聊天陈述
    from folio.reading import chat_summary
    live = chat_summary.live_claims(c)
    assert len(live) >= 1 and live[0]["anchors"][0]["doc"] == "E20"

    # 3) 拆分后 profile 按页恢复，且忽略状态与排除状态被新拆出件继承
    reading.apply(c, dict(op="split", doc="E20", at=1, title="拆出的聊天转账"), None, lambda x: x)
    split_chat = next(x for x in c["docs"] if x["title"] == "拆出的聊天转账")
    assert split_chat["profile"] == "chat"

    # 4) 验证合并纳入组(G01)与排除组(G02)时被默认拦截，防止已排除页面静默回到对外目录；
    #    同状态跨组局部合并不牵连未选成员 C！
    c["evidence_groups"] = [
        dict(gid="G01", title="纳入组", category="合同材料", docs=["E02"], form="", purpose="合同主件", note="", excluded=False),
        dict(gid="G02", title="排除组", category="其他材料", docs=["E03", "E04"], form="", purpose="排除备注", note="", excluded=True),
    ]
    try:
        reading.apply(c, dict(op="merge", docs=["E02", "E03"], title="跨排除态合并", category="合同材料"), None, lambda x: x)
        raise AssertionError("不得静默把排除组成员合并进纳入组")
    except ValueError:
        pass
    c["evidence_groups"][1]["excluded"] = False
    reading.apply(c, dict(op="merge", docs=["E02", "E03"], title="局部合并", category="合同材料"), None, lambda x: x)
    g01 = next(g for g in c["evidence_groups"] if g["gid"] == "G01")
    g02 = next(g for g in c["evidence_groups"] if g["gid"] == "G02")
    assert "E04" not in g01["docs"] and g02["docs"] == ["E04"]

    # 4b) 验证拆分继承 ignored 与 evidence_excluded 状态
    c["evidence_excluded"] = [dict(doc_id="E02", reason="手动排除测试")]
    reading.apply(c, dict(op="ignore", doc="E02", ignored=True, reason="忽略测试"), None, lambda x: x)
    reading.apply(c, dict(op="split", doc="E02", at=1, title="拆分继承件"), None, lambda x: x)
    sp_doc = next(x for x in c["docs"] if x["title"] == "拆分继承件")
    assert sp_doc["ignored"] is True
    assert any(ex["doc_id"] == sp_doc["id"] for ex in c["evidence_excluded"])

    # 5) 忽略材料禁止直接合并
    reading.apply(c, dict(op="ignore", doc="E08", ignored=True), None, lambda x: x)
    try:
        reading.apply(c, dict(op="merge", docs=["E04", "E08"]), None, lambda x: x)
        raise AssertionError("不得直接合并已忽略材料")
    except ValueError:
        pass

    # 6) 历史 V-DOC-* 台账侧车平滑兼容新 V-SRC-*，且编辑/更新旧分配时清理旧别名绝不翻倍叠加！
    old_tx_id = f"TX-{ledger._short_hash(['V-DOC-E99-IT-BANK-1'])[:10]}"
    old_state = dict(
        schema=ledger.SCHEMA_VERSION,
        pair_decisions={
            "PAIR-OLD": dict(
                pair_key="PAIR-OLD",
                vouchers=["V-DOC-E99-IT-BANK-1", "V-DOC-E98-IT-OTHER"],
                decision="same_tx",
                reason="旧同笔裁决",
                at="2026-12-29",
            )
        },
        allocations=[
            dict(
                allocation_id="AL-LEGACY",
                transaction_id=old_tx_id,
                obligation_id="OB-1",
                amount_fen=300000,
                note="旧台账分配",
                at="2026-12-29",
            )
        ],
        obligations_custom=[dict(obligation_id="OB-1", title="旧合同义务", agreed_fen=500000)],
        history=[],
    )
    # 即使旧凭证号用的是另一个旧 doc_id(E99)，凭借 pair_decisions + item_id 尾缀也能映射并可编辑不翻倍！
    led_legacy = ledger.build_ledger(c, ledger_state=old_state)
    new_tx_id = led_legacy["transactions"][0]["transaction_id"]
    led_edited = ledger.apply_ledger_op(
        c,
        dict(op="set_allocation", transaction_id=new_tx_id, obligation_id="OB-1", amount_fen=400000),
        ledger_state=old_state,
    )
    assert len(led_edited["allocations"]) == 1 and led_edited["allocations"][0]["amount_fen"] == 400000
    led_removed = ledger.apply_ledger_op(
        c,
        dict(op="remove_allocation", transaction_id=new_tx_id, obligation_id="OB-1"),
        ledger_state=old_state,
    )
    assert len(led_removed["allocations"]) == 0


def test_deliverables_preserve_custom_groups_across_temp_ignore_and_unique_gid():
    c = _build_synthetic_case()
    # 先自定义两个证据组并填写人工证明目的
    c["evidence_groups"] = [
        dict(gid="G01", title="人工编辑通知组", category="其他材料", docs=["E05"], form="原件", purpose="证明解除时间节点", note="内部备注", excluded=False),
        dict(gid="G02", title="人工编辑调岗组", category="其他材料", docs=["E07"], form="原件", purpose="证明调岗通知", note="", excluded=False),
    ]
    c["evidence_excluded"] = []

    # 临时在目录忽略 E05
    reading.apply(c, dict(op="ignore", doc="E05", ignored=True, reason="临时测试忽略"), None, lambda x: x)
    ev = deliverables.build_evidence_list(c)
    # 展示视角：E05 绝不进入对外行，而在 excluded_pool
    assert all("E05" not in r["docs"] for r in ev["rows"])
    assert any(x["doc_id"] == "E05" for x in ev["excluded_pool"])

    # 此时编辑另一组 G02：不得抹除原 G01 的人工编组与证明目的！
    deliverables.apply_deliverable_op(c, dict(op="group_edit", gid="G02", purpose="修订后的调岗证明目的"))
    assert any(g["title"] == "人工编辑通知组" and g["purpose"] == "证明解除时间节点" for g in c["evidence_groups"])

    # 补入新材料后 gid 必须全部唯一
    c["docs"].append(_make_doc("E90", "新补充.PNG", "新补充材料", "其他材料", ["补充内容"]))
    c["sources"].append(dict(id="SRC-E90", filename="新补充.PNG", sha="sha-E90", pages=1))
    ev2 = deliverables.build_evidence_list(c)
    gids = [r["gid"] for r in ev2["rows"]]
    assert len(gids) == len(set(gids)), f"出现重复 gid: {gids}"

    # 恢复 E05（经交付页 __restore__ 路径）后，原 G01 及其人工证明目的完整回归！
    deliverables.apply_deliverable_op(c, dict(op="doc_move", doc="E05", dst_gid="__restore__"))
    ev3 = deliverables.build_evidence_list(c)
    g1 = next(r for r in ev3["rows"] if "E05" in r["docs"])
    assert g1["title"] == "人工编辑通知组" and g1["purpose"] == "证明解除时间节点"

    # 首次编辑（尚无自定义 evidence_groups 时忽略首组）：展示与首次编辑的 gid 必须严格一致！
    c_fresh = _build_synthetic_case()
    ev_init = deliverables.build_evidence_list(c_fresh)
    first_gid = ev_init["rows"][0]["gid"]
    first_docs = list(ev_init["rows"][0]["docs"])
    second_gid = ev_init["rows"][1]["gid"]
    second_docs = list(ev_init["rows"][1]["docs"])
    reading.apply(c_fresh, dict(op="ignore", docs=first_docs, ignored=True), None, lambda x: x)
    ev_after_ig = deliverables.build_evidence_list(c_fresh)
    # 展示端第二组仍保持原 second_gid，不会错位成 first_gid！
    assert ev_after_ig["rows"][0]["gid"] == second_gid
    deliverables.apply_deliverable_op(c_fresh, dict(op="group_edit", gid=second_gid, purpose="精准命中第二组"))
    hit_g = next(g for g in c_fresh["evidence_groups"] if g["gid"] == second_gid)
    assert hit_g["docs"] == second_docs and hit_g["purpose"] == "精准命中第二组"


def test_top_down_desensitize_interpolation_neutrality_and_guardrail():
    c = _build_synthetic_case()

    # 1) 全字段先脱敏再截断（含自定义分类名、带空格证件号/手机号）
    manifest, masker = organizer.build_catalog_manifest(c, desensitize=True)
    dumped = json.dumps(manifest, ensure_ascii=False)
    for secret in ("张样本", "星辰测试科技有限公司", "110101 19900101 1234", "138 0013 8000", "张样本专属分类"):
        assert secret not in dumped, f"脱敏失败，泄露了 {secret}"

    # 2) 纯规则引擎：5 张合同图全部召回（含 E04B 尾页），且无页脚的 E03（第一条）正确插值排在页码 2（E04）与页码 6（E01）之间！
    plan = organizer.generate_plan(c, engine="rules")
    assert plan["stats"]["rejected"] == 0, f"规则模式不应自产拒收: {plan['stats']}"
    assert plan["stats"]["merges"] == 1
    m0 = plan["merge_proposals"][0]
    assert m0["docs"] == ["E02", "E04", "E03", "E01", "E10"], f"锚点插值页序不对: {m0['docs']}"

    # 3) 差金额的 E06B（91%+ 相似但 15000 != 12000）绝不可默认勾选！严格一致的 E06 可默认勾选；月度培训 E09 检出但不默认勾选
    ig_by_doc = {x["doc"]: x for x in plan["ignore_proposals"]}
    assert "E06" in ig_by_doc and ig_by_doc["E06"]["default_checked"] is True
    assert "E11" in ig_by_doc and ig_by_doc["E11"]["default_checked"] is False and ig_by_doc["E11"]["guarded"] is True
    assert "E09" in ig_by_doc and ig_by_doc["E09"]["kind"] == "irrelevant" and ig_by_doc["E09"]["default_checked"] is False

    # 4) 越权定性词自动中性化
    loaded_plan = dict(
        case_overview="已证实公司违法解除劳动合同。",
        merge_proposals=[
            dict(title="恶意违法解除合同证据", category="合同材料", docs=["E02", "E04", "E03", "E01", "E10"], reason="已证实违约")
        ],
        category_proposals=[dict(name="违法解除证据", reason="恶意行为", docs=["E05", "E07"])],
        move_proposals=[],
        ignore_proposals=[],
    )
    guarded = organizer.validate_and_guard_plan(c, loaded_plan, engine="cli:codex", masker=masker)
    assert "违法解除" not in guarded["case_overview"]
    assert "违法解除" not in guarded["merge_proposals"][0]["title"]
    assert guarded["merge_proposals"][0]["default_checked"] is False
    assert not guarded["category_proposals"]  # 越权分类名被拦截

    # 6) 同 PDF 拆出的两页（相同 sha 但不同原页号）绝不可判为重复！
    c_pdf = _build_synthetic_case()
    d_p1 = _make_doc("E30", "合卷.pdf", "合卷第1页", "合同材料", ["合同正文第一页内容" * 6], sha="same-pdf-sha")
    d_p1["refs"] = [["SRC-PDF", 0]]
    d_p2 = _make_doc("E31", "合卷.pdf", "合卷第2页", "履行材料", ["送货签收单第二页内容" * 6], sha="same-pdf-sha")
    d_p2["refs"] = [["SRC-PDF", 1]]
    c_pdf["docs"].extend([d_p1, d_p2])
    c_pdf["sources"].append(dict(id="SRC-PDF", filename="合卷.pdf", sha="same-pdf-sha", pages=2))
    # 7) 短异议回复“不同意”绝不可判为寒暄低价值！
    d_dispute = _make_doc(
        "E32",
        "异议截图.PNG",
        "异议截图",
        "沟通记录",
        ["不同意"],
        profile="chat",
        items=[dict(id="IT-D1", code="msg:1", title="右侧消息", text="不同意", page=0, box=[0.1, 0.1, 0.3, 0.05], sids=["E32-S1"], status="pending", values=dict(message="不同意"))],
    )
    c_pdf["docs"].append(d_dispute)
    c_pdf["sources"].append(dict(id="SRC-E32", filename="异议截图.PNG", sha="sha-E32", pages=1))
    plan_pdf = organizer.generate_plan(c_pdf, engine="rules")
    pdf_ig_ids = {x["doc"] for x in plan_pdf["ignore_proposals"]}
    assert "E30" not in pdf_ig_ids and "E31" not in pdf_ig_ids, "同 PDF 不同页被误判为重复"
    assert "E32" not in pdf_ig_ids, "短异议回复“不同意”被误判为寒暄"

    # 8) 整类等价换名新分类提案应自动取消默认勾选
    equiv_cat_plan = dict(
        case_overview="测试整类换名拦截",
        merge_proposals=[],
        category_proposals=[dict(name="聊天换名分类", reason="重命名", docs=["E09", "E32"])],
        move_proposals=[],
        ignore_proposals=[],
    )
    g_eq = organizer.validate_and_guard_plan(c_pdf, equiv_cat_plan, engine="local_qwen")
    assert g_eq["category_proposals"][0]["default_checked"] is False
    assert g_eq["category_proposals"][0]["review_note"]

    # 5) 过期提案版本校验拒绝应用（包括缺少版本号）
    for bad_ver in (999, None):
        try:
            reading.apply(
                c,
                dict(op="apply_plan", expected_case_version=bad_ver, plan=dict(ignores=[dict(doc="E08")])),
                None,
                lambda x: x,
            )
            raise AssertionError("应拒绝无效或过期版本号的提案")
        except ValueError:
            pass


def test_flask_api_cli_multi_json_audit_and_delete_isolation():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        c = _build_synthetic_case()
        cid = "b" * 32
        c["id"] = cid
        c["case_facts"] = dict(
            facts=[
                dict(
                    id="F01",
                    t="agree",
                    title="基本工资约定",
                    state="agr",
                    recs=[dict(d="E01", page=0, sids=["E01-S1"], regions=[[0.08, 0.1, 0.8, 0.05]], q="基本工资 8000 元")],
                )
            ],
            claims=[],
            attention=[],
            arith_mismatches=[],
        )
        (root / cid).mkdir()
        (root / cid / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")

        with mock.patch.object(app_mod, "ROOT", root):
            client = app_mod.app.test_client()
            h = {"Host": f"127.0.0.1:{app_mod.PORT}", "X-Case": "local", "X-Version": "1"}

            # 1) 未显式授权或传入字符串 "false" 调用 CLI 必须被拒（400）
            for bad_auth in ({}, {"authorized": "false"}, {"authorized": False}):
                r_unauth = client.post(
                    f"/api/{cid}/organize/plan",
                    json={"engine": "cli:codebuddy", **bad_auth},
                    headers=h,
                )
                assert r_unauth.status_code == 400

            # 2) 模拟 CodeBuddy 多段 JSON 事件流 stdout（修复第 1 轮 Extra data 问题！）
            plan_json = json.dumps(
                {
                    "case_overview": "全案涵盖劳动合同与人事通知。",
                    "merge_proposals": [
                        {"title": "劳动合同", "category": "合同材料", "docs": ["E02", "E04", "E03", "E01", "E10"], "reason": "同份合同"}
                    ],
                    "category_proposals": [],
                    "move_proposals": [],
                    "ignore_proposals": [],
                },
                ensure_ascii=False,
            )
            multi_json_stdout = (
                json.dumps({"type": "system", "subtype": "init"})
                + "\n"
                + json.dumps({"type": "result", "is_error": False, "result": "```json\n" + plan_json + "\n```"}, ensure_ascii=False)
                + "\n"
            )

            with mock.patch.object(organizer, "_find_cli", return_value="/usr/bin/fake-cb"), mock.patch.object(
                organizer.subprocess,
                "run",
                return_value=mock.Mock(returncode=0, stdout=multi_json_stdout, stderr=""),
            ):
                r_cb = client.post(
                    f"/api/{cid}/organize/plan",
                    json={"engine": "cli:codebuddy", "desensitize": True, "authorized": True},
                    headers=h,
                )
                assert r_cb.status_code == 200, r_cb.get_json()
                body = r_cb.get_json()
                assert body["engine"] == "cli:codebuddy" and body["plan_id"]
                # 审计日志同时记录 start 与 end 且零正文
                audit_lines = (root / cid / "outbound_audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
                assert len(audit_lines) >= 2
                assert "张样本" not in "\n".join(audit_lines)

            # 3) 模拟 CLI 失败调用：仍必须记录失败审计且不泄漏 stderr 原文
            with mock.patch.object(organizer, "_find_cli", return_value="/usr/bin/fake-cb"), mock.patch.object(
                organizer.subprocess,
                "run",
                return_value=mock.Mock(returncode=1, stdout="", stderr="SENSITIVE_STDERR_LEAK"),
            ):
                r_fail = client.post(
                    f"/api/{cid}/organize/plan",
                    json={"engine": "cli:codebuddy", "desensitize": True, "authorized": True},
                    headers=h,
                )
                assert r_fail.status_code == 400
                assert "SENSITIVE_STDERR_LEAK" not in r_fail.get_json()["error"]
                audit_tail = json.loads((root / cid / "outbound_audit.jsonl").read_text(encoding="utf-8").strip().splitlines()[-1])
                assert audit_tail["phase"] == "end" and audit_tail["ok"] is False and audit_tail["status"] == "cli_error"

            # 4) 经 Flask /reading 执行 apply_plan，验证 case_facts 自动重绑到合并后的 E02 第 3 页！
            r_apply = client.post(
                f"/api/{cid}/reading",
                json={
                    "op": "apply_plan",
                    "expected_case_version": 1,
                    "plan": {
                        "categories": [],
                        "merges": [{"docs": ["E02", "E04", "E03", "E01", "E10"], "title": "劳动合同（5页）", "category": "合同材料"}],
                        "moves": [],
                        "ignores": [],
                    },
                },
                headers=h,
            )
            assert r_apply.status_code == 200
            after_case = r_apply.get_json()
            rec0 = after_case["case_facts"]["facts"][0]["recs"][0]
            assert rec0["d"] == "E02" and rec0["page"] == 3

            # 5) 删除案件后写侧车绝不重建已删目录
            h2 = {**h, "X-Version": str(after_case["version"])}
            r_del = client.post(f"/api/{cid}/delete", json={}, headers=h2)
            assert r_del.status_code == 200
            assert not (root / cid).exists()
            organizer.save_plan_sidecar(root / cid, {"plan_id": "deadbeef1234", "case_version": 2})
            assert not (root / cid).exists()


def test_recompose_multi_split_extract_reorder_and_conservation():
    """验证统一 recompose 内核：多段切分、中间抽页、抽出并忽略、页序重排、页级资产迁移与非法输入拦截。"""
    from collections import Counter

    c = _build_synthetic_case()
    # 先合并 5 份 1 页材料得到一份 5 页合扫样本 E01（包含 5 页独立 refs/spans/marks/turns/blind_regions）
    reading.apply(
        c,
        dict(op="merge", docs=["E01", "E02", "E03", "E04", "E10"], title="合扫材料5页", category="合同材料"),
        None,
        lambda x: x,
    )
    d = reading.get(c["docs"], "E01")
    assert d["pages"] == 5
    # 给第 0、2、3、4 页分别挂批注、旋转、盲区、record
    d["marks"] = [
        {"id": "M0", "type": "note", "page": 0, "text": "合同首页批注", "box": [0, 0, 0.2, 0.1]},
        {"id": "M2", "type": "note", "page": 2, "text": "空白页备注", "box": [0, 0, 0.2, 0.1]},
        {"id": "M3", "type": "note", "page": 3, "text": "附件回单批注", "box": [0, 0, 0.2, 0.1]},
    ]
    d["blind_regions"] = [{"page": 4, "box": [0.1, 0.1, 0.3, 0.2], "reason": "印章区域"}]
    ref3_key = "/".join(map(str, d["refs"][3]))
    d["turns"] = {ref3_key: 90}
    c["records"].append({"id": "R-P3", "doc_id": "E01", "page": 3, "status": "confirmed", "text": "回单记录", "fingerprint": "fp"})

    before_refs = Counter(tuple(r) for doc in c["docs"] for r in doc["refs"])

    # 1) 非法输入：缺页、重复页、布尔值、整份忽略均应被拒绝且不污染原数据
    for bad_groups in (
        [{"key": "g1", "title": "缺页", "pages": [0, 1, 2, 3]}],
        [{"key": "g1", "title": "重复", "pages": [0, 1, 2, 2, 4]}],
        [{"key": "g1", "title": "布尔", "pages": [False, 1, 2, 3, 4]}],
        [{"key": "g1", "title": "整份忽略", "pages": [0, 1, 2, 3, 4], "ignored": True}],
    ):
        try:
            reading.apply(c, dict(op="recompose", doc="E01", groups=bad_groups), None, lambda x: x)
            raise AssertionError("非法 recompose 未拦截")
        except ValueError:
            pass
    assert reading.get(c["docs"], "E01")["pages"] == 5

    # 2) 合法复杂重组：
    #    - 保留主体 g1 = [0, 1, 4]（抽出中间第 2 页空白页与第 3 页回单，合同前后自动接续）
    #    - 抽出新材料 g2 = [3]（银行回单 -> 新分类「回单核验」）
    #    - 抽出并忽略 g3 = [2]（空白背面 -> ignored=True）
    reading.apply(
        c,
        dict(
            op="recompose",
            doc="E01",
            retain_key="g1",
            groups=[
                {"key": "g1", "title": "合同正文（去夹页）", "category": "合同材料", "pages": [0, 1, 4], "ignored": False},
                {"key": "g2", "title": "转账回单", "category": "回单核验", "pages": [3], "ignored": False},
                {"key": "g3", "title": "空白页（待核对）", "category": "其他材料", "pages": [2], "ignored": True},
            ],
        ),
        None,
        lambda x: x,
    )
    after_refs = Counter(tuple(r) for doc in c["docs"] for r in doc["refs"])
    assert before_refs == after_refs, "全案页引用必须严格守恒"
    assert "回单核验" in c["custom_groups"]

    g1 = reading.get(c["docs"], "E01")
    g2 = next(x for x in c["docs"] if x["title"] == "转账回单")
    g3 = next(x for x in c["docs"] if x["title"] == "空白页（待核对）")

    assert g1["pages"] == 3 and not g1["ignored"]
    assert g2["pages"] == 1 and g2["category"] == "回单核验" and not g2["ignored"]
    assert g3["pages"] == 1 and g3["ignored"] is True

    # 验证页级资产精确随页迁移与新页号重算
    assert [(m["id"], m["page"]) for m in g1["marks"]] == [("M0", 0)]
    assert [(m["id"], m["page"]) for m in g2["marks"]] == [("M3", 0)]
    assert [(m["id"], m["page"]) for m in g3["marks"]] == [("M2", 0)]
    assert g1["blind_regions"][0]["page"] == 2  # 原第 4 页迁移到 g1 的第 2 页（0-based）
    assert g2["turns"].get(ref3_key) == 90 and ref3_key not in (g1.get("turns") or {})
    rec3 = next(r for r in c["records"] if r["id"] == "R-P3")
    assert rec3["doc_id"] == g2["id"] and rec3["page"] == 0

    # 3) 页内重排：[2, 0, 1] 调序后原第 2 页的 blind_region 应变为第 0 页，原第 0 页 M0 变为第 1 页
    reading.apply(
        c,
        dict(
            op="recompose",
            doc="E01",
            retain_key="g1",
            groups=[{"key": "g1", "title": "合同正文（调序后）", "category": "合同材料", "pages": [2, 0, 1]}],
        ),
        None,
        lambda x: x,
    )
    g1_re = reading.get(c["docs"], "E01")
    assert g1_re["blind_regions"][0]["page"] == 0
    assert g1_re["marks"][0]["id"] == "M0" and g1_re["marks"][0]["page"] == 1

    # 4) 纯改名改分类的 recompose 应保留已核对状态
    g1_re["checked"] = True
    reading.apply(
        c,
        dict(
            op="recompose",
            doc="E01",
            retain_key="g1",
            groups=[{"key": "g1", "title": "合同正文（终稿）", "category": "合同材料", "pages": [0, 1, 2]}],
        ),
        None,
        lambda x: x,
    )
    assert reading.get(c["docs"], "E01")["checked"] is True
    assert before_refs == Counter(tuple(r) for doc in c["docs"] for r in doc["refs"])


def test_applied_category_proposal_does_not_reappear():
    """应用「通知与函件」等分类建议后，再次生成规则或外部提案不得重复弹出同名空操作建议。"""
    c = _build_synthetic_case()
    # 1) 初始状态：2 份通知书均在「其他材料」，应检出「通知与函件」建议
    p1 = organizer.generate_plan(c, engine="rules")
    cat1 = [x for x in p1["category_proposals"] if x["name"] == "通知与函件"]
    assert len(cat1) == 1 and set(cat1[0]["docs"]) == {"E05", "E07"}

    # 2) 应用该分类建议
    reading.apply(
        c,
        dict(
            op="apply_plan",
            expected_case_version=c["version"],
            plan=dict(
                categories=["通知与函件"],
                merges=[],
                moves=[dict(docs=cat1[0]["docs"], category="通知与函件")],
                ignores=[],
            ),
        ),
        None,
        lambda x: x,
    )
    assert reading.get(c["docs"], "E05")["category"] == "通知与函件"
    assert reading.get(c["docs"], "E07")["category"] == "通知与函件"

    # 3) 再次生成规则建议：不得再出现「通知与函件」
    p2 = organizer.generate_plan(c, engine="rules")
    assert not any(x["name"] == "通知与函件" for x in p2["category_proposals"]), p2["category_proposals"]

    # 4) 即便外部大模型仍重复返回同名空操作提案，本地校验也必须直接过滤
    raw_llm = dict(
        case_overview="测试",
        merge_proposals=[],
        category_proposals=[dict(name="通知与函件", reason="重复建议", docs=["E05", "E07"])],
        move_proposals=[],
        ignore_proposals=[],
    )
    guarded = organizer.validate_and_guard_plan(c, raw_llm, engine="cli:codex")
    assert not guarded["category_proposals"]

    # 5) 若新补入第 3 份独立通知书在其他分类，应转为单件移入「通知与函件」，而非重提整组
    c["docs"].append(
        dict(
            id="E99",
            title="律师函",
            category="其他材料",
            pages=1,
            refs=[["E99", 0]],
            text=["律师函：请于三日内办理工作交接并结清款项"],
            spans=[],
            items=[],
            checked=False,
            ignored=False,
        )
    )
    p3 = organizer.generate_plan(c, engine="rules")
    assert not any(x["name"] == "通知与函件" for x in p3["category_proposals"])
    assert any(m["doc"] == "E99" and m["to_category"] == "通知与函件" for m in p3["move_proposals"])


if __name__ == "__main__":
    test_custom_groups_batch_move_and_atomic_undo()
    test_multi_merge_chat_rebind_ledger_and_split()
    test_deliverables_preserve_custom_groups_across_temp_ignore_and_unique_gid()
    test_top_down_desensitize_interpolation_neutrality_and_guardrail()
    test_flask_api_cli_multi_json_audit_and_delete_isolation()
    test_recompose_multi_split_extract_reorder_and_conservation()
    test_applied_category_proposal_does_not_reappear()
    print("PASS 材料目录提效与自上而下智能整理全量测试通过（含第1轮GPT审核全部高/中/低修复回归）")
