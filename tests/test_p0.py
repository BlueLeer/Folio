"""P0 收口专项回归测试：
1. A4 显式页面尺寸 + Markdown 原生 HTML 转义 + 字节可复现 .docx；
2. redo 局部重做保留 agr / est 状态，时间线/HTML 清晰区分 est 与 stmt_only；
3. 人工 split / merge / ocr 自动触发 case_facts.rebind_case_facts 同步坐标与裁决；
4. 侧车 exports.json 导出版本与过期联动（改裁决/OCR 后旧稿立刻标过期，且 GET 导出零修改 case.json）；
5. 后台异步任务队列（?async=1 立即 202 返回、不阻塞读取、错误隔离）。
"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import hashlib
import io
import json
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document

import app
from folio.facts import case_facts
from folio.facts import exporter as facts_export
from folio.core import jobs
from folio.classic import pack as pack_mod


def _make_two_page_case():
    cid = uuid.uuid4().hex
    spans = [
        dict(id="S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="第一页：合同约定货款总额为 100,000.00 元，2025年3月1日签订。", score=1.0),
        dict(id="S2", page=0, box=[0.1, 0.2, 0.7, 0.03], text="备注测试：<script>alert(1)</script><img src=x onerror=alert(2)>", score=1.0),
        dict(id="S3", page=1, box=[0.1, 0.1, 0.7, 0.03], text="第二页：银行回单记载 2025年3月5日转账 100,000.00 元，另一份回执记为 2025年3月8日。", score=1.0),
        dict(id="S4", page=1, box=[0.1, 0.2, 0.7, 0.03], text="第二页推算：按月息 1% 试算利息 1,000.00 元。", score=1.0),
    ]
    doc = dict(
        id="E01",
        title="合成测试合同与回单",
        filename="synth.pdf",
        category="合同协议",
        kind="其他",
        pages=2,
        page=0,
        checked=False,
        doubtful=False,
        refs=[["E01", 0], ["E01", 1]],
        page_records=[
            {"page": 0, "status": "parsed", "reason": "", "span_count": 2},
            {"page": 1, "status": "parsed", "reason": "", "span_count": 2},
        ],
        spans=spans,
        text=[
            "\n".join(s["text"] for s in spans if s["page"] == 0),
            "\n".join(s["text"] for s in spans if s["page"] == 1),
        ],
        items=[
            dict(id="IT1", code="p0", page=0, title="合同价款", text=spans[0]["text"], status="pending", key=True, sid="S1", sids=["S1"], box=spans[0]["box"], regions=[spans[0]["box"]]),
            dict(id="IT2", code="p1", page=1, title="回单记载", text=spans[2]["text"], status="pending", key=True, sid="S3", sids=["S3"], box=spans[2]["box"], regions=[spans[2]["box"]]),
        ],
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
    return dict(
        id=cid,
        name="P0合成测试案卷",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="",
        sources=[dict(id="E01", filename="synth.pdf", pages=2, sha="0" * 64, page_records=doc["page_records"])],
        docs=[doc],
        records=[],
        confirmations=[],
        custom_facts=[],
        version=1,
        created="12-29 16:40",
        exports={},
        history=[],
    )


def test_redo_preserves_agr_est_and_export_hardening():
    c = _make_two_page_case()
    # 1) 首轮给两条单记载事实（agr 和 est）故意放无效行号 ln=99，触发拒收与 redo ticket
    raw = dict(
        cause="买卖合同纠纷",
        summary="含 <script>evil()</script> 摘要测试",
        facts=[
            dict(id="F01", t="agree", title="合同约定货款总额", state="agr", key=True, recs=[dict(d="E01", ln=99, s="2025-03-01", p="day", amt=100000)]),
            dict(id="F02", t="pay", title="月息试算金额", state="est", key=False, recs=[dict(d="E01", ln=99, amt=1000)]),
            dict(
                id="F03",
                t="pay",
                title="付款到账日期",
                state="occ",
                key=True,
                recs=[
                    dict(d="E01", ln=3, s="2025-03-05", p="day", amt=100000),
                    dict(d="E01", ln=3, s="2025-03-08", p="day", amt=100000),
                ],
            ),
            dict(id="F04", t="other", title="备注原始标签测试", state="occ", key=False, recs=[dict(d="E01", ln=2, stmt=True)]),
        ],
    )
    b1, rep1 = case_facts.verify_and_ground(c, raw, engine="test")
    assert len(rep1["redo"]) == 2
    by_fid = {t["fact_id"]: t for t in rep1["redo"]}
    assert by_fid["F01"]["fact_state"] == "agr" and by_fid["F01"]["fact_type"] == "agree"
    assert by_fid["F02"]["fact_state"] == "est" and by_fid["F02"]["fact_type"] == "pay"

    # 2) 局部 redo 修复：必须保留 agr 与 est，不得降级成 occ
    patch = dict(
        fixes=[
            dict(redo_id=by_fid["F01"]["redo_id"], entry=dict(d="E01", ln=1, s="2025-03-01", p="day", amt=100000)),
            dict(redo_id=by_fid["F02"]["redo_id"], entry=dict(d="E01", ln=4, amt=1000)),
        ]
    )
    b2, rep2 = case_facts.merge_redo_patch(c, b1, patch, rep1["redo"])
    assert rep2["fixed"] == 2 and rep2["still_failed"] == 0
    fmap = {f["id"]: f for f in b2["facts"]}
    assert fmap["F01"]["state"] == "agr" and fmap["F01"]["t"] == "agree"
    assert fmap["F02"]["state"] == "est" and fmap["F02"]["t"] == "pay"

    c["case_facts"] = b2

    # 3) Word 显式 A4 页面尺寸 + 字节可复现
    docx1 = facts_export.export_docx(c)
    docx2 = facts_export.export_docx(c)
    assert docx1 == docx2, "同输入导出 Word 必须字节级可复现"
    d_obj = Document(io.BytesIO(docx1))
    sec0 = d_obj.sections[0]
    assert abs(sec0.page_width.mm - 210.0) < 0.5 and abs(sec0.page_height.mm - 297.0) < 0.5

    # 4) Markdown 原始 HTML 标签必须转义
    md = facts_export.export_md(c)
    assert "<script>" not in md and "<img " not in md and "&lt;script>" in md

    # 5) 离线 HTML 明确区分 est 与 stmt_only 且无 XSS（单方陈述只标「单方陈述」，不与「已发生」混标）
    html_out = facts_export.export_html(c)
    assert "class='tag est'" in html_out and "class='tag warn'>单方陈述</span>" in html_out
    assert "<script>alert" not in html_out and "<script>evil" not in html_out


def test_split_merge_rebind_export_staleness_and_async_jobs():
    c = _make_two_page_case()
    raw = dict(
        cause="买卖合同纠纷",
        facts=[
            dict(id="F01", t="agree", title="合同签订价款", state="agr", key=True, recs=[dict(d="E01", ln=1, s="2025-03-01", p="day", amt=100000)]),
            dict(
                id="F02",
                t="pay",
                title="付款日期分歧",
                state="occ",
                key=True,
                recs=[
                    dict(d="E01", ln=3, s="2025-03-05", p="day", amt=100000),
                    dict(d="E01", ln=3, s="2025-03-08", p="day", amt=100000),
                ],
            ),
        ],
    )
    b, _ = case_facts.verify_and_ground(c, raw, engine="test")
    c["case_facts"] = b

    with TemporaryDirectory() as td:
        root = Path(td)
        cid = c["id"]
        (root / cid / "E01").mkdir(parents=True)
        cpath = root / cid / "case.json"
        cpath.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")

        saved_root = app.ROOT
        try:
            app.ROOT = root
            client = app.app.test_client()
            hdr = lambda ver: {"X-Case": "local", "X-Version": str(ver)}

            # 1) 导出 docx：不得修改 case.json，侧车 exports.json 记录版本与指纹，初始 is_stale=False
            h_before = hashlib.sha256(cpath.read_bytes()).hexdigest()
            r_exp = client.get(f"/api/{cid}/facts/export/docx?v=1")
            assert r_exp.status_code == 200
            assert r_exp.headers.get("X-Export-Version") == "v1"
            assert len(r_exp.headers.get("X-Export-Fingerprint") or "") == 16
            assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h_before, "GET 导出绝不能改 case.json"
            assert (root / cid / "exports.json").exists()

            v1 = client.get(f"/api/{cid}").get_json()
            assert v1["facts_export_status"]["has_exports"] is True
            assert v1["facts_export_status"]["is_stale"] is False

            # 2) 律师裁决后，旧导出立刻标为过期（is_stale=True）
            t0 = v1["decision_view"]["targets"][0]
            r_dec = client.post(
                f"/api/{cid}/decision",
                headers=hdr(v1["version"]),
                json=dict(
                    target_key=t0["target_key"],
                    op="adopt",
                    chosen_option_sig=t0["options"][0]["sig"],
                    fingerprint=t0["fingerprint"],
                ),
            )
            assert r_dec.status_code == 200
            v2 = r_dec.get_json()
            assert v2["facts_export_status"]["is_stale"] is True
            assert v2["facts_export_status"]["history"][0]["stale"] is True

            # 3) 重新导出后，最新导出有效，旧导出仍标过期
            r_exp2 = client.get(f"/api/{cid}/facts/export/md?v={v2['version']}")
            assert r_exp2.status_code == 200
            v2b = client.get(f"/api/{cid}").get_json()
            assert v2b["facts_export_status"]["is_stale"] is False
            assert v2b["facts_export_status"]["history"][0]["stale"] is False
            assert v2b["facts_export_status"]["history"][1]["stale"] is True

            # 4) 手工拆分材料 E01（第 2 页拆成新材料 E02）→ case_facts 自动重绑到 E02 第 0 页
            r_sp = client.post(
                f"/api/{cid}/reading",
                headers=hdr(v2b["version"]),
                json=dict(op="split", doc="E01", at=1, title="回单单页"),
            )
            assert r_sp.status_code == 200
            v3 = r_sp.get_json()
            f02_recs = next(f["recs"] for f in v3["case_facts"]["facts"] if f["id"] == "F02")
            assert all(r["d"] == "E02" and r["page"] == 0 for r in f02_recs), f02_recs
            # 拆页后导出指纹也随之变化 → 上次导出自动标过期
            assert v3["facts_export_status"]["is_stale"] is True

            # 5) 合并 E02 回 E01 → case_facts 自动重绑回 E01 第 1 页
            r_mg = client.post(
                f"/api/{cid}/reading",
                headers=hdr(v3["version"]),
                json=dict(op="merge", doc="E01", other="E02"),
            )
            assert r_mg.status_code == 200
            v4 = r_mg.get_json()
            f02_recs_back = next(f["recs"] for f in v4["case_facts"]["facts"] if f["id"] == "F02")
            assert all(r["d"] == "E01" and r["page"] == 1 for r in f02_recs_back), f02_recs_back

            # 6) 异步后台重新整理（?async=1）：立即 202 返回，不阻塞普通 GET 读取，完成后产出独立副本
            r_job = client.post(
                f"/api/{cid}/reorganize?async=1",
                headers=hdr(v4["version"]),
                json=dict(use_ai=False, async_mode=True, label="异步测试"),
            )
            assert r_job.status_code == 202
            job_info = r_job.get_json()
            jid = job_info["id"]
            # 期间读取原案立刻响应 200
            assert client.get(f"/api/{cid}").status_code == 200
            deadline = time.time() + 15
            final_job = None
            while time.time() < deadline:
                jr = client.get(f"/api/jobs/{jid}").get_json()
                if jr["status"] in ("done", "error"):
                    final_job = jr
                    break
                time.sleep(0.05)
            assert final_job and final_job["status"] == "done", final_job
            new_cid = final_job["result"]["cid"]
            assert new_cid != cid and (root / new_cid / "case.json").exists()

            # 7) 后台任务错误隔离测试
            bad_j = jobs.submit("test_fail", "预期失败任务", lambda rep: (_ for _ in ()).throw(RuntimeError("模拟异常")))
            deadline = time.time() + 5
            while time.time() < deadline:
                cur = jobs.get_job(bad_j["id"])
                if cur["status"] in ("done", "error"):
                    assert cur["status"] == "error" and "模拟异常" in cur["error"]
                    break
                time.sleep(0.02)
        finally:
            app.ROOT = saved_root


if __name__ == "__main__":
    test_redo_preserves_agr_est_and_export_hardening()
    test_split_merge_rebind_export_staleness_and_async_jobs()
    print("PASS P0 全部回归测试通过（显式A4、MD防HTML注入、redo保agr/est、拆并自动重绑、导出过期联动、非阻塞后台任务）")
