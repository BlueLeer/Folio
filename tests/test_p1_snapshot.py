"""WP1 统一只读快照层与字段最终解释权专项回归测试：
1. resolve_case_snapshot 三受众白名单硬隔离（internal / external / client_checklist）与严格只读守恒；
2. 裁决绝不原地覆盖原始记载（raw_records 与 adjudication 分离并存）；
3. 细粒度过期指纹补盲：OCR 修订、旋转、原件 SHA 变化准确触发 evidence/internal/facts 过期，同时保持分受众独立性；
4. 单次 app.view(c) 消除重复计算（reconcile: 9→1, audit: 7→1, build_ev: 4→1, build_ib: 2→1, build_dm: 2→1）；
5. 独立《委托人补证核实清单》A4 .docx 字节级复现、零律师内部批注泄漏、HTTP API 与零修改 case.json 守恒。
"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document

import app
from folio.facts import decisions
from folio.deliverables import deliverables
from folio.reading import evidence
from folio.facts import exporter as facts_export
from folio.trust import snapshot
from tests import test_p1_deliverables


def _make_rich_case():
    c = test_p1_deliverables._make_p1_case(with_mode_a=True)
    # 剔除重复副本 E04
    deliverables.apply_deliverable_op(
        c, dict(op="doc_move", doc="E04", dst_gid="__exclude__", reason="内部判断：重复拍摄副本")
    )
    # 针对金额分歧做律师采信裁决，并写入内部策略备注
    dv0 = decisions.reconcile(c)
    t0 = dv0["targets"][0]
    decisions.apply_decision(
        c,
        dict(
            target_key=t0["target_key"],
            op="adopt",
            chosen_option_sig=t0["options"][0]["sig"],
            note="内部策略：庭前暂不主动披露对方对账单",
        ),
    )
    # 给委托人问题写入律师内部批注（不得泄漏进 client_checklist）
    ib0 = deliverables.build_internal_brief(c)
    q0 = ib0["client_questions"][0]
    deliverables.apply_deliverable_op(
        c, dict(op="gap_check", key=q0["key"], done=False, note="内部批注：委托人容易记混，需追问原始回单")
    )
    return c, q0["key"]


def test_readonly_and_audience_whitelist_isolation():
    c, _ = _make_rich_case()
    before_bytes = json.dumps(c, ensure_ascii=False, sort_keys=True)

    snap_int = snapshot.resolve_case_snapshot(c, audience="internal")
    snap_ext = snapshot.resolve_case_snapshot(c, audience="external")
    snap_cli = snapshot.resolve_case_snapshot(c, audience="client_checklist")

    # 1) 严格只读：绝不修改 case 对象
    assert json.dumps(c, ensure_ascii=False, sort_keys=True) == before_bytes
    assert snap_int["revision"] == snap_ext["revision"] == snap_cli["revision"]

    # 2) 非法受众拦截
    try:
        snapshot.resolve_case_snapshot(c, audience="unknown")
        raise AssertionError("应拒绝非法 audience")
    except ValueError:
        pass

    # 3) external 受众严格白名单：无排除池、无内部评语、无律师策略备注、无内部诊断
    ext_dump = json.dumps(snap_ext, ensure_ascii=False)
    for forbidden in (
        "internal_brief",
        "excluded_pool",
        "excluded_docs",
        "doc_issues",
        "review_reasons",
        "内部策略：庭前暂不主动披露",
        "内部批注：委托人容易记混",
        "内部判断：重复拍摄副本",
        "供货框架协议（重复拍）",
    ):
        assert forbidden not in ext_dump, f"external 快照泄漏了内部信息: {forbidden}"
    assert snap_ext["evidence"]["included_count"] == 3
    assert "pending_gate" in snap_ext and "authority_matrix" in snap_ext

    # 4) client_checklist 受众严格白名单：无律师备注、无内部 why、无冲突策略、无排除池
    cli_dump = json.dumps(snap_cli, ensure_ascii=False)
    for forbidden in (
        "内部批注：委托人容易记混",
        "内部策略：庭前暂不主动披露",
        "内部判断：重复拍摄副本",
        "供货框架协议（重复拍）",
        '"note"',
        '"why"',
    ):
        assert forbidden not in cli_dump, f"client_checklist 快照泄漏了内部信息: {forbidden}"
    assert snap_cli["summary"]["total"] >= 1

    # 5) 裁决绝不原地覆盖原始记载（F02 采信后仍保留两笔原始金额记载 120000 与 100000）
    f02_int = next(f for f in snap_int["facts"] if f["id"] == "F02")
    f02_ext = next(f for f in snap_ext["facts"] if f["id"] == "F02")
    assert sorted(r["amt"] for r in f02_int["raw_records"]) == [100000, 120000]
    assert sorted(r["amt"] for r in f02_ext["raw_records"]) == [100000, 120000]
    assert f02_int["adjudication"][0]["state"] == "active"
    assert "内部策略" in f02_int["adjudication"][0]["note"]
    assert "note" not in f02_ext["adjudication"][0]


def test_stale_fingerprint_sensitivity_and_isolation():
    c, q0_key = _make_rich_case()
    fp_ev_0 = deliverables.deliverable_fingerprint(c, "evidence")
    fp_ib_0 = deliverables.deliverable_fingerprint(c, "internal")
    fp_cl_0 = deliverables.deliverable_fingerprint(c, "client_checklist")
    fp_ft_0 = facts_export.facts_fingerprint(c)

    # 1) 改 OCR 原文（E02）→ evidence / internal / facts 全部准确标过期
    c_ocr = copy.deepcopy(c)
    c_ocr["docs"][1]["spans"][0]["text"] = "2025年2月15日银行回单记载收款 180,000.00 元，另一份对账单记载 100,000.00 元。"
    c_ocr["docs"][1]["text"][0] = c_ocr["docs"][1]["spans"][0]["text"]
    assert deliverables.deliverable_fingerprint(c_ocr, "evidence") != fp_ev_0
    assert deliverables.deliverable_fingerprint(c_ocr, "internal") != fp_ib_0
    assert facts_export.facts_fingerprint(c_ocr) != fp_ft_0

    # 2) 页面旋转（E01 rotation=90）→ evidence / internal / facts 全部准确标过期
    c_rot = copy.deepcopy(c)
    c_rot["docs"][0]["rotation"] = 90
    assert deliverables.deliverable_fingerprint(c_rot, "evidence") != fp_ev_0
    assert deliverables.deliverable_fingerprint(c_rot, "internal") != fp_ib_0
    assert facts_export.facts_fingerprint(c_rot) != fp_ft_0

    # 3) 原件 SHA 变更（sources[0].sha）→ evidence / internal / facts 全部准确标过期
    c_sha = copy.deepcopy(c)
    c_sha["sources"][0]["sha"] = "f" * 64
    assert deliverables.deliverable_fingerprint(c_sha, "evidence") != fp_ev_0
    assert deliverables.deliverable_fingerprint(c_sha, "internal") != fp_ib_0
    assert facts_export.facts_fingerprint(c_sha) != fp_ft_0

    # 4) 仅修订证据目录证明目的 → 仅 evidence 标过期，internal 与 client_checklist 不误报
    c_purp = copy.deepcopy(c)
    deliverables.apply_deliverable_op(c_purp, dict(op="evidence_meta", doc="E01", form="原件", purpose="证明协议签署及价款约定。"))
    assert deliverables.deliverable_fingerprint(c_purp, "evidence") != fp_ev_0
    assert deliverables.deliverable_fingerprint(c_purp, "internal") == fp_ib_0
    assert deliverables.deliverable_fingerprint(c_purp, "client_checklist") == fp_cl_0

    # 5) 仅修改委托人补证问题的律师内部批注 note → 仅 internal 标过期，client_checklist 与 evidence 不误报
    c_note = copy.deepcopy(c)
    deliverables.apply_deliverable_op(c_note, dict(op="gap_check", key=q0_key, done=False, note="内部批注更新：明天电话追问"))
    assert deliverables.deliverable_fingerprint(c_note, "internal") != fp_ib_0
    assert deliverables.deliverable_fingerprint(c_note, "client_checklist") == fp_cl_0
    assert deliverables.deliverable_fingerprint(c_note, "evidence") == fp_ev_0


def test_view_deduplication_and_client_checklist_docx_and_http():
    c, _ = _make_rich_case()

    # 1) 验证单次 app.view(c) 内 reconcile / audit / build_* 均只调用 1 次
    counts = {"reconcile": 0, "audit": 0, "build_ev": 0, "build_ib": 0, "build_dm": 0}
    orig_rec, orig_aud = decisions.reconcile, evidence.audit
    orig_ev, orig_ib, orig_dm = deliverables.build_evidence_list, deliverables.build_internal_brief, facts_export.build_delivery_model

    def _wrap(k, fn):
        def _f(*a, **kw):
            counts[k] += 1
            return fn(*a, **kw)
        return _f

    decisions.reconcile = _wrap("reconcile", orig_rec)
    evidence.audit = _wrap("audit", orig_aud)
    deliverables.build_evidence_list = _wrap("build_ev", orig_ev)
    deliverables.build_internal_brief = _wrap("build_ib", orig_ib)
    facts_export.build_delivery_model = _wrap("build_dm", orig_dm)

    with TemporaryDirectory() as td:
        root = Path(td)
        cid = c["id"]
        for d in c["docs"]:
            (root / cid / d["id"]).mkdir(parents=True)
        cpath = root / cid / "case.json"
        cpath.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")

        saved_root = app.ROOT
        app.ROOT = root
        try:
            app.view(c)
            assert counts == {"reconcile": 1, "audit": 1, "build_ev": 1, "build_ib": 1, "build_dm": 1}, counts
            # 未手工固化分组时（自动智能成组路径）也必须保持各仅调用 1 次
            c_auto = test_p1_deliverables._make_p1_case(with_mode_a=True)
            (root / c_auto["id"]).mkdir(parents=True)
            for k in counts:
                counts[k] = 0
            app.view(c_auto)
            assert counts == {"reconcile": 1, "audit": 1, "build_ev": 1, "build_ib": 1, "build_dm": 1}, counts

            # 恢复原函数继续测 HTTP API 与独立委托人清单导出
            decisions.reconcile, evidence.audit = orig_rec, orig_aud
            deliverables.build_evidence_list, deliverables.build_internal_brief, facts_export.build_delivery_model = orig_ev, orig_ib, orig_dm

            client = app.app.test_client()
            h0 = hashlib.sha256(cpath.read_bytes()).hexdigest()

            r_ext = client.get(f"/api/{cid}/snapshot?audience=external")
            r_cli = client.get(f"/api/{cid}/snapshot?audience=client_checklist")
            r_bad = client.get(f"/api/{cid}/snapshot?audience=invalid")
            assert r_ext.status_code == 200 and r_ext.get_json()["audience"] == "external"
            assert r_cli.status_code == 200 and r_cli.get_json()["audience"] == "client_checklist"
            assert r_bad.status_code == 400

            # 独立《委托人补证核实清单》A4 .docx：字节级复现 + 零内部批注泄漏 + 不改 case.json
            r_doc1 = client.get(f"/api/{cid}/deliverables/export/client_checklist")
            r_doc2 = client.get(f"/api/{cid}/deliverables/export/client_checklist")
            assert r_doc1.status_code == 200 and r_doc2.status_code == 200
            assert r_doc1.data == r_doc2.data, "委托人补证清单必须字节级可复现"
            assert r_doc1.headers.get("X-Snapshot-Revision")
            assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h0, "GET 导出绝不能改动 case.json"

            doc_obj = Document(io.BytesIO(r_doc1.data))
            assert abs(doc_obj.sections[0].page_width.mm - 210.0) < 0.5
            assert abs(doc_obj.sections[0].page_height.mm - 297.0) < 0.5
            cli_txt = test_p1_deliverables._docx_all_text(r_doc1.data)
            assert "补证核实清单" in cli_txt
            assert "内部批注：委托人容易记混" not in cli_txt
            assert "内部策略：庭前暂不主动披露" not in cli_txt
            assert "供货框架协议（重复拍）" not in cli_txt
            assert "严禁直接对外提交" not in cli_txt
        finally:
            decisions.reconcile, evidence.audit = orig_rec, orig_aud
            deliverables.build_evidence_list, deliverables.build_internal_brief, facts_export.build_delivery_model = orig_ev, orig_ib, orig_dm
            app.ROOT = saved_root


if __name__ == "__main__":
    test_readonly_and_audience_whitelist_isolation()
    test_stale_fingerprint_sensitivity_and_isolation()
    test_view_deduplication_and_client_checklist_docx_and_http()
    print("PASS WP1 统一只读快照层与受众硬隔离全部回归测试通过（三受众隔离、裁决不覆盖原文、5项过期补盲、view去重、独立委托人清单A4字节复现）")
