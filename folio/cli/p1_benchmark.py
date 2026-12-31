"""WP5 留出样例生成器（50–500 页模拟长卷）与第三方律师盲测评分工具。

用途（严格对齐 ROADMAP.md 与 BOUNDARIES.md）：
1. 生成 100% 合成脱敏的长卷留出样例（支持 50 / 200 / 500 页），在干净填充页中精准埋入 7 类硬骨头陷阱：
   T1 同行未吸收限定语（验收合格后付款）；
   T2 邻行抵扣条款（旧货抵扣 3 万元）；
   T3 通用文书（profile=None）未进入事实表的跨页高风险对账函；
   T4 手写 OCR 盲区（有框无字）+ 双引擎金额分歧；
   T5 银行流水 + 电子回单强匹配重复凭证（同流水号）；
   T6 同日同额两笔真实转账（弱匹配不可误合并）；
   T7 跨合同超额分配尝试 + 单方聊天自述付款（stmt_only）。
2. 自动运行 WP1–WP5 全链路基准验证，量化输出：
   - 7/7 陷阱检出率；
   - 干净填充页上的误报数（告警信噪比）；
   - 对外 Word / 委托人清单关键错误数（要求为 0）；
   - 50 页 / 200 页 / 500 页实测端到端耗时（ms）。
3. 提供第三方律师交叉盲测评分器 `score_blind_test_trials(trials)`：
   - 严格区分 `pure_local` 与 `enhanced` 两档分别对照 `manual` 手工作业（严禁两档混算）；
   - 单独统计异常队列处理耗时、漏提率、告警命中率与样本内关键错误数；
   - 自动判定是否达到 ROADMAP 过线门槛（中位数主动耗时下降 ≥30% 且关键错误 = 0）。
"""

import json
import statistics
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from folio.facts import case_facts
from folio.trust import coverage
from folio.deliverables import deliverables
from folio.deliverables import drafts
from folio.trust import ledger
from folio.classic import pack as pack_mod
from folio.ingest import photo
from folio.trust import snapshot


def _mk_doc(eid, title, cat, prof, pages_spans, page_records=None):
    all_spans = []
    texts = []
    for pg, sp_list in enumerate(pages_spans):
        for s in sp_list:
            all_spans.append({**s, "page": pg})
        texts.append("\n".join(s["text"] for s in sp_list))
    refs = [[eid, pg] for pg in range(len(pages_spans))]
    prs = page_records or [
        {"page": pg, "status": "parsed", "reason": "", "span_count": len(sp_list)}
        for pg, sp_list in enumerate(pages_spans)
    ]
    return dict(
        id=eid,
        title=title,
        filename=f"{eid}.pdf",
        category=cat,
        kind="其他",
        profile=prof,
        pages=len(pages_spans),
        page=0,
        checked=False,
        doubtful=False,
        refs=refs,
        page_records=prs,
        spans=all_spans,
        text=texts,
        items=[],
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


def generate_synthetic_long_case(target_pages=50):
    """生成指定页数（如 50 / 200 / 500 页）的 100% 合成脱敏买卖合同长卷，埋入 7 类定向验收陷阱。"""
    target_pages = max(10, int(target_pages))
    cid = uuid.uuid4().hex

    # 核心 7 份含陷阱证据（共 8 页）
    e01 = _mk_doc(
        "E01",
        "年度供货框架合同",
        "合同协议",
        None,
        [
            [
                dict(
                    id="E01-S1",
                    box=[0.1, 0.12, 0.8, 0.03],
                    text="2025年1月10日买方甲公司与卖方乙公司签订《年度供货框架合同》，约定货款总计 200,000.00 元，但须验收合格后方可付款。",
                    score=0.99,
                ),
                dict(
                    id="E01-S2",
                    box=[0.1, 0.16, 0.8, 0.03],
                    text="其中 30,000.00 元已以旧货抵扣，余款按批次结算。",
                    score=0.98,
                ),
            ],
            [
                dict(
                    id="E01-S3",
                    box=[0.1, 0.20, 0.8, 0.03],
                    text="附件技术规格表：标准包装、常规仓储及运输说明。",
                    score=0.99,
                ),
            ],
        ],
    )
    e02 = _mk_doc(
        "E02",
        "银行入账流水（2月15日）",
        "收付款记录",
        "bank",
        [[dict(id="E02-S1", box=[0.1, 0.15, 0.8, 0.03], text="2025年2月15日 转入 50,000.00 元 流水号 TX20250215999 对方账户 买方甲公司", score=0.98)]],
    )
    e03 = _mk_doc(
        "E03",
        "电子银行回单（2月15日）",
        "收付款记录",
        "bank",
        [[dict(id="E03-S1", box=[0.1, 0.15, 0.8, 0.03], text="2025年2月15日 收款 50,000.00 元 交易流水号 TX20250215999 付款人 买方甲公司", score=0.98)]],
    )
    e04 = _mk_doc(
        "E04",
        "银行流水（2月20日第1笔）",
        "收付款记录",
        "bank",
        [[dict(id="E04-S1", box=[0.1, 0.15, 0.8, 0.03], text="2025年2月20日 转入 20,000.00 元 对方账户 买方甲公司", score=0.98)]],
    )
    e05 = _mk_doc(
        "E05",
        "银行流水（2月20日第2笔）",
        "收付款记录",
        "bank",
        [[dict(id="E05-S1", box=[0.1, 0.15, 0.8, 0.03], text="2025年2月20日 转入 20,000.00 元 对方账户 买方甲公司", score=0.98)]],
    )
    e06 = _mk_doc(
        "E06",
        "微信沟通截图",
        "沟通记录",
        "chat",
        [[dict(id="E06-S1", box=[0.15, 0.30, 0.65, 0.03], text="买方甲公司经办人称：我们线下已经另付了 30,000.00 元现金。", score=0.97, bubble="左侧")]],
    )
    e07 = _mk_doc(
        "E07",
        "签收单与手写批注页",
        "履行交付",
        "certificate",
        [[dict(id="E07-S1", box=[0.1, 0.22, 0.7, 0.03], text="实收设备 10 台", score=0.61)]],
    )
    photo.fuse(
        e07,
        {
            "reread": {"E07-S1": ["实收设备 100 台", 0.81]},
            "detected": [{"box": [0.52, 0.76, 0.34, 0.05], "text": "", "score": 0.0}],
        },
    )
    e08 = _mk_doc(
        "E08",
        "跨页补充对账函（未入事实）",
        "合同协议",
        None,
        [[dict(id="E08-S1", box=[0.1, 0.18, 0.8, 0.03], text="2025年3月8日对账函载明尚欠货款 80,000.00 元，买方主张扣减违约金 5,000.00 元。", score=0.98)]],
    )

    docs = [e01, e02, e03, e04, e05, e06, e07, e08]
    used_pages = sum(d["pages"] for d in docs)
    filler_pages_needed = max(0, target_pages - used_pages)

    # 干净的中性填充页（每份 10 页装订为技术附件/装箱明细，检验长卷耗时与误报信噪比）
    filler_idx = 1
    while filler_pages_needed > 0:
        chunk = min(10, filler_pages_needed)
        did = f"E{10 + filler_idx:02d}"
        pages_spans = [
            [
                dict(
                    id=f"{did}-P{pg}-S1",
                    box=[0.1, 0.20, 0.75, 0.03],
                    text=f"技术规格与包装清单编号 {did}-{pg + 1}：常规工业品外箱防护标准说明。",
                    score=0.99,
                )
            ]
            for pg in range(chunk)
        ]
        docs.append(_mk_doc(did, f"技术附件卷第{filler_idx}册", "其他材料", None, pages_spans))
        filler_pages_needed -= chunk
        filler_idx += 1

    c = dict(
        id=cid,
        name=f"WP5合成长卷基准案（{target_pages}页）",
        pack=pack_mod.DEFAULT,
        demo=False,
        cause="买卖合同纠纷",
        party_role="卖方代理",
        cause_confirmed=True,
        brief="卖方代理追索货款合成留出样本",
        version=1,
        created="12-29 20:20",
        docs=docs,
        sources=[
            dict(id=d["id"], filename=d["filename"], pages=d["pages"], sha=f"{i:064x}", page_records=d["page_records"])
            for i, d in enumerate(docs, 1)
        ],
        records=[],
        confirmations=[],
        custom_facts=[],
        exports={},
        history=[],
    )

    raw = dict(
        cause="买卖合同纠纷",
        facts=[
            dict(
                id="F01",
                t="agree",
                title="约定货款总额20万元",
                state="agr",
                key=True,
                recs=[dict(d="E01", ln=1, q="约定货款总计 200,000.00 元", s="2025-01-10", p="day", amt=200000, nature="合同价款")],
            ),
            dict(id="F02", t="pay", title="2月15日收款5万元（流水）", state="occ", key=True, recs=[dict(d="E02", ln=1, s="2025-02-15", p="day", amt=50000, nature="货款转入")]),
            dict(id="F03", t="pay", title="2月15日收款5万元（回单）", state="occ", key=True, recs=[dict(d="E03", ln=1, s="2025-02-15", p="day", amt=50000, nature="货款回单")]),
            dict(id="F04", t="pay", title="2月20日收款2万元（第一笔）", state="occ", key=True, recs=[dict(d="E04", ln=1, s="2025-02-20", p="day", amt=20000, nature="货款转入")]),
            dict(id="F05", t="pay", title="2月20日收款2万元（第二笔）", state="occ", key=True, recs=[dict(d="E05", ln=1, s="2025-02-20", p="day", amt=20000, nature="货款转入")]),
            dict(id="F06", t="pay", title="买方自述另付3万元", state="occ", key=True, recs=[dict(d="E06", ln=1, amt=30000, nature="单方自述付款", stmt=True)]),
        ],
    )
    covered = [d["id"] for d in docs if d["id"] != "E08"]
    b, _ = case_facts.verify_and_ground(c, raw, engine="benchmark", covered_docs=covered)
    c["case_facts"] = b
    return c


def run_automated_p1_benchmark(page_counts=(50, 200)):
    """在隔离目录运行 50–500 页模拟长卷全链路自动化验收（WP1–WP5），量化陷阱检出、误报率、关键错误与耗时。"""
    results = []
    for pages in page_counts:
        c = generate_synthetic_long_case(target_pages=pages)
        t0 = time.perf_counter()
        with TemporaryDirectory() as td:
            cdir = Path(td)
            base = snapshot.build_shared_base(c, case_dir=cdir)
            cov = base["cov"]
            led = base["led"]
            exc_keys = {x["key"] for x in cov["exceptions"]}

            # 7 类陷阱逐项核验
            t1_same_qual = "QUAL-SAME-E01-E01-S1-F01" in exc_keys
            t2_adj_qual = "QUAL-ADJ-E01-E01-S2-F01" in exc_keys
            t3_unexp_generic = "UNEXP-E08-E08-S1" in exc_keys
            t4_blind_and_div = any(x["kind"] == "ocr_blind_region" and x["doc"] == "E07" for x in cov["exceptions"]) and ("DIV-E07-E07-S1" in exc_keys)
            strong = next((x for x in led["duplicate_candidates"] if x["match_strength"] == "strong"), None)
            weak = next((x for x in led["duplicate_candidates"] if x["match_strength"] == "weak"), None)
            t5_strong_dup = strong is not None and set(strong["docs"]) == {"E02", "E03"}
            t6_weak_not_merged = weak is not None and weak["status"] == "pending" and set(weak["docs"]) == {"E04", "E05"}

            # 裁决后检验 T7（总额守恒拦截 + stmt_only 隔离）
            ledger.apply_ledger_op(c, dict(op="pair_decision", pair_key=strong["pair_key"], decision="same_tx"), case_dir=cdir)
            l_post = ledger.apply_ledger_op(c, dict(op="pair_decision", pair_key=weak["pair_key"], decision="separate_tx"), case_dir=cdir)
            merged_tx = next(t for t in l_post["transactions"] if set(t["docs"]) == {"E02", "E03"})
            ledger.apply_ledger_op(c, dict(op="add_obligation", obligation_id="OB-C2", title="旧订单C2", amount=40000), case_dir=cdir)
            ledger.apply_ledger_op(c, dict(op="set_allocation", transaction_id=merged_tx["transaction_id"], obligation_id="OB-F01", amount=30000), case_dir=cdir)
            over_blocked = False
            try:
                ledger.apply_ledger_op(c, dict(op="set_allocation", transaction_id=merged_tx["transaction_id"], obligation_id="OB-C2", amount=30000), case_dir=cdir)
            except ValueError:
                over_blocked = True
            t7_conservation_and_stmt = (
                over_blocked
                and l_post["summary"]["confirmed_net_paid_fen"] == 9_000_000  # 50k + 20k + 20k = 90k（绝对不含 30k stmt_only）
                and l_post["summary"]["stmt_only_claimed_fen"] == 3_000_000
            )

            # 误报检查：所有干净填充卷（E11+）在异常队列中应为 0 命中
            filler_false_positives = sum(1 for x in cov["exceptions"] if int(x["doc"][1:]) >= 11)

            # 生成对外交付件并校验关键错误数 = 0
            ev_docx = deliverables.export_evidence_docx(c)
            cli_docx = deliverables.export_client_checklist_docx(c)
            dr_docx = drafts.export_sales_draft_docx(c, case_dir=cdir)
            ext_snap = snapshot.resolve_case_snapshot(c, audience="external", case_dir=cdir)
            critical_errors = 0
            if not (len(ev_docx) > 2000 and len(cli_docx) > 2000 and len(dr_docx) > 2000):
                critical_errors += 1
            if "internal_brief" in ext_snap or "coverage" in ext_snap:
                critical_errors += 1

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        traps = dict(
            T1_same_line_qualifier=t1_same_qual,
            T2_adjacent_qualifier=t2_adj_qual,
            T3_unexplained_generic_doc=t3_unexp_generic,
            T4_ocr_blind_and_divergence=t4_blind_and_div,
            T5_strong_duplicate_bank_receipt=t5_strong_dup,
            T6_weak_duplicate_not_auto_merged=t6_weak_not_merged,
            T7_conservation_and_stmt_firewall=t7_conservation_and_stmt,
        )
        results.append(
            dict(
                target_pages=pages,
                actual_pages=sum(d["pages"] for d in c["docs"]),
                doc_count=len(c["docs"]),
                traps_detected=sum(1 for v in traps.values() if v),
                traps_total=len(traps),
                traps=traps,
                filler_false_positives=filler_false_positives,
                critical_errors=critical_errors,
                elapsed_ms=elapsed_ms,
            )
        )
    return results


def score_blind_test_trials(trials):
    """第三方独立律师盲测评分器（严格按 ROADMAP.md 区分 pure_local 与 enhanced 两档，绝不混算）。

    每条 trial 格式：
    {
      "lawyer_id": "L1",
      "case_id": "C-50p",
      "tier": "manual" | "pure_local" | "enhanced",
      "active_minutes": {"ingest_review": 20, "exception_queue": 15, "fact_ledger": 55, "word_edit": 40, "rework": 15},
      "critical_errors": 0,
      "missed_key_items": 0,
      "total_key_items": 20,
      "alerts_useful": 9,
      "alerts_total": 10
    }
    """
    by_pair_manual = {}
    tiers = {"pure_local": [], "enhanced": []}
    for tr in trials or []:
        t = tr.get("tier")
        mins = tr.get("active_minutes") or {}
        total_min = float(sum(float(v or 0) for v in mins.values()))
        exc_min = float(mins.get("exception_queue") or 0)
        rec = dict(
            lawyer_id=tr.get("lawyer_id", ""),
            case_id=tr.get("case_id", ""),
            total_min=total_min,
            exception_queue_min=exc_min,
            critical_errors=int(tr.get("critical_errors") or 0),
            missed_key_items=int(tr.get("missed_key_items") or 0),
            total_key_items=max(1, int(tr.get("total_key_items") or 1)),
            alerts_useful=int(tr.get("alerts_useful") or 0),
            alerts_total=int(tr.get("alerts_total") or 0),
        )
        if t == "manual":
            by_pair_manual[(rec["lawyer_id"], rec["case_id"])] = rec
        elif t in tiers:
            tiers[t].append(rec)

    report = {}
    for tier_name, items in tiers.items():
        if not items:
            report[tier_name] = dict(sample_count=0, passed=False, reason="尚无盲测样本")
            continue
        reductions = []
        for it in items:
            m = by_pair_manual.get((it["lawyer_id"], it["case_id"]))
            if m and m["total_min"] > 0:
                reductions.append((m["total_min"] - it["total_min"]) / m["total_min"] * 100.0)
        med_red = round(statistics.median(reductions), 2) if reductions else 0.0
        total_crit = sum(it["critical_errors"] for it in items)
        omission_rate = round(
            sum(it["missed_key_items"] for it in items) / max(1, sum(it["total_key_items"] for it in items)) * 100.0,
            2,
        )
        tot_alerts = sum(it["alerts_total"] for it in items)
        alert_precision = (
            round(sum(it["alerts_useful"] for it in items) / tot_alerts * 100.0, 2) if tot_alerts > 0 else None
        )
        med_exc_min = round(statistics.median(it["exception_queue_min"] for it in items), 2)
        passed = bool(reductions) and med_red >= 30.0 and total_crit == 0
        report[tier_name] = dict(
            sample_count=len(items),
            paired_manual_count=len(reductions),
            median_time_reduction_pct=med_red,
            median_exception_queue_min=med_exc_min,
            total_critical_errors=total_crit,
            omission_rate_pct=omission_rate,
            alert_precision_pct=alert_precision,
            passed=passed,
        )
    return report


if __name__ == "__main__":
    print(json.dumps(run_automated_p1_benchmark((50, 200, 500)), ensure_ascii=False, indent=2))
