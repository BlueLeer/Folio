"""A 步回归与改前后对比测试：行号 ln 引用、严格金额/日期/算式边界、定点 redo 与补传增量精读。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
import json
from pathlib import Path

from folio.facts import case_facts
from folio.ai import llm_bridge


def _sample_case():
    d1 = dict(
        id="E01",
        title="借款合同",
        filename="contract.pdf",
        pages=2,
        profile=None,
        spans=[
            dict(id="S1", page=0, box=[0.1, 0.1, 0.7, 0.03], text="借款人：李四，出借人：张三。", score=1.0),
            dict(id="S2", page=0, box=[0.1, 0.2, 0.7, 0.03], text="借款本金人民币1000元，签订日期2024年3月1日。", score=1.0),
            dict(id="S3", page=1, box=[0.1, 0.1, 0.7, 0.03], text="第二页：约定还款日2024年9月1日。", score=1.0),
        ],
        text=["借款人：李四，出借人：张三。\n借款本金人民币1000元，签订日期2024年3月1日。", "第二页：约定还款日2024年9月1日。"],
        items=[],
    )
    d2 = dict(
        id="E02",
        title="转账回单",
        filename="bank.jpg",
        pages=1,
        profile=None,
        spans=[
            dict(id="B1", page=0, box=[0.1, 0.2, 0.6, 0.03], text="交易日期：2024-03-03 实付金额：900.00元", score=1.0),
            dict(id="B2", page=0, box=[0.1, 0.3, 0.6, 0.03], text="附言：预扣息80元", score=1.0),
        ],
        text=["交易日期：2024-03-03 实付金额：900.00元\n附言：预扣息80元"],
        items=[],
    )
    return dict(id="a" * 32, name="借贷测试", brief="", docs=[d1, d2])


def test_step_a_strict_ln_numeric_date_and_syntax_guards():
    """GPT 高风险守卫：100 不得命中 1000、raw 与 s 不一致必须清空、非法算式不崩溃、无效 ln 不回退 q、跨页 ln 拒绝。"""
    c = _sample_case()
    raw = {
        "cause": "民间借贷",
        "facts": [
            {
                "id": "F01",
                "t": "pay",
                "title": "签署借款合同",
                "recs": [
                    # 合法 ln=2，但故意传错金额 amt=100（原文是1000）与错日期 s=2025-09-09（原文2024年3月1日）
                    {"d": "E01", "ln": 2, "raw": "2024年3月1日", "s": "2025-09-09", "p": "day", "amt": 100},
                    # 越界 ln=99 即使附带合法 q 也绝不回退
                    {"d": "E01", "ln": 99, "q": "借款本金人民币1000元"},
                    # 跨页 ln=2..3 必须拒绝
                    {"d": "E01", "ln": 2, "ln_end": 3},
                ],
            }
        ],
        "checks": [
            {"title": "坏算式不崩溃", "expr": "1+", "equals": 2, "d": "E02", "ln": 1},
        ],
    }
    bundle, rep = case_facts.verify_and_ground(c, raw, engine="test")
    assert len(bundle["facts"]) == 1
    r0 = bundle["facts"][0]["recs"][0]
    assert r0["q"] == "借款本金人民币1000元，签订日期2024年3月1日。", "仅传 ln 时本地自动回填原句"
    assert r0["sids"] == ["S2"] and r0["regions"] == [[0.1, 0.2, 0.7, 0.03]]
    assert r0["amt"] is None, "100 不得误匹配原文中的 1000"
    assert r0["s"] == "", "s=2025-09-09 与 raw=2024年3月1日 不一致，必须清空"
    assert rep["stats"]["recs_rejected"] == 2 and len(rep["redo"]) == 2
    assert any("算式" in w for w in rep["warnings"])


def test_step_a_surgical_redo_and_incremental_merge():
    """定点 redo 绝不改已通过事实并拒绝越权 patch；增量合并保旧编号、检出新冲突、重放幂等。"""
    c = _sample_case()
    # 首轮：F01 记载1正确，记载2故意写错材料 E99 触发 R01 退回票据
    raw1 = {
        "cause": "民间借贷",
        "facts": [
            {
                "id": "F01",
                "t": "pay",
                "title": "张三向李四出借款项",
                "recs": [
                    {"d": "E01", "ln": 2, "raw": "2024年3月1日", "s": "2024-03-01", "p": "day", "amt": 1000, "nature": "合同本金"},
                    {"d": "E99", "ln": 1, "raw": "2024-03-03", "s": "2024-03-03", "p": "day", "amt": 900},
                ],
            }
        ],
    }
    b1, r1 = case_facts.verify_and_ground(c, raw1, covered_docs=["E01", "E02"])
    assert len(r1["redo"]) == 1 and r1["redo"][0]["redo_id"] == "R01"
    orig_rec0 = copy.deepcopy(b1["facts"][0]["recs"][0])

    # 定点 redo：只修 R01，同时掺入一个越权 R99 试图注入假数据 → R01 通过，R99 被忽略，首条记载零改动
    patch = {
        "fixes": [
            {"redo_id": "R01", "entry": {"d": "E02", "ln": 1, "raw": "2024-03-03", "s": "2024-03-03", "p": "day", "amt": 900, "nature": "实付转账"}},
            {"redo_id": "R99", "entry": {"d": "E02", "ln": 2}},
        ]
    }
    b2, redo_rep = case_facts.merge_redo_patch(c, b1, patch, r1["redo"])
    assert redo_rep["fixed"] == 1 and redo_rep["still_failed"] == 0
    assert b2["facts"][0]["recs"][0] == orig_rec0, "已通过的首条记载必须字节级保持不变"
    assert len(b2["facts"][0]["recs"]) == 2
    assert {x["kind"] for x in b2["conflicts"]} == {"date_conflict", "amount_conflict"}

    # 补传 2 份新材料 E03（对 F01 追加一条新记载）、E04（引入新事实催款函）
    c["docs"].append(
        dict(
            id="E03", title="补充说明", filename="add1.jpg", pages=1, profile=None,
            spans=[dict(id="A1", page=0, box=[0.1, 0.1, 0.6, 0.03], text="确认2024年3月5日又补付100元。", score=1.0)],
            text=["确认2024年3月5日又补付100元。"], items=[],
        )
    )
    c["docs"].append(
        dict(
            id="E04", title="催款函", filename="add2.jpg", pages=1, profile=None,
            spans=[dict(id="A2", page=0, box=[0.1, 0.1, 0.6, 0.03], text="2024年10月1日发出书面催款函。", score=1.0)],
            text=["2024年10月1日发出书面催款函。"], items=[],
        )
    )
    inc_pkt = case_facts.export_incremental_packet(c, b2)
    assert [d["id"] for d in inc_pkt["docs"]] == ["E03", "E04"], "增量包只应发送新增未覆盖材料"
    assert inc_pkt["next_fact_num"] == 2

    delta = {
        "append_recs": [
            {"fact_id": "F01", "recs": [{"d": "E03", "ln": 1, "raw": "2024年3月5日", "s": "2024-03-05", "p": "day", "amt": 100}]}
        ],
        "new_facts": [
            # 故意写碰撞旧编号 F01，增量合并必须保留旧 F01 并将新事实编号单调递增为 F02
            {"id": "F02", "t": "notice", "title": "张三发出催款函", "recs": [{"d": "E04", "ln": 1, "raw": "2024年10月1日", "s": "2024-10-01", "p": "day"}]}
        ],
    }
    b3, inc_rep = case_facts.merge_incremental(c, b2, delta)
    assert inc_rep["added_facts"] == 1 and inc_rep["added_recs"] == 2
    assert [f["id"] for f in b3["facts"]] == ["F01", "F02"]
    assert len(b3["facts"][0]["recs"]) == 3
    assert case_facts.uncovered_doc_ids(c, b3) == []

    # 幂等重放验证：重复提交同样 delta，不得产生重复事实或重复记载
    b4, inc_rep2 = case_facts.merge_incremental(c, b3, delta, allowed_docs=["E03", "E04"])
    assert inc_rep2["added_facts"] == 0 and inc_rep2["added_recs"] == 0
    assert len(b4["facts"]) == 2 and len(b4["facts"][0]["recs"]) == 3

    # GPT 守卫：若 E01 后来并入第 3 页（pages 2->3），uncovered_doc_ids 必须重新检出 E01
    c["docs"][0]["pages"] = 3
    assert "E01" in case_facts.uncovered_doc_ids(c, b4)


def run_step_a_ab_comparison():
    """可选本地 A/B 对照（通过环境变量 FOLIO_AB_CASE / FOLIO_AB_FACTS 指定，默认跳过以防依赖本地数据）。"""
    import os

    case_env = os.getenv("FOLIO_AB_CASE", "").strip()
    facts_env = os.getenv("FOLIO_AB_FACTS", "").strip()
    if not case_env or not facts_env:
        return
    case_path = Path(case_env)
    old_facts_path = Path(facts_env)
    if not case_path.exists() or not old_facts_path.exists():
        return
    c = json.loads(case_path.read_text(encoding="utf-8"))
    old_facts = json.loads(old_facts_path.read_text(encoding="utf-8"))

    # 对照 1：旧 q 模式输出大小 vs 新 ln 模式输出大小（同事实、同记载）
    ln_facts = copy.deepcopy(old_facts)
    docs_by_id = {d["id"]: d for d in c["docs"]}
    for f in ln_facts.get("facts", []):
        for r in f.get("recs", []):
            d = docs_by_id.get(r["d"])
            if not d:
                continue
            hit = case_facts.locate_quote(d, r.get("page", 0), r.get("q", ""))
            if hit:
                idx = case_facts.build_line_index(d)
                sid_to_ln = {row["sid"]: k for k, row in idx.items()}
                lns = sorted(sid_to_ln[s] for s in hit["sids"] if s in sid_to_ln)
                if lns:
                    r.pop("q", None)
                    r.pop("page", None)
                    r["ln"] = lns[0]
                    if len(lns) > 1 and lns[-1] - lns[0] == len(lns) - 1:
                        r["ln_end"] = lns[-1]
                    elif len(lns) > 1:
                        r["qx_ln"] = lns[1:]

    q_bytes = len(json.dumps(old_facts, ensure_ascii=False).encode("utf-8"))
    ln_bytes = len(json.dumps(ln_facts, ensure_ascii=False).encode("utf-8"))
    b_ln, rep_ln = case_facts.verify_and_ground(c, ln_facts, covered_docs=[d["id"] for d in c["docs"]])

    # 对照 2：全量包大小 vs 单条出错（R01）定点 redo 包大小
    full_pkt = case_facts.export_ocr_packet(c, numbered=True)
    full_pkt_bytes = len(json.dumps(full_pkt, ensure_ascii=False).encode("utf-8"))
    redo_pkt = llm_bridge.build_redo_packet(c, rep_ln["redo"])
    redo_pkt_bytes = len(json.dumps(redo_pkt, ensure_ascii=False).encode("utf-8"))

    # 对照 3：补传 2 份新材料时，全量包大小 vs 增量包大小
    c_plus2 = copy.deepcopy(c)
    for k in (84, 85):
        c_plus2["docs"].append(
            dict(
                id=f"E{k}", title=f"补充材料{k}", filename=f"extra{k}.jpg", pages=1, profile=None,
                spans=[dict(id=f"EX-{k}", page=0, box=[0.1, 0.2, 0.6, 0.03], text=f"2024年7月15日补充送达凭证第{k}号。", score=1.0)],
                text=[f"2024年7月15日补充送达凭证第{k}号。"], items=[],
            )
        )
    full_plus2_bytes = len(json.dumps(case_facts.export_ocr_packet(c_plus2, numbered=True), ensure_ascii=False).encode("utf-8"))
    inc_pkt = case_facts.export_incremental_packet(c_plus2, b_ln)
    inc_pkt_bytes = len(json.dumps(inc_pkt, ensure_ascii=False).encode("utf-8"))

    ab = dict(
        q_vs_ln=dict(
            q_output_bytes=q_bytes,
            ln_output_bytes=ln_bytes,
            output_saved_pct=round((1 - ln_bytes / q_bytes) * 100, 1),
            ln_recs_accepted=rep_ln["stats"]["recs_total"] - rep_ln["stats"]["recs_rejected"],
            ln_recs_total=rep_ln["stats"]["recs_total"],
        ),
        full_vs_redo=dict(
            full_pkt_bytes=full_pkt_bytes,
            redo_pkt_bytes=redo_pkt_bytes,
            redo_saved_pct=round((1 - redo_pkt_bytes / full_pkt_bytes) * 100, 1),
            redo_docs_sent=len(redo_pkt["docs"]),
            full_docs_sent=full_pkt["docs_count"],
        ),
        full_vs_incremental=dict(
            full_plus2_bytes=full_plus2_bytes,
            inc_pkt_bytes=inc_pkt_bytes,
            inc_saved_pct=round((1 - inc_pkt_bytes / full_plus2_bytes) * 100, 1),
            inc_docs_sent=inc_pkt["docs_count"],
            full_docs_sent=len(c_plus2["docs"]),
        ),
    )
    out_env = os.getenv("FOLIO_AB_OUT", "").strip()
    if out_env:
        Path(out_env).write_text(json.dumps(ab, ensure_ascii=False, indent=2), encoding="utf-8")
    print("STEP A A/B 实测:", json.dumps(ab, ensure_ascii=False))


if __name__ == "__main__":
    test_step_a_strict_ln_numeric_date_and_syntax_guards()
    test_step_a_surgical_redo_and_incremental_merge()
    run_step_a_ab_comparison()
    print("PASS A 步全部回归测试与前后对比通过（行号 ln、严格数值/日期守卫、定点 redo、增量精读）")
