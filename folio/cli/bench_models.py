"""本地模型 A/B 对比基准脚本（严格只读，绝不修改 data/ 下任何案卷）。

用法示例：
  .venv/bin/python bench_models.py --case <cid1> --case <cid2> .models/qwen .models/qwen3-8b-4bit
  或通过环境变量 FOLIO_BENCH_CASES=cid1,cid2 指定本机案卷 ID。
"""

import copy
import json
import os
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from folio.ai import runner as ai_runner
from folio.reading import chat_summary
from folio.reading import evidence
from folio.reading import reading

from folio.core.config import PROJECT_ROOT

BASE = PROJECT_ROOT


def load_fresh_case(cid):
    """只读加载案卷，并在内存中用最新检测/提取规则重算（不写盘）。"""
    case_path = BASE / "data" / cid / "case.json"
    case = copy.deepcopy(json.loads(case_path.read_text(encoding="utf-8")))
    root = case_path.parent
    for d in case["docs"]:
        d["profile"] = evidence.detect(d, root)
        d["profiles"] = {}
        d["items"] = []
        evidence.refresh(d)
    return case


def build_reading_jobs(case, max_docs=None):
    """构造与 reading.rank() 完全一致的阅卷选重点任务。"""
    brief = (case.get("brief") or "")[:600]
    jobs = []
    meta = []
    docs = case["docs"]
    if max_docs is not None:
        # 优先包含全部非聊天材料，再补少量聊天材料
        non_chat = [d for d in docs if d.get("profile") != "chat"]
        chat = [d for d in docs if d.get("profile") == "chat"]
        docs = non_chat + chat[: max(0, max_docs - len(non_chat))]
    for d in docs:
        if d.get("profile"):
            rows = [x for x in d.get("items", []) if x.get("status") != "doubtful"]
            if len(rows) < 2:
                continue
            jobs.append(
                {
                    "案情": brief,
                    "材料": d["title"],
                    "事件": [{"编号": i + 1, "标题": x["title"], "内容": x["text"][:140]} for i, x in enumerate(rows[:20])],
                }
            )
            meta.append((d, "layout", rows[:20]))
        else:
            cands = reading.candidates(case, d)
            if not cands:
                continue
            jobs.append(
                {
                    "案情": brief,
                    "文件名": d.get("filename", ""),
                    "摘录": [{"编号": i + 1, "原文": c["text"][:180]} for i, c in enumerate(cands[:18])],
                }
            )
            meta.append((d, "free", cands[:18]))
    return jobs, meta


def build_chat_jobs(case):
    """构造与 chat_summary.summarize() 完全一致的会话级分批任务。"""
    convs = chat_summary.group_conversations(case)
    brief = (case.get("brief") or "")[:600]
    jobs = []
    meta = []
    for conv in convs:
        substantive = [
            m
            for m in conv["messages"]
            if len(chat_summary._norm(m["text"])) >= 5 and not chat_summary.SMALL_TALK.fullmatch(chat_summary._norm(m["text"]))
        ]
        if not substantive:
            continue
        for batch in chat_summary.window_batches(substantive, max_msgs=20, max_chars=2200, overlap=2):
            jobs.append(
                {
                    "任务": "聊天梳理",
                    "会话": conv["title"],
                    "类型": "群聊" if conv["type"] == "group" else ("短信" if conv["type"] == "sms" else "单聊"),
                    "案情": brief,
                    "消息": [
                        {
                            "id": m["conv_num"],
                            "材料": m["doc"],
                            "侧别": m["speaker"],
                            "时间": m["time_label"],
                            "原话": m["text"][:160],
                        }
                        for m in batch
                    ],
                }
            )
            meta.append((conv, batch))
    return convs, jobs, meta


def eval_model_on_case(model_dir, label, cid):
    case = load_fresh_case(cid)
    r_jobs, r_meta = build_reading_jobs(case, max_docs=24)
    convs, c_jobs, c_meta = build_chat_jobs(case)

    # 1) 跑 reading 选重点/命名分类
    r_stats = []
    t0 = time.monotonic()
    r_ans = ai_runner.run_jobs(
        r_jobs,
        per_job_timeout=45.0,
        load_grace=60.0,
        total_timeout=600.0,
        model_dir=model_dir,
        stats=r_stats,
    )
    r_wall = round(time.monotonic() - t0, 2)

    r_ok = sum(1 for s in r_stats if s.get("ok"))
    r_valid_key = 0
    r_samples = []
    for (d, mode, rows), ans in zip(r_meta, r_ans):
        raw_keys = ans.get("key") if isinstance(ans, dict) else None
        if isinstance(raw_keys, list):
            valid_ids = [k for k in raw_keys if isinstance(k, int) and 1 <= k <= len(rows)]
            if valid_ids:
                r_valid_key += 1
        if mode == "free" and len(r_samples) < 6:
            r_samples.append(
                {
                    "doc": d["id"],
                    "filename": d.get("filename", ""),
                    "title": ans.get("title", "") if isinstance(ans, dict) else "",
                    "category": ans.get("category", "") if isinstance(ans, dict) else "",
                    "key": ans.get("key", []) if isinstance(ans, dict) else [],
                    "topics": ans.get("topics", {}) if isinstance(ans, dict) else {},
                }
            )

    # 2) 跑 chat_summary 全量会话级分批
    c_stats = []
    t1 = time.monotonic()
    c_ans = ai_runner.run_jobs(
        c_jobs,
        per_job_timeout=45.0,
        load_grace=60.0,
        total_timeout=600.0,
        model_dir=model_dir,
        stats=c_stats,
    )
    c_wall = round(time.monotonic() - t1, 2)

    c_ok = sum(1 for s in c_stats if s.get("ok"))
    by_conv = {conv["id"]: [] for conv in convs}
    seen_by_conv = {conv["id"]: set() for conv in convs}
    raw_claims_total = 0
    guard_reasons = Counter()
    ai_direct_pass = 0
    ai_guarded_fallback = 0
    for (conv, batch), ans in zip(c_meta, c_ans):
        if isinstance(ans, dict) and isinstance(ans.get("claims"), list):
            raw_claims_total += len(ans["claims"])
        built = chat_summary.validate_and_build(
            batch,
            ans,
            conversation_type=conv["type"],
            conversation_id=conv["id"],
            conversation_title=conv["title"],
            id_field="conv_num",
        )
        for cl in built:
            sig = tuple((a["doc"], a["item"]) for a in cl["anchors"])
            if sig not in seen_by_conv[conv["id"]]:
                seen_by_conv[conv["id"]].add(sig)
                by_conv[conv["id"]].append(cl)
                if cl.get("fallback"):
                    ai_guarded_fallback += 1
                    guard_reasons[cl.get("guard_reason") or "unknown"] += 1
                else:
                    ai_direct_pass += 1

    # 会话级补齐统计
    backfill_added = 0
    conv_samples = []
    for conv in convs:
        before = len(by_conv[conv["id"]])
        if by_conv[conv["id"]]:
            after_lst = chat_summary.ensure_key_coverage(
                conv["messages"],
                by_conv[conv["id"]],
                conv_type=conv["type"],
                conv_id=conv["id"],
                conv_title=conv["title"],
                max_backfill=2 if len(convs) > 2 else 4,
            )
            backfill_added += len(after_lst) - before
        else:
            after_lst = chat_summary.rule_fallback(
                conv["messages"],
                conv_type=conv["type"],
                conv_id=conv["id"],
                conv_title=conv["title"],
                max_items=2 if len(convs) > 2 else 4,
            )
            backfill_added += len(after_lst)
        conv_samples.append(
            {
                "conv": conv["title"],
                "type": conv["type"],
                "ai_pass": sum(1 for x in by_conv[conv["id"]] if not x.get("fallback")),
                "ai_fallback": sum(1 for x in by_conv[conv["id"]] if x.get("fallback")),
                "top_claims": [
                    {
                        "topic": x["topic"],
                        "fallback": x["fallback"],
                        "reason": x.get("guard_reason", ""),
                        "text": x["text"][:130],
                    }
                    for x in after_lst[:2]
                ],
            }
        )

    peak_gb = max(
        [s.get("peak_gb") or 0 for s in (r_stats + c_stats)] or [0],
    )
    load_sec = next((s.get("load_sec") for s in (r_stats + c_stats) if s.get("load_sec") is not None), 0)
    avg_r_sec = round(sum(s.get("sec") or 0 for s in r_stats) / max(1, len(r_stats)), 2)
    avg_c_sec = round(sum(s.get("sec") or 0 for s in c_stats) / max(1, len(c_stats)), 2)

    return {
        "case": label,
        "load_sec": load_sec,
        "peak_gb": peak_gb,
        "reading": {
            "jobs": len(r_jobs),
            "json_ok": r_ok,
            "valid_key": r_valid_key,
            "wall_sec": r_wall,
            "avg_job_sec": avg_r_sec,
            "samples": r_samples,
        },
        "chat": {
            "convs": len(convs),
            "batches": len(c_jobs),
            "json_ok": c_ok,
            "wall_sec": c_wall,
            "avg_batch_sec": avg_c_sec,
            "raw_claims": raw_claims_total,
            "ai_direct_pass": ai_direct_pass,
            "ai_guarded_fallback": ai_guarded_fallback,
            "guard_reasons": dict(guard_reasons),
            "backfill_added": backfill_added,
            "conv_samples": conv_samples,
        },
    }


def main():
    args = sys.argv[1:]
    out_path = Path(tempfile.gettempdir()) / "folio_bench_report.json"
    models = []
    case_ids = [x.strip() for x in os.getenv("FOLIO_BENCH_CASES", "").split(",") if x.strip()]
    i = 0
    while i < len(args):
        if args[i] == "--out" and i + 1 < len(args):
            out_path = Path(args[i + 1])
            i += 2
        elif args[i] == "--case" and i + 1 < len(args):
            case_ids.append(args[i + 1].strip())
            i += 2
        else:
            models.append(args[i])
            i += 1
    if not case_ids:
        print("请通过 --case <案卷ID> 或环境变量 FOLIO_BENCH_CASES 指定本机只读测试案卷 ID。")
        return
    cases = [(cid[:8], cid) for cid in case_ids]
    models = models or [".models/qwen", ".models/qwen3-8b-4bit"]
    report = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    for m in models:
        mp = str((BASE / m).resolve()) if not Path(m).is_absolute() else m
        name = Path(mp).name
        if not ai_runner.available(mp):
            print(f"[SKIP] 模型不可用: {mp}")
            continue
        disk_gb = round(sum(f.stat().st_size for f in Path(mp).rglob("*") if f.is_file()) / (1024**3), 2)
        print(f"\n================ 评测模型: {name} ({disk_gb} GB) ================", flush=True)
        res_list = []
        for label, cid in cases:
            print(f"  -> 正在评测 {label} ...", flush=True)
            res = eval_model_on_case(mp, label, cid)
            res_list.append(res)
            r, c = res["reading"], res["chat"]
            print(
                f"     [加载 {res['load_sec']}s | 峰值内存 {res['peak_gb']} GB]\n"
                f"     阅卷选重点: {r['json_ok']}/{r['jobs']} JSON有效, {r['valid_key']}/{r['jobs']} 选重点有效, 耗时 {r['wall_sec']}s (均值 {r['avg_job_sec']}s/份)\n"
                f"     聊天分批梳理: {c['json_ok']}/{c['batches']} 批JSON有效, 耗时 {c['wall_sec']}s (均值 {c['avg_batch_sec']}s/批)\n"
                f"       模型直通={c['ai_direct_pass']}条, 铁闸拦截回退={c['ai_guarded_fallback']}条 {c['guard_reasons']}, 覆盖补齐={c['backfill_added']}条",
                flush=True,
            )
        report[name] = {"disk_gb": disk_gb, "cases": res_list}

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n完整对比数据已写入: {out_path}", flush=True)


if __name__ == "__main__":
    main()
