"""案件重新整理引擎（人机皆可触发，绝不覆盖原案，自动生成改前后对比报告）。

Web 端通过 POST /api/<cid>/reorganize 调用；
命令行/Agent 可直接运行：
  .venv/bin/python reorganize.py <案卷ID或名称关键词> [--no-ai] [--model .models/qwen3-8b-4bit] [--label 标签] [--dry-run]
"""

import argparse
import copy
import json
import os
import re
import shutil
import sys
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

import ai_runner
import case_facts
import chat_summary
import cross_audit
import evidence
import pack as pack_mod
import reading
import skeleton

BASE = Path(__file__).resolve().parent
PROFILE_LABELS = {
    None: "通用文书",
    "": "通用文书",
    "chat": "微信聊天",
    "sms": "短信截图",
    "bank": "银行交易",
    "attendance": "考勤明细",
    "idfront": "身份证人像",
    "idback": "身份证国徽",
    "report": "检查报告",
    "certificate": "病情证明",
    "business": "工商登记",
}


def _profile_label(doc):
    p = doc.get("profile")
    if p == "chat" and (doc.get("conversation") or {}).get("channel") == "sms":
        return "短信截图"
    return PROFILE_LABELS.get(p, str(p or "通用文书"))


def _base_case_name(raw_name):
    s = re.sub(r"\s*·\s*(?:复核副本|重新整理)(?:（[^）]*）|\([^)]*\))?(?:\s+\d{8}(?:\s+\d{2}:\d{2})?)?$", "", raw_name or "")
    return s.strip() or (raw_name or "未命名案卷")


def snapshot_case(c):
    """提取案卷当前识别与整理状态的量化快照（只读）。"""
    docs = c.get("docs", [])
    convs = chat_summary.group_conversations(c)
    claims = chat_summary.live_claims(c)
    checks = evidence.audit(c)
    profile_counts = {}
    by_doc = {}
    items_total = 0
    key_items_total = 0
    warnings_total = 0
    uncovered_total = 0
    for d in docs:
        pl = _profile_label(d)
        profile_counts[pl] = profile_counts.get(pl, 0) + 1
        items = d.get("items", [])
        n_items = len(items)
        n_key = sum(1 for x in items if x.get("key"))
        n_uncov = len(d.get("uncovered_spans") or [])
        items_total += n_items
        key_items_total += n_key
        warnings_total += len(d.get("warnings") or [])
        uncovered_total += n_uncov
        by_doc[d["id"]] = dict(
            doc=d["id"],
            filename=d.get("filename", ""),
            title=d.get("title", d["id"]),
            profile=pl,
            conv_title=(d.get("conversation") or {}).get("title", ""),
            items=n_items,
            keys=n_key,
            uncovered=n_uncov,
        )
    return dict(
        docs_total=len(docs),
        structured_docs=sum(1 for d in docs if d.get("profile")),
        sms_docs=profile_counts.get("短信截图", 0),
        free_docs=profile_counts.get("通用文书", 0),
        profile_counts=profile_counts,
        items_total=items_total,
        key_items_total=key_items_total,
        conversations_count=len(convs),
        conversations=[dict(title=g["title"], type=g["type"], channel=g["channel"], docs=len(g["docs"]), msgs=len(g["messages"])) for g in convs],
        chat_claims_total=len(claims),
        chat_claims_ai=sum(1 for cl in claims if not cl.get("fallback")),
        checks_total=len(checks),
        warnings_total=warnings_total,
        uncovered_total=uncovered_total,
        by_doc=by_doc,
    )


def build_diff(before, after, meta):
    """构造改前后对比摘要，供界面与命令行展示。"""
    def row(label, b, a):
        d = a - b
        delta = f"+{d}" if d > 0 else str(d)
        return dict(label=label, before=b, after=a, delta=delta)

    metrics = [
        row("版面识别材料（微信/短信/银行/考勤/证照等）", before["structured_docs"], after["structured_docs"]),
        row("其中：短信截图识别", before["sms_docs"], after["sms_docs"]),
        row("通用文书材料（合同/通知/证书等）", before["free_docs"], after["free_docs"]),
        row("提取事实总条数", before["items_total"], after["items_total"]),
        row("重点事实条数", before["key_items_total"], after["key_items_total"]),
        row("聊天/短信独立会话数", before["conversations_count"], after["conversations_count"]),
        row("聊天陈述梳理条数（含AI直通）", before["chat_claims_total"], after["chat_claims_total"]),
        row("材料核查提示条数", before["checks_total"], after["checks_total"]),
        row("未覆盖高价值原文行", before["uncovered_total"], after["uncovered_total"]),
    ]

    doc_changes = []
    profile_changed_count = 0
    for eid, aft in after["by_doc"].items():
        bef = before["by_doc"].get(eid)
        if not bef:
            continue
        notes = []
        if bef["profile"] != aft["profile"]:
            profile_changed_count += 1
            notes.append(f"分类：{bef['profile']} → {aft['profile']}")
        if bef["title"] != aft["title"]:
            notes.append(f"标题：{bef['title']} → {aft['title']}")
        if bef["items"] != aft["items"]:
            d_it = aft["items"] - bef["items"]
            sign = f"+{d_it}" if d_it > 0 else str(d_it)
            notes.append(f"事实：{bef['items']} → {aft['items']}（{sign}）")
        if aft["conv_title"] and bef["conv_title"] != aft["conv_title"]:
            notes.append(f"会话：{aft['conv_title']}")
        if notes:
            doc_changes.append(
                dict(
                    doc=eid,
                    filename=aft["filename"],
                    before_profile=bef["profile"],
                    after_profile=aft["profile"],
                    before_title=bef["title"],
                    after_title=aft["title"],
                    before_items=bef["items"],
                    after_items=aft["items"],
                    summary="；".join(notes),
                )
            )

    # 分类变更与标题变更排在最前面，便于一眼看到核心差异
    doc_changes.sort(
        key=lambda ch: (
            ch["before_profile"] == ch["after_profile"],
            ch["before_title"] == ch["after_title"],
            -abs(ch["after_items"] - ch["before_items"]),
            ch["doc"],
        )
    )

    parts = []
    if profile_changed_count:
        parts.append(f"分类调整 {profile_changed_count} 份")
    if after["sms_docs"] != before["sms_docs"]:
        parts.append(f"短信识别 {before['sms_docs']}→{after['sms_docs']} 份")
    if after["conversations_count"]:
        parts.append(f"会话归组 {after['conversations_count']} 个")
    parts.append(f"聊天陈述 {before['chat_claims_total']}→{after['chat_claims_total']} 条（AI直通 {after['chat_claims_ai']} 条）")
    parts.append(f"核查项 {before['checks_total']}→{after['checks_total']} 条")
    parts.append(f"耗时 {meta['elapsed_sec']}s")

    return dict(
        **meta,
        summary="，".join(parts),
        profile_changed_count=profile_changed_count,
        doc_changes_total=len(doc_changes),
        metrics=metrics,
        doc_changes=doc_changes[:40],
        conversations_after=after["conversations"],
        ai_direct_claims=after["chat_claims_ai"],
    )


def _reset_doc_for_reorg(c, d):
    """清空派生识别结果，保留原始页图、OCR spans、标注与原件索引。"""
    for s in d.get("spans", []):
        s.pop("bubble", None)
    d["profile"] = None
    d["profiles"] = {}
    d["conversation"] = None
    d["items"] = []
    d["removed_items"] = []
    d["warnings"] = []
    d["uncovered_spans"] = []
    d["blocks"] = []
    d["manual"] = False
    d["reader"] = ""
    d["checked"] = False
    d["doubtful"] = False
    stem = Path(d.get("filename", "")).stem
    if stem:
        d["title"] = stem
    d["category"] = reading.group(d["title"] + d.get("kind", ""))


def reorganize_case(root, cid, *, use_ai=True, model_dir=None, label="", dry_run=False, progress_cb=None):
    """用最新识别与整理管线对指定案卷执行全量重新整理，生成独立副本与改前后对比。

    绝不修改原案目录 root/cid。
    """
    def _rep(pct, stage):
        if progress_cb:
            progress_cb(pct, stage)

    root = Path(root)
    src_path = root / cid / "case.json"
    if not re.fullmatch(r"[0-9a-f]{32}", cid) or not src_path.exists():
        raise ValueError("未找到要重新整理的案卷")

    raw = json.loads(src_path.read_text(encoding="utf-8"))
    pack = pack_mod.load(raw.get("pack") or pack_mod.DEFAULT)
    src_case = reading.prepare(skeleton.migrate(raw, pack), root / cid)
    before_snap = snapshot_case(src_case)
    src_name = reading.name(src_case)

    c = copy.deepcopy(src_case)
    new_id = uuid.uuid4().hex
    now = datetime.now()
    base_name = _base_case_name(src_name)
    tag = f"（{label}）" if label else ""
    c["reprocessed_from"] = dict(id=cid, version=src_case["version"], name=src_name)
    c.update(
        id=new_id,
        name=f"{base_name} · 重新整理{tag} {now.strftime('%Y%m%d %H:%M')}",
        created=now.strftime("%m-%d %H:%M"),
        version=1,
        exports={},
    )
    c["chat_claims"] = []

    t0 = time.monotonic()
    effective_ai = bool(use_ai and ai_runner.available(model_dir))
    model_name = ai_runner.model_path(model_dir).name if effective_ai else "仅规则(未调用AI)"

    with tempfile.TemporaryDirectory(dir=root if not dry_run else None) as tmp:
        stage = Path(tmp) / new_id
        stage.mkdir()
        _rep(12, f"正在准备隔离副本（共 {len(c['docs'])} 份材料）…")
        for s in c.get("sources", []):
            sid = s["id"]
            if not re.fullmatch(r"(?:E[0-9]+|F[0-9a-f]{32})", sid):
                raise ValueError("原件索引不正确")
            src_dir = root / cid / sid
            if src_dir.exists():
                if dry_run:
                    os.symlink(src_dir.resolve(), stage / sid)
                else:
                    shutil.copytree(src_dir, stage / sid)

        for d in c["docs"]:
            _reset_doc_for_reorg(c, d)

        # 1) 全量重新检测版面并刷新结构化事实（微信/短信/银行/考勤/证照等）
        _rep(28, "正在重新识别版面与结构化提取…")
        t_ev = time.monotonic()
        evidence.prepare(c, c["docs"], stage)
        ev_sec = round(time.monotonic() - t_ev, 2)

        # 2) 非版面通用文书（合同/通知/证书等）用最新段落聚合重建候选事实 + 多页逐页分型与表格备注
        _rep(48, "正在执行通用段落聚合与多页分型…")
        t_cand = time.monotonic()
        for d in c["docs"]:
            if not d.get("profile"):
                d["items"] = reading.candidates(c, d)
                cross_audit.enrich_multipage_doc(d)
                d["warnings"] = reading.warnings(d)
                d["uncovered_spans"] = evidence.coverage(d)
        cross_audit.detect_photo_contract_groups(c)
        cand_sec = round(time.monotonic() - t_cand, 2)

        # 3) 全量智能/规则选重点与命名分类（chat 类材料跳过单图重复推理，改由会话梳理反标）
        _rep(64, "正在本地 AI 选重点…" if effective_ai else "正在按规则选重点…")
        t_rank = time.monotonic()
        reading.rank(c, c["docs"], ai=effective_ai, model_dir=model_dir)
        rank_sec = round(time.monotonic() - t_rank, 2)

        # 4) Stage-1 确定性结构化待核线索（0 秒开销、零幻觉级联） + Stage-2 全量会话级聊天梳理 + 安全反标单图重点
        _rep(80, "正在梳理聊天会话与跨材料核查线索…")
        t_chat = time.monotonic()
        cues = cross_audit.build_structured_cues(c, use_ai=False)
        if any(d.get("profile") == "chat" for d in c["docs"]):
            c["chat_claims"] = chat_summary.summarize(c, use_ai=effective_ai, model_dir=model_dir, cues=cues)
            chat_summary.sync_chat_keys(c)
        chat_sec = round(time.monotonic() - t_chat, 2)

        # 5) 若原案已有模式 A 全案事实表，按最新 spans/items 重绑坐标并保留既有律师裁决与审计流水
        _rep(92, "正在继承律师裁决并生成改前对比…")
        if isinstance(c.get("case_facts"), dict) and c["case_facts"].get("facts"):
            case_facts.rebind_case_facts(c)

        elapsed = round(time.monotonic() - t0, 2)
        after_snap = snapshot_case(c)
        diff = build_diff(
            before_snap,
            after_snap,
            meta=dict(
                source_id=cid,
                source_name=src_name,
                source_version=src_case["version"],
                created_at=now.isoformat(timespec="seconds"),
                use_ai=effective_ai,
                model_name=model_name,
                label=label,
                elapsed_sec=elapsed,
                timings=dict(
                    evidence_sec=ev_sec,
                    candidates_sec=cand_sec,
                    rank_sec=rank_sec,
                    chat_sec=chat_sec,
                    total_sec=elapsed,
                ),
                dry_run=dry_run,
            ),
        )
        c["reorg_diff"] = diff

        if not dry_run:
            # 继承律师在侧车文件中的人工裁决与审计记录（coverage.json 绑定内容版本，变动项将自动标 stale；exports.json 不继承）
            for sidecar in ("coverage.json", "ledger.json", "outbound_audit.jsonl"):
                src_sc = root / cid / sidecar
                if src_sc.exists():
                    shutil.copy2(src_sc, stage / sidecar)
            (stage / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
            stage.rename(root / new_id)

    return c, diff


def find_case_id(root, query):
    """支持按 32 位 ID 或案卷名称关键词查找案卷。"""
    root = Path(root)
    q = (query or "").strip()
    if re.fullmatch(r"[0-9a-f]{32}", q) and (root / q / "case.json").exists():
        return q
    matches = []
    for p in sorted(root.glob("*/case.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        nm = raw.get("name") or ""
        if q and q in nm:
            matches.append((p.parent.name, nm, bool(raw.get("reprocessed_from"))))
    # 优先匹配原案（非副本）
    orig = [m for m in matches if not m[2]]
    picked = orig[0] if orig else (matches[0] if matches else None)
    if not picked:
        raise ValueError(f"未找到匹配「{query}」的案卷")
    return picked[0]


def format_diff_markdown(diff, new_case=None):
    t = diff.get("timings") or {}
    t_str = (
        f"（版面 {t.get('evidence_sec', 0)}s / 段落 {t.get('candidates_sec', 0)}s / 选重点 {t.get('rank_sec', 0)}s / 聊天 {t.get('chat_sec', 0)}s）"
        if t
        else ""
    )
    lines = [
        f"### 重新整理对比：{diff['source_name']} (v{diff['source_version']})",
        f"- 模式：{'含本地 AI (' + diff['model_name'] + ')' if diff['use_ai'] else '快速规则模式'} | 耗时：`{diff['elapsed_sec']}s` {t_str}",
        f"- 概要：{diff['summary']}",
        "",
        "| 指标 | 改前 | 改后 | 变化 |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for m in diff["metrics"]:
        lines.append(f"| {m['label']} | {m['before']} | {m['after']} | {m['delta']} |")
    if diff["doc_changes"]:
        lines.append("")
        lines.append(f"#### 主要单份材料变化（展示前 {min(15, len(diff['doc_changes']))} / 共 {diff['doc_changes_total']} 份）")
        for ch in diff["doc_changes"][:15]:
            lines.append(f"- **{ch['doc']}**（{ch['filename']}）：{ch['summary']}")
    if new_case and not diff.get("dry_run"):
        port = os.getenv("CASE_PORT", "5178")
        lines.append("")
        lines.append(f"- 新副本名称：{new_case['name']}")
        lines.append(f"- 浏览器直达（含改前对比）：http://127.0.0.1:{port}/#{new_case['id']}/diff")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="对指定案卷执行非破坏性重新整理并输出改前后对比")
    parser.add_argument("target", help="案卷 32 位 ID 或案卷名称关键词（如 模拟案卷 / 买卖合同纠纷）")
    parser.add_argument("--no-ai", action="store_true", help="仅跑规则版面与段落聚合（不调用本地大模型，速度极快）")
    parser.add_argument("--model", default=None, help="指定本地模型目录（默认 .models/qwen）")
    parser.add_argument("--label", default="", help="附加在副本名称中的短标签（如 8B对比 / 第2步）")
    parser.add_argument("--dry-run", action="store_true", help="只输出改前后对比，不生成新副本写盘")
    parser.add_argument("--data", default=None, help="案卷数据目录（默认 MVP/data）")
    args = parser.parse_args()

    root = Path(args.data or os.getenv("CASE_DATA") or (BASE / "data"))
    cid = find_case_id(root, args.target)
    new_case, diff = reorganize_case(
        root,
        cid,
        use_ai=not args.no_ai,
        model_dir=args.model,
        label=args.label,
        dry_run=args.dry_run,
    )
    print(format_diff_markdown(diff, new_case))


if __name__ == "__main__":
    main()
