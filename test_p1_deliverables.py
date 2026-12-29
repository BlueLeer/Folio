"""P1 交付底座专项回归测试（新版通用证据目录 + 内部核验底稿与补证清单）：
1. 纯本地断网无 case_facts 兜底生成 + 模式 A 有 case_facts 增强生成；
2. 对外《证据目录》与内部《核验底稿》严格物理隔离（剔除材料、冲突策略绝不泄漏至对外稿）；
3. 两份 A4 Word (.docx) 显式尺寸校验 + 字节级 SHA-256 可复现；
4. GET 导出绝不改动 case.json + 分类型侧车过期联动（改证据目录仅标证据目录过期，改补证仅标内部底稿过期）；
5. 律师修订的证明目的、证据形态、剔除状态与补证勾选在非破坏性重新整理后完整继承。
"""

import hashlib
import io
import json
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document

import app
import case_facts
import deliverables
import pack as pack_mod
import reorganize


def _docx_all_text(raw_bytes):
    d = Document(io.BytesIO(raw_bytes))
    parts = [p.text for p in d.paragraphs]
    for tbl in d.tables:
        for row in tbl.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def _make_p1_case(with_mode_a=True):
    cid = uuid.uuid4().hex
    d1_spans = [
        dict(id="D1-S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="2025年1月10日双方签订《供货框架协议》，约定货款总计 200,000.00 元。", score=1.0),
    ]
    d2_spans = [
        dict(id="D2-S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="2025年2月15日银行回单记载收款 120,000.00 元，另一份对账单记载 100,000.00 元。", score=1.0),
    ]
    d3_spans = [
        dict(id="D3-S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="微信单方自述：买方负责人称剩余尾款将于月底结清。", score=1.0, bubble="右侧"),
    ]
    d4_spans = [
        dict(id="D4-S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="2025年1月10日《供货框架协议》重复拍摄副本。", score=1.0),
    ]

    def _mk_doc(eid, title, cat, prof, fname, spans, items):
        return dict(
            id=eid,
            title=title,
            filename=fname,
            category=cat,
            kind="其他",
            profile=prof,
            pages=1,
            page=0,
            checked=False,
            doubtful=any(it.get("status") == "doubtful" for it in items),
            refs=[[eid, 0]],
            page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": len(spans)}],
            spans=spans,
            text=["\n".join(s["text"] for s in spans)],
            items=items,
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

    docs = [
        _mk_doc(
            "E01",
            "供货框架协议",
            "合同协议",
            None,
            "contract.pdf",
            d1_spans,
            [dict(id="I1", code="c1", page=0, title="合同价款", text=d1_spans[0]["text"], status="confirmed", key=True, sid="D1-S1", sids=["D1-S1"], box=d1_spans[0]["box"], regions=[d1_spans[0]["box"]])],
        ),
        _mk_doc(
            "E02",
            "银行转账回单",
            "收付款记录",
            "bank",
            "bank.png",
            d2_spans,
            [dict(id="I2", code="b1", page=0, title="收款金额", text=d2_spans[0]["text"], status="doubtful", key=True, verify="金额清晰度待核对原件", sid="D2-S1", sids=["D2-S1"], box=d2_spans[0]["box"], regions=[d2_spans[0]["box"]])],
        ),
        _mk_doc(
            "E03",
            "微信沟通截图",
            "沟通记录",
            "chat",
            "chat.png",
            d3_spans,
            [dict(id="I3", code="m1", page=0, title="右侧消息", text=d3_spans[0]["text"], status="pending", key=True, sid="D3-S1", sids=["D3-S1"], box=d3_spans[0]["box"], regions=[d3_spans[0]["box"]])],
        ),
        _mk_doc(
            "E04",
            "供货框架协议（重复拍）",
            "合同协议",
            None,
            "dup.jpg",
            d4_spans,
            [dict(id="I4", code="c4", page=0, title="重复副本", text=d4_spans[0]["text"], status="pending", key=False, sid="D4-S1", sids=["D4-S1"], box=d4_spans[0]["box"], regions=[d4_spans[0]["box"]])],
        ),
    ]
    c = dict(
        id=cid,
        name="P1合成交付测试案",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="",
        sources=[
            dict(id=d["id"], filename=d["filename"], pages=1, sha=str(i) * 64, page_records=d["page_records"])
            for i, d in enumerate(docs, 1)
        ],
        docs=docs,
        records=[],
        confirmations=[],
        custom_facts=[],
        version=1,
        created="12-29 17:20",
        exports={},
        history=[],
    )
    if with_mode_a:
        raw = dict(
            cause="买卖合同纠纷",
            facts=[
                dict(id="F01", t="agree", title="约定货款总额20万元", state="agr", key=True, recs=[dict(d="E01", ln=1, s="2025-01-10", p="day", amt=200000)]),
                dict(
                    id="F02",
                    t="pay",
                    title="2025年2月收款金额",
                    state="occ",
                    key=True,
                    recs=[
                        dict(d="E02", ln=1, s="2025-02-15", p="day", amt=120000),
                        dict(d="E02", ln=1, s="2025-02-15", p="day", amt=100000),
                    ],
                ),
                dict(id="F03", t="comm", title="尾款月底结清表述", state="occ", key=True, recs=[dict(d="E03", ln=1, stmt=True)]),
            ],
        )
        b, _ = case_facts.verify_and_ground(c, raw, engine="test")
        c["case_facts"] = b
    return c


def test_offline_fallback_and_mode_a_separation():
    # 1) 纯本地离线模式（无 case_facts）：照常产出完整证据目录、内部底稿与 Word 交付件
    c_local = _make_p1_case(with_mode_a=False)
    ev_local = deliverables.build_evidence_list(c_local)
    ib_local = deliverables.build_internal_brief(c_local)
    assert ev_local["included_count"] == 4 and ev_local["has_case_facts"] is False
    assert ib_local["summary"]["doubtful_items"] == 1 and len(ib_local["client_questions"]) >= 1
    b_ev_local = deliverables.export_evidence_docx(c_local)
    b_ib_local = deliverables.export_internal_docx(c_local)
    assert len(b_ev_local) > 2000 and len(b_ib_local) > 2000

    # 2) 模式 A 增强模式 + 物理隔离校验：剔除重复副本 E04 后，对外证据目录绝对不包含 E04 与内部冲突策略
    c = _make_p1_case(with_mode_a=True)
    deliverables.apply_deliverable_op(c, dict(op="evidence_meta", doc="E04", excluded=True, note="重复拍摄不入目录"))

    ev = deliverables.build_evidence_list(c)
    ib = deliverables.build_internal_brief(c)
    assert ev["included_count"] == 3 and ev["excluded_count"] == 1
    by_doc = {r["doc_id"]: r for r in ev["rows"]}
    assert by_doc["E01"]["code"] == "证1" and "约定" in by_doc["E01"]["purpose"]
    assert by_doc["E03"]["code"] == "证3" and "单方" in by_doc["E03"]["purpose"]
    assert by_doc["E04"]["excluded"] is True and by_doc["E04"]["code"] == "未入"

    # 内部底稿必须识别出：金额分歧 + 单方陈述 F03 + 存疑项 I2 + 剔除记录 E04
    assert ib["summary"]["conflicts_pending"] >= 1
    assert ib["summary"]["stmt_only_facts"] == 1
    assert ib["summary"]["excluded_docs"] == 1
    cats = {q["category"] for q in ib["client_questions"]}
    assert {"冲突核实", "单方陈述补证", "原件待辨"}.issubset(cats), cats

    # 3) A4 页面尺寸 + 字节级可复现 + 物理隔离验证
    ev_docx_1 = deliverables.export_evidence_docx(c)
    ev_docx_2 = deliverables.export_evidence_docx(c)
    assert ev_docx_1 == ev_docx_2, "对外《证据目录》必须字节级可复现"
    ev_doc_obj = Document(io.BytesIO(ev_docx_1))
    assert abs(ev_doc_obj.sections[0].page_width.mm - 210.0) < 0.5
    assert abs(ev_doc_obj.sections[0].page_height.mm - 297.0) < 0.5
    ev_txt = _docx_all_text(ev_docx_1)
    assert "供货框架协议（重复拍）" not in ev_txt, "已剔除材料绝不得出现在对外《证据目录》中"
    assert "严禁直接对外提交" not in ev_txt
    assert "金额/口径差异待核" not in ev_txt, "内部冲突分析绝不得泄漏进对外《证据目录》"

    ib_docx_1 = deliverables.export_internal_docx(c)
    ib_docx_2 = deliverables.export_internal_docx(c)
    assert ib_docx_1 == ib_docx_2, "内部《核验底稿》必须字节级可复现"
    ib_txt = _docx_all_text(ib_docx_1)
    assert "严禁直接对外提交" in ib_txt
    assert "给委托人的补证核实清单" in ib_txt
    assert "供货框架协议（重复拍）" in ib_txt, "内部底稿应记录被剔除不入目录的材料"


def test_http_api_staleness_and_reorganize_inheritance():
    c = _make_p1_case(with_mode_a=True)
    with TemporaryDirectory() as td:
        root = Path(td)
        cid = c["id"]
        for d in c["docs"]:
            (root / cid / d["id"]).mkdir(parents=True)
        cpath = root / cid / "case.json"
        cpath.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")

        saved_root = app.ROOT
        try:
            app.ROOT = root
            client = app.app.test_client()
            hdr = lambda ver: {"X-Case": "local", "X-Version": str(ver)}

            # 1) 分别导出证据目录与内部底稿：均不改 case.json 字节，且各自初始有效
            h0 = hashlib.sha256(cpath.read_bytes()).hexdigest()
            r1 = client.get(f"/api/{cid}/deliverables/export/evidence?v=1")
            r2 = client.get(f"/api/{cid}/deliverables/export/internal?v=1")
            assert r1.status_code == 200 and r2.status_code == 200
            assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h0, "GET 导出绝不能改 case.json"

            v1 = client.get(f"/api/{cid}").get_json()
            est1 = v1["deliverables"]["export_status"]
            assert est1["evidence"]["is_stale"] is False
            assert est1["internal"]["is_stale"] is False
            assert est1["any_stale"] is False

            # 2) 修订证据目录证明目的与形态 → 证据目录立即标过期，内部底稿不受无关字段误触发
            r_ed = client.post(
                f"/api/{cid}/deliverables",
                headers=hdr(v1["version"]),
                json=dict(op="evidence_meta", doc="E01", form="原件", purpose="证明双方于2025年1月10日签订供货框架协议。"),
            )
            assert r_ed.status_code == 200
            v2 = r_ed.get_json()
            assert v2["deliverables"]["export_status"]["evidence"]["is_stale"] is True
            assert v2["deliverables"]["export_status"]["internal"]["is_stale"] is False
            assert v2["deliverables"]["export_status"]["any_stale"] is True

            # 3) 新增一条自定义补证问题并勾选完成 → 内部底稿标过期
            r_add = client.post(
                f"/api/{cid}/deliverables",
                headers=hdr(v2["version"]),
                json=dict(op="add_gap", question="请补充2025年2月完整对账签收单。"),
            )
            assert r_add.status_code == 200
            v3 = r_add.get_json()
            assert v3["deliverables"]["export_status"]["internal"]["is_stale"] is True
            q_custom = next(q for q in v3["deliverables"]["internal"]["client_questions"] if q["custom"])

            r_chk = client.post(
                f"/api/{cid}/deliverables",
                headers=hdr(v3["version"]),
                json=dict(op="gap_check", key=q_custom["key"], done=True),
            )
            assert r_chk.status_code == 200
            v4 = r_chk.get_json()
            assert v4["deliverables"]["internal"]["summary"]["questions_done"] == 1

            # 4) 重新整理后，律师修订的证据目录元数据和补证勾选完整继承，且原案零改动
            h_before_reorg = hashlib.sha256(cpath.read_bytes()).hexdigest()
            new_c, _ = reorganize.reorganize_case(root, cid, use_ai=False)
            assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h_before_reorg
            new_ev = deliverables.build_evidence_list(new_c)
            new_ib = deliverables.build_internal_brief(new_c)
            e01_new = next(r for r in new_ev["rows"] if r["doc_id"] == "E01")
            assert e01_new["form"] == "原件" and e01_new["purpose_edited"] is True
            assert new_ib["summary"]["questions_done"] == 1
            assert any(q["custom"] and q["done"] for q in new_ib["client_questions"])
        finally:
            app.ROOT = saved_root


if __name__ == "__main__":
    test_offline_fallback_and_mode_a_separation()
    test_http_api_staleness_and_reorganize_inheritance()
    print("PASS P1 交付底座全部回归测试通过（纯本地兜底+模式A增强、内外稿物理隔离、A4字节复现、分类型过期联动、跨重整继承）")
