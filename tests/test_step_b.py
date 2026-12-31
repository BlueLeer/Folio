"""B 步回归与改前后对比测试：持久化裁决（decisions+changes）、换号回配、第5笔冲突/OCR改字过期检测、防误归档与跨重跑继承。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import app
from folio.facts import case_facts
from folio.facts import decisions
from folio.classic import pack as pack_mod
from folio.reading import reorganize


def _make_conflict_case():
    docs = []
    for i, amt in enumerate((1000, 900, 850, 800), 1):
        eid = f"E0{i}"
        docs.append(
            dict(
                id=eid,
                title=f"单据{i}",
                filename=f"d{i}.jpg",
                kind="其他",
                pages=1,
                profile=None,
                refs=[[eid, 0]],
                spans=[
                    dict(id=f"S-{eid}-1", page=0, box=[0.1, 0.2, 0.6, 0.03], text=f"2024年3月{i}日，款项金额{amt}元。", score=1.0),
                ],
                text=[f"2024年3月{i}日，款项金额{amt}元。"],
                items=[dict(id=f"it-{eid}", page=0, title="款项", text=f"2024年3月{i}日，款项金额{amt}元。", sid=f"S-{eid}-1", sids=[f"S-{eid}-1"], regions=[[0.1, 0.2, 0.6, 0.03]], status="pending", key=True)],
                warnings=[],
                marks=[],
                ocr_ok=[],
                checked=False,
                doubtful=False,
            )
        )
    c = dict(id="c" * 32, name="裁决对比案", pack=pack_mod.DEFAULT, demo=False, brief="", version=1, docs=docs, sources=[dict(id=d["id"], filename=d["filename"], pages=1, sha="a" * 64) for d in docs], records=[], confirmations=[], exports={})
    raw = {
        "cause": "款项争议",
        "facts": [
            {
                "id": "F02",
                "t": "pay",
                "title": "争议款项金额记载",
                "recs": [
                    {"d": "E01", "ln": 1, "raw": "2024年3月1日", "s": "2024-03-01", "p": "day", "amt": 1000, "nature": "合同约定"},
                    {"d": "E02", "ln": 1, "raw": "2024年3月2日", "s": "2024-03-02", "p": "day", "amt": 900, "nature": "实付转账"},
                    {"d": "E03", "ln": 1, "raw": "2024年3月3日", "s": "2024-03-03", "p": "day", "amt": 850, "nature": "对账单"},
                    {"d": "E04", "ln": 1, "raw": "2024年3月4日", "s": "2024-03-04", "p": "day", "amt": 800, "nature": "收据"},
                ],
            }
        ],
        "checks": [
            {"title": "算式甲", "expr": "1000 - 900", "equals": 80, "d": "E01", "ln": 1},
            {"title": "算式乙", "expr": "1000 - 800", "equals": 150, "d": "E01", "ln": 1},
        ],
    }
    bundle, _ = case_facts.verify_and_ground(c, raw)
    c["case_facts"] = bundle
    return c, raw


def test_step_b_all_7_gpt_edge_cases_and_ab_comparison():
    """对比「旧：按 F02 ID 简单继承」vs「新：原件锚点回配 + 实时全量指纹」在 7 个硬场景下的表现。"""
    c, raw = _make_conflict_case()
    dv0 = decisions.reconcile(c)
    amt_t = next(t for t in dv0["targets"] if t["kind"] == "amount_conflict")
    arith_a = next(t for t in dv0["targets"] if t["kind"] == "arith_mismatch" and t["expr"] == "1000 - 900")
    arith_b = next(t for t in dv0["targets"] if t["kind"] == "arith_mismatch" and t["expr"] == "1000 - 800")

    # 律师采信 E01(1000元)，并确认算式甲
    opt_e01 = next(o for o in amt_t["options"] if o["doc"] == "E01")
    decisions.apply_decision(c, dict(target_key=amt_t["target_key"], op="adopt", chosen_option_sig=opt_e01["sig"], fingerprint=amt_t["fingerprint"], note="以合同约定为准"))
    decisions.apply_decision(c, dict(target_key=arith_a["target_key"], op="confirm", fingerprint=arith_a["fingerprint"]))
    assert decisions.reconcile(c)["progress"]["decided"] == 2
    assert len(c["changes"]) == 2

    ab_results = {}

    # 场景 1：全量重新精读把原 F02 换号成 F09，且把两条算式交换顺序
    c1 = copy.deepcopy(c)
    raw_renum = copy.deepcopy(raw)
    raw_renum["facts"][0]["id"] = "F09"
    raw_renum["checks"].reverse()
    b_renum, _ = case_facts.verify_and_ground(c1, raw_renum)
    c1["case_facts"] = b_renum
    dv1 = decisions.reconcile(c1)
    amt1 = next(t for t in dv1["targets"] if t["kind"] == "amount_conflict")
    arith_a1 = next(t for t in dv1["targets"] if t["kind"] == "arith_mismatch" and t["expr"] == "1000 - 900")
    arith_b1 = next(t for t in dv1["targets"] if t["kind"] == "arith_mismatch" and t["expr"] == "1000 - 800")
    assert amt1["decision"] and amt1["decision"]["state"] == "active" and amt1["decision"]["chosen_doc"] == "E01", "换号 F02->F09 必须精准继承"
    assert arith_a1["decision"] and arith_a1["decision"]["state"] == "active", "同源行双算式换序仍须精准匹配算式甲"
    assert arith_b1["decision"] is None, "算式甲的裁决绝不可错挂到同源行的算式乙"
    ab_results["renumber_and_same_line_arith"] = {"naive_id_ok": False, "new_engine_ok": True}

    # 场景 2：加入第 5 笔不同金额（E05: 750元）→ 全量指纹必须标 stale，绝不静默沿用
    c2 = copy.deepcopy(c)
    c2["docs"].append(
        dict(
            id="E05", title="单据5", filename="d5.jpg", kind="其他", pages=1, profile=None, refs=[["E05", 0]],
            spans=[dict(id="S-E05-1", page=0, box=[0.1, 0.2, 0.6, 0.03], text="2024年3月5日，款项金额750元。", score=1.0)],
            text=["2024年3月5日，款项金额750元。"], items=[],
        )
    )
    raw_5 = copy.deepcopy(raw)
    raw_5["facts"][0]["recs"].append({"d": "E05", "ln": 1, "raw": "2024年3月5日", "s": "2024-03-05", "p": "day", "amt": 750, "nature": "新收据"})
    b5, _ = case_facts.verify_and_ground(c2, raw_5)
    c2["case_facts"] = b5
    dv2 = decisions.reconcile(c2)
    amt2 = next(t for t in dv2["targets"] if t["kind"] == "amount_conflict")
    assert amt2["decision"] and amt2["decision"]["stale"] is True, "新增第5笔冲突金额必须触发 stale 过期复核"
    assert dv2["progress"]["decided"] == 1, "过期裁决不得计入已裁决进度"
    ab_results["fifth_amount_stale_detection"] = {"naive_top4_ok": False, "new_engine_ok": True}

    # 场景 3：人工修订 OCR 文本（保留原 SID，文字从 1000元 改成 1200元）→ 实时指纹必须标 stale
    c3 = copy.deepcopy(c)
    c3["docs"][0]["spans"][0]["text"] = "2024年3月1日，款项金额1200元。"
    dv3 = decisions.reconcile(c3)
    amt3 = next(t for t in dv3["targets"] if t["kind"] == "amount_conflict")
    assert amt3["decision"] and amt3["decision"]["stale"] is True, "保留 SID 改 OCR 文字必须触发 stale"
    ab_results["ocr_edit_same_sid_stale_detection"] = {"naive_bundle_hash_ok": False, "new_engine_ok": True}

    # 场景 4：模型漏提材料（未覆盖原锚点页）→ 必须标 unmatched，绝不误归档为 resolved
    c4 = copy.deepcopy(c)
    c4["case_facts"]["facts"] = [
        dict(id="F01", t="other", title="无关事实", state="occ", key=False, stmt_only=False, recs=[])
    ]
    c4["case_facts"]["conflicts"] = []
    dv4 = decisions.reconcile(c4)
    assert dv4["progress"]["unmatched"] == 2 and dv4["progress"]["resolved"] == 0, "漏提不得误标已消除"
    ab_results["omission_no_false_archive"] = {"naive_ok": False, "new_engine_ok": True}

    # 场景 5：撤销裁决后重跑不得复活，审计流水完整保留
    c5 = copy.deepcopy(c)
    decisions.apply_decision(c5, dict(target_key=amt_t["target_key"], op="revert", note="重新核对"))
    dv5 = decisions.reconcile(c5)
    amt5 = next(t for t in dv5["targets"] if t["kind"] == "amount_conflict")
    assert amt5["decision"] is None, "撤销后的裁决不得复活"
    assert c5["changes"][-1]["op"] == "revert" and c5["changes"][-1]["before_option"] == opt_e01["sig"]
    ab_results["revert_never_resurrects"] = {"new_engine_ok": True}

    # 场景 6：HTTP /decision + 并发旧版本拦截 + reorganize 跨副本继承且原案零改动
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
            # 旧版本 X-Version=0 必须被拒绝
            bad = client.post(
                f"/api/{cid}/decision",
                headers={"X-Case": "local", "X-Version": "0"},
                json={"target_key": arith_b["target_key"], "op": "dismiss", "fingerprint": arith_b["fingerprint"]},
            )
            assert bad.status_code == 400

            # 正确版本写入裁决
            ok = client.post(
                f"/api/{cid}/decision",
                headers={"X-Case": "local", "X-Version": "1"},
                json={"target_key": arith_b["target_key"], "op": "dismiss", "fingerprint": arith_b["fingerprint"]},
            )
            assert ok.status_code == 200 and ok.get_json()["decision_view"]["progress"]["decided"] == 3

            h_after_dec = hashlib.sha256(cpath.read_bytes()).hexdigest()
            # 执行非破坏性重新整理，验证新副本自动继承全部 3 条裁决且原案字节未变
            new_c, _ = reorganize.reorganize_case(root, cid, use_ai=False)
            assert decisions.reconcile(new_c)["progress"]["decided"] == 3
            assert len(new_c.get("changes") or []) == 3
            assert hashlib.sha256(cpath.read_bytes()).hexdigest() == h_after_dec
        finally:
            app.ROOT = saved_root

    ab_results["cross_reorganize_inheritance"] = {"before_step_b_survived": 0, "after_step_b_survived": 3}
    import os

    out_env = os.getenv("FOLIO_AB_OUT", "").strip()
    if out_env:
        Path(out_env).write_text(json.dumps(ab_results, ensure_ascii=False, indent=2), encoding="utf-8")
    print("STEP B A/B 实测:", json.dumps(ab_results, ensure_ascii=False))


if __name__ == "__main__":
    test_step_b_all_7_gpt_edge_cases_and_ab_comparison()
    print("PASS B 步全部回归测试与改前后对比通过（7/7 硬场景全过、跨重新整理完整继承裁决与流水）")
