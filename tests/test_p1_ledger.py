"""WP3 多凭证防重复计费与跨合同款项分配引擎专项回归测试：
1. 强/弱重复凭证候选检测（银行流水号一致=强匹配；同日同额无流水号=弱匹配，均绝不自动合并）；
2. 未确认重复闸口（余额置 None 待核，禁止对 pending_dedup 交易分配）；
3. 流水+回单归并同笔（只计一次金额、保留双凭证追溯）+ 同日同额两笔真转账确认独立（不被误吞）；
4. 退款独立扣减 + 单方聊天自述 stmt_only 严禁计入已确认实付总额（消除 +90,000 元虚增误差）；
5. 跨合同款项分配总额守恒硬拦截（sum(allocations) <= tx.amount_fen）；
6. 纯本地无 case_facts 兜底 + 侧车 ledger.json 零改 case.json + 分配变动联动导出旧稿过期 + external 受众零泄漏内部备注。
"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import hashlib
import json
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

import app
from folio.facts import case_facts
from folio.deliverables import deliverables
from folio.reading import evidence
from folio.trust import ledger
from folio.classic import pack as pack_mod
from folio.trust import snapshot


def _mk_doc(eid, title, prof, text, items=None):
    sp = [dict(id=f"{eid}-S1", page=0, box=[0.1, 0.1, 0.8, 0.03], text=text, score=0.98)]
    return dict(
        id=eid,
        title=title,
        filename=f"{eid}.pdf",
        category="收付款记录" if prof == "bank" else ("沟通记录" if prof == "chat" else "合同协议"),
        kind="其他",
        profile=prof,
        pages=1,
        page=0,
        checked=False,
        doubtful=False,
        refs=[[eid, 0]],
        page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 1}],
        spans=sp,
        text=[text],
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


def make_payment_minefield_case(with_mode_a=True):
    cid = uuid.uuid4().hex
    docs = [
        _mk_doc("E01", "供货合同C1", None, "2025年1月10日签订供货合同，约定货款总额 100,000.00 元。"),
        _mk_doc(
            "E02",
            "银行流水-2月15日",
            "bank",
            "2025年2月15日 转入 50,000.00 元 流水号 TX20250215001 对方账户 买方公司",
            items=[dict(id="B1", code="bank_amt", page=0, title="入账50000元", text="转入50000元", status="pending", sid="E02-S1", sids=["E02-S1"], values=dict(amount="50,000.00", date="2025-02-15", direction="入账", counterparty="买方公司"))],
        ),
        _mk_doc(
            "E03",
            "电子回单-2月15日",
            "bank",
            "2025年2月15日 收款 50,000.00 元 交易流水号 TX20250215001 付款人 买方公司",
            items=[dict(id="B2", code="bank_amt", page=0, title="收款50000元", text="收款50000元", status="pending", sid="E03-S1", sids=["E03-S1"], values=dict(amount="50,000.00", date="2025-02-15", direction="入账", counterparty="买方公司"))],
        ),
        _mk_doc("E04", "银行流水-2月20日第1笔", "bank", "2025年2月20日 转入 20,000.00 元 对方账户 买方公司"),
        _mk_doc("E05", "银行流水-2月20日第2笔", "bank", "2025年2月20日 转入 20,000.00 元 对方账户 买方公司"),
        _mk_doc("E06", "微信聊天截图", "chat", "买方自述：我们上周已经另外付了 30,000.00 元现金。"),
        _mk_doc("E07", "退款凭证", "bank", "2025年2月25日 退回货款 5,000.00 元 流水号 RF20250225001 对方账户 买方公司"),
    ]
    c = dict(
        id=cid,
        name="WP3对账合成测试",
        pack=pack_mod.DEFAULT,
        demo=False,
        cause="买卖合同纠纷",
        party_role="卖方代理",
        cause_confirmed=True,
        brief="",
        version=1,
        created="12-29 20:05",
        docs=docs,
        sources=[
            dict(id=d["id"], filename=d["filename"], pages=1, sha=str(i) * 64, page_records=d["page_records"])
            for i, d in enumerate(docs, 1)
        ],
        records=[],
        confirmations=[],
        custom_facts=[],
        exports={},
        history=[],
    )
    if with_mode_a:
        raw = dict(
            cause="买卖合同纠纷",
            facts=[
                dict(id="F01", t="agree", title="合同C1约定货款10万元", state="agr", key=True, recs=[dict(d="E01", ln=1, s="2025-01-10", p="day", amt=100000, nature="合同价款")]),
                dict(id="F02", t="pay", title="2月15日收款5万元（流水）", state="occ", key=True, recs=[dict(d="E02", ln=1, s="2025-02-15", p="day", amt=50000, nature="货款转入")]),
                dict(id="F03", t="pay", title="2月15日收款5万元（回单）", state="occ", key=True, recs=[dict(d="E03", ln=1, s="2025-02-15", p="day", amt=50000, nature="货款回单")]),
                dict(id="F04", t="pay", title="2月20日收款2万元（第一笔）", state="occ", key=True, recs=[dict(d="E04", ln=1, s="2025-02-20", p="day", amt=20000, nature="货款转入")]),
                dict(id="F05", t="pay", title="2月20日收款2万元（第二笔）", state="occ", key=True, recs=[dict(d="E05", ln=1, s="2025-02-20", p="day", amt=20000, nature="货款转入")]),
                dict(id="F06", t="pay", title="买方自述另付3万元", state="occ", key=True, recs=[dict(d="E06", ln=1, amt=30000, nature="单方自述付款", stmt=True)]),
                dict(id="F07", t="pay", title="2月25日退回5000元", state="occ", key=True, recs=[dict(d="E07", ln=1, s="2025-02-25", p="day", amt=5000, nature="退回货款")]),
            ],
        )
        b, _ = case_facts.verify_and_ground(c, raw, engine="test")
        c["case_facts"] = b
    return c


def test_dedup_refund_stmt_firewall_and_conservation():
    c = make_payment_minefield_case(with_mode_a=True)
    st = dict(schema=ledger.SCHEMA_VERSION, pair_decisions={}, allocations=[], obligations_custom=[], history=[])

    # 1) 初始态：检出 1 个强匹配 + 1 个弱匹配；两者均未自动合并；余额与实付净额受 pending_dedup 闸口阻断
    l0 = ledger.build_ledger(c, ledger_state=st)
    assert l0["summary"]["duplicate_candidates_total"] == 2
    assert l0["summary"]["duplicate_candidates_pending"] == 2
    assert l0["summary"]["has_pending_duplicates"] is True
    assert l0["summary"]["confirmed_net_paid_fen"] is None
    assert l0["obligations"][0]["balance_status"] == "pending_dedup"
    assert l0["obligations"][0]["estimated_balance_fen"] is None
    assert l0["summary"]["stmt_only_count"] == 1
    assert l0["summary"]["stmt_only_claimed_fen"] == 3_000_000

    strong = next(x for x in l0["duplicate_candidates"] if x["match_strength"] == "strong")
    weak = next(x for x in l0["duplicate_candidates"] if x["match_strength"] == "weak")
    assert set(strong["docs"]) == {"E02", "E03"} and strong["bank_reference"] == "TX20250215001"
    assert set(weak["docs"]) == {"E04", "E05"}

    # 未归并前尝试分配该笔 pending_dedup 交易 → 必须拦截
    tx_e02 = next(t for t in l0["transactions"] if "E02" in t["docs"])
    try:
        ledger.apply_ledger_op(c, dict(op="set_allocation", transaction_id=tx_e02["transaction_id"], obligation_id="OB-F01", amount=50000), ledger_state=st)
        raise AssertionError("未确认重复前不得分配")
    except ValueError:
        pass

    # 2) 强匹配裁决为 same_tx（流水+回单合并），弱匹配裁决为 separate_tx（同日两笔真实转账保留独立）
    ledger.apply_ledger_op(c, dict(op="pair_decision", pair_key=strong["pair_key"], decision="same_tx", reason="内部核对：同流水号一笔款"), ledger_state=st)
    l1 = ledger.apply_ledger_op(c, dict(op="pair_decision", pair_key=weak["pair_key"], decision="separate_tx", reason="内部核对：银行分两笔入账"), ledger_state=st)

    assert l1["summary"]["has_pending_duplicates"] is False
    # 50,000（合1笔）+ 20,000 + 20,000 = 90,000；退款 5,000；净实付 = 85,000.00 元（绝对不含 30,000 stmt_only）
    assert l1["summary"]["confirmed_in_fen"] == 9_000_000
    assert l1["summary"]["confirmed_refund_fen"] == 500_000
    assert l1["summary"]["confirmed_net_paid_fen"] == 8_500_000
    assert l1["summary"]["confirmed_net_paid_yuan"] == "85,000.00"

    merged_tx = next(t for t in l1["transactions"] if set(t["docs"]) == {"E02", "E03"})
    assert merged_tx["voucher_count"] == 2 and merged_tx["amount_fen"] == 5_000_000 and merged_tx["status"] == "merged"
    refs_for_merged = [r for r in l1["transaction_refs"] if r["transaction_id"] == merged_tx["transaction_id"]]
    assert {r["doc"] for r in refs_for_merged} == {"E02", "E03"}

    # 3) 跨合同款项分配守恒测试：新增旧订单 OB-C2，把 50,000 拆分为 30,000(本合同) + 20,000(旧订单)，超额必拦
    ledger.apply_ledger_op(c, dict(op="add_obligation", obligation_id="OB-C2", title="旧订单合同C2", amount=40000), ledger_state=st)
    ledger.apply_ledger_op(c, dict(op="set_allocation", transaction_id=merged_tx["transaction_id"], obligation_id="OB-F01", amount=30000, note="内部备注：买方主张2万属旧单"), ledger_state=st)
    # 试图给 OB-C2 再分配 30,000（30,000 + 30,000 = 60,000 > 50,000）→ 必须拦截！
    try:
        ledger.apply_ledger_op(c, dict(op="set_allocation", transaction_id=merged_tx["transaction_id"], obligation_id="OB-C2", amount=30000), ledger_state=st)
        raise AssertionError("跨合同超额分配必须被守恒法则拦截")
    except ValueError as e:
        assert "守恒" in str(e)

    # 合法分配 20,000 给 OB-C2 → 总额 50,000 刚好守恒
    l2 = ledger.apply_ledger_op(c, dict(op="set_allocation", transaction_id=merged_tx["transaction_id"], obligation_id="OB-C2", amount=20000), ledger_state=st)
    tx_after = next(t for t in l2["transactions"] if t["transaction_id"] == merged_tx["transaction_id"])
    assert tx_after["allocated_fen"] == 5_000_000 and tx_after["unallocated_fen"] == 0
    ob1 = next(o for o in l2["obligations"] if o["obligation_id"] == "OB-F01")
    assert ob1["allocated_fen"] == 3_000_000 and ob1["estimated_balance_fen"] == 7_000_000 and ob1["balance_state"] == "est"

    # 退款事件不可用于正向合同分配
    refund_tx = next(t for t in l2["transactions"] if t["direction"] == "refund")
    try:
        ledger.apply_ledger_op(c, dict(op="set_allocation", transaction_id=refund_tx["transaction_id"], obligation_id="OB-F01", amount=5000), ledger_state=st)
        raise AssertionError("退款事件不得作为正向抵扣分配")
    except ValueError:
        pass


def test_offline_fallback_and_http_staleness_and_external_isolation():
    # 1) 纯本地离线无 case_facts 兜底：仍能从银行 items 检出强匹配重复候选
    c_off = make_payment_minefield_case(with_mode_a=False)
    l_off = ledger.build_ledger(c_off)
    assert l_off["summary"]["voucher_count"] == 2
    assert l_off["summary"]["duplicate_candidates_pending"] == 1
    assert l_off["duplicate_candidates"][0]["match_strength"] == "strong"

    # 2) HTTP 闭环：导出后修改交易归并 → 旧版证据目录与事实交付稿全部自动标过期，且零修改 case.json，external 零泄漏内部备注
    c = make_payment_minefield_case(with_mode_a=True)
    with TemporaryDirectory() as td:
        root = Path(td)
        cid = c["id"]
        for d in c["docs"]:
            (root / cid / d["id"]).mkdir(parents=True)
        cpath = root / cid / "case.json"
        cpath.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        h0 = hashlib.sha256(cpath.read_bytes()).hexdigest()

        saved_root = app.ROOT
        app.ROOT = root
        try:
            client = app.app.test_client()
            hdr = {"X-Case": "local", "X-Version": "1"}

            # 导出初始版证据目录与事实稿
            assert client.get(f"/api/{cid}/deliverables/export/evidence").status_code == 200
            assert client.get(f"/api/{cid}/facts/export/docx").status_code == 200
            v1 = client.get(f"/api/{cid}").get_json()
            assert v1["deliverables"]["export_status"]["evidence"]["is_stale"] is False
            assert v1["facts_export_status"]["is_stale"] is False

            # 通过 POST /api/<cid>/ledger 合并强匹配并分配款项（带内部备注）
            led0 = client.get(f"/api/{cid}/ledger").get_json()
            strong = next(x for x in led0["duplicate_candidates"] if x["match_strength"] == "strong")
            r_m = client.post(
                f"/api/{cid}/ledger",
                headers=hdr,
                json=dict(op="pair_decision", pair_key=strong["pair_key"], decision="same_tx", reason="内部核对：流水回单同笔"),
            )
            assert r_m.status_code == 200
            assert (root / cid / "ledger.json").exists()
            assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h0, "账本裁决走侧车，绝不改 case.json"

            # 导出旧稿应自动标过期！
            v2 = client.get(f"/api/{cid}").get_json()
            assert v2["deliverables"]["export_status"]["evidence"]["is_stale"] is True
            assert v2["facts_export_status"]["is_stale"] is True

            # external 快照应包含脱敏后的 transactions，但绝不泄漏内部核对理由
            ext_json = json.dumps(client.get(f"/api/{cid}/snapshot?audience=external").get_json(), ensure_ascii=False)
            assert "内部核对：流水回单同笔" not in ext_json
            assert "TX20250215001" in ext_json
        finally:
            app.ROOT = saved_root


if __name__ == "__main__":
    test_dedup_refund_stmt_firewall_and_conservation()
    test_offline_fallback_and_http_staleness_and_external_isolation()
    print("PASS WP3 多凭证防重复计费与跨合同款项分配全部回归测试通过（强弱匹配不自动合并、待核余额闸口、退款扣减、stmt_only隔离、分配总额守恒、侧车零改case.json、过期联动）")
