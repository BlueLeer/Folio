"""WP4 争点核验表 + 单案由可编辑 Word 初稿（买卖合同货款纠纷 · 卖方代理）专项回归测试：
1. 6 列争点核验表覆盖 4 大核心争点，聚合 WP2 限定语/盲区异常与 WP3 疑似重复凭证对及上下文句；
2. 存在未确认疑似重复凭证时，Word 初稿诉请区严禁输出虚假确定余额，强制展示待核闸口；
3. 裁决同笔归并 + 确认独立 + 跨合同分配后，Word 初稿精准反映已确认净实付、分配明细、est 试算余额与单方陈述隔离；
4. 显式 A4（210×297mm）+ 字节级 SHA-256 可复现 + 零内部批注/策略/越权词泄漏；
5. HTTP 闭环（GET /api/<cid>/issues + GET /api/<cid>/draft/export/docx）：零修改 case.json 字节，
   且修改交易分配或 OCR 后旧版 Word 初稿立即标过期（is_stale == True）；纯本地无 case_facts 也可导出初稿。
"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document

import app
from folio.deliverables import deliverables
from folio.deliverables import drafts
from folio.trust import ledger
from tests import test_p1_deliverables
from tests import test_p1_ledger


def _docx_text(raw_bytes):
    return test_p1_deliverables._docx_all_text(raw_bytes)


def test_issue_table_and_draft_pending_vs_reconciled():
    c = test_p1_ledger.make_payment_minefield_case(with_mode_a=True)
    # 写入一条内部批注与一条排除副本标记，检验 Word 初稿绝不泄漏
    deliverables.apply_deliverable_op(c, dict(op="add_gap", question="请补充签收原件。"))
    ib0 = deliverables.build_internal_brief(c)
    q0 = ib0["client_questions"][0]
    deliverables.apply_deliverable_op(c, dict(op="gap_check", key=q0["key"], done=False, note="内部绝密批注：庭审暂不提旧单"))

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

            # 1) GET /api/<cid>/issues 返回 4 大争点 + 2 组并排对账对 + 上下文来源
            r_iss = client.get(f"/api/{cid}/issues")
            assert r_iss.status_code == 200
            tbl = r_iss.get_json()
            assert tbl["schema"] == "issue-table/1"
            issue_ids = {g["issue_id"] for g in tbl["issues"]}
            assert {"I-01", "I-02", "I-03", "I-04"}.issubset(issue_ids)
            assert len(tbl["dedup_pairs"]) == 2
            assert any(r["status"] == "pending_dedup" for r in tbl["rows"])
            assert any(r["fact_kind"] == "stmt_only" for r in tbl["rows"])
            assert any(r["fact_kind"] == "est" for r in tbl["rows"])

            # 2) 未归并前导出 Word 初稿：A4 尺寸、字节级可复现、诉请区强制标待核闸口（不给虚假确定余额）、零内部批注泄漏
            r_d1 = client.get(f"/api/{cid}/draft/export/docx")
            r_d2 = client.get(f"/api/{cid}/draft/export/docx")
            assert r_d1.status_code == 200 and r_d2.status_code == 200
            assert r_d1.data == r_d2.data, "起诉状初稿必须字节级可复现"
            assert r_d1.headers.get("X-Snapshot-Revision")
            assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h0, "GET 导出初稿绝不能改动 case.json"

            doc_obj = Document(io.BytesIO(r_d1.data))
            assert abs(doc_obj.sections[0].page_width.mm - 210.0) < 0.5
            assert abs(doc_obj.sections[0].page_height.mm - 297.0) < 0.5
            txt_before = _docx_text(r_d1.data)
            assert "疑似重复收款凭证尚未裁决" in txt_before
            assert "律师终审签核闸口提示" in txt_before
            assert "内部绝密批注：庭审暂不提旧单" not in txt_before
            assert "严禁直接对外提交" not in txt_before

            # 初始导出后 draft 状态为 fresh
            v1 = client.get(f"/api/{cid}").get_json()
            assert v1["deliverables"]["export_status"]["draft"]["is_stale"] is False

            # 3) 律师完成对账裁决（强匹配同笔、弱匹配独立）+ 跨合同分配（5万中3万归本合同、2万归旧单）
            strong = next(p for p in tbl["dedup_pairs"] if p["match_strength"] == "strong")
            weak = next(p for p in tbl["dedup_pairs"] if p["match_strength"] == "weak")
            assert client.post(
                f"/api/{cid}/ledger",
                headers=hdr,
                json=dict(op="pair_decision", pair_key=strong["pair_key"], decision="same_tx", reason="内部说明：流水回单一致"),
            ).status_code == 200
            r_sep = client.post(
                f"/api/{cid}/ledger",
                headers=hdr,
                json=dict(op="pair_decision", pair_key=weak["pair_key"], decision="separate_tx", reason="内部说明：两笔独立入账"),
            )
            assert r_sep.status_code == 200
            led_after = r_sep.get_json()
            merged_tx = next(t for t in led_after["transactions"] if set(t["docs"]) == {"E02", "E03"})
            assert client.post(
                f"/api/{cid}/ledger",
                headers=hdr,
                json=dict(op="add_obligation", obligation_id="OB-C2", title="旧订单合同C2", amount=40000),
            ).status_code == 200
            assert client.post(
                f"/api/{cid}/ledger",
                headers=hdr,
                json=dict(op="set_allocation", transaction_id=merged_tx["transaction_id"], obligation_id="OB-F01", amount=30000, note="内部说明：本合同3万"),
            ).status_code == 200
            assert client.post(
                f"/api/{cid}/ledger",
                headers=hdr,
                json=dict(op="set_allocation", transaction_id=merged_tx["transaction_id"], obligation_id="OB-C2", amount=20000, note="内部说明：旧单2万"),
            ).status_code == 200

            # 对账变动后，旧版起诉状初稿必须自动标过期！
            v2 = client.get(f"/api/{cid}").get_json()
            assert v2["deliverables"]["export_status"]["draft"]["is_stale"] is True

            # 重新导出新版 Word 初稿：精准呈现 85,000.00 净实付、70,000.00 试算余额(est)、单方陈述隔离，且零内部说明泄漏
            r_d3 = client.get(f"/api/{cid}/draft/export/docx")
            assert r_d3.status_code == 200
            txt_after = _docx_text(r_d3.data)
            assert "85,000.00" in txt_after
            assert "70,000.00" in txt_after
            assert "est" in txt_after
            assert "单方陈述标注" in txt_after
            for forbidden in ("内部绝密批注", "内部说明：流水回单一致", "内部说明：本合同3万"):
                assert forbidden not in txt_after, f"起诉状初稿泄漏了内部信息: {forbidden}"

            # 导出后 draft 重新变为 fresh，再改 OCR 原文则再次自动标过期
            v3 = client.get(f"/api/{cid}").get_json()
            assert v3["deliverables"]["export_status"]["draft"]["is_stale"] is False
            c_mod = json.loads(cpath.read_text(encoding="utf-8"))
            c_mod["docs"][0]["spans"][0]["text"] = "2025年1月10日签订供货合同，约定货款总额 120,000.00 元。"
            c_mod["docs"][0]["text"][0] = c_mod["docs"][0]["spans"][0]["text"]
            cpath.write_text(json.dumps(c_mod, ensure_ascii=False), encoding="utf-8")
            v4 = client.get(f"/api/{cid}").get_json()
            assert v4["deliverables"]["export_status"]["draft"]["is_stale"] is True
        finally:
            app.ROOT = saved_root


def test_offline_without_case_facts_still_exports_draft():
    c_off = test_p1_ledger.make_payment_minefield_case(with_mode_a=False)
    tbl = drafts.build_issue_table(c_off)
    assert tbl["summary"]["total_rows"] >= 2
    raw_docx = drafts.export_sales_draft_docx(c_off)
    assert len(raw_docx) > 2000
    assert "民 事 起 诉 状" in _docx_text(raw_docx)


if __name__ == "__main__":
    test_issue_table_and_draft_pending_vs_reconciled()
    test_offline_without_case_facts_still_exports_draft()
    print("PASS WP4 争点核验表与单案由可编辑 Word 初稿全部回归测试通过（4核心争点、待核余额闸口、对账与跨合同分配联动、A4字节复现、零内部泄漏、过期联动、纯本地兜底）")
