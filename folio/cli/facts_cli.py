"""模式 A 命令行桥接工具：导出案卷 OCR 包 / 导入任意大脑生成的通用 facts.json 并本地验真绑定原图坐标。

用法示例：
  1) 导出案卷 OCR 包供 Agent / 外部强模型精读：
     .venv/bin/python facts_cli.py export <案卷ID或名称> --out /tmp/packet.json
  2) 导入 facts.json 并生成独立复核副本（绝不改动原案）：
     .venv/bin/python facts_cli.py import <案卷ID或名称> /tmp/facts.json --copy --label "模式A全案精读" --engine custom
  3) 直接调用用户指定的 OpenAI 兼容接口（如本地 Ollama 或云端强模型）：
     .venv/bin/python facts_cli.py call <案卷ID或名称> --base-url http://127.0.0.1:11434/v1 --model qwen3:14b --copy
"""

import argparse
import copy
import json
import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

from folio.facts import case_facts
from folio.ai import llm_bridge
from folio.classic import pack as pack_mod
from folio.reading import reading
from folio.reading import reorganize
from folio.classic import skeleton

from folio.core.config import PROJECT_ROOT

BASE = PROJECT_ROOT


def _load_case(root, cid):
    p = root / cid / "case.json"
    raw = json.loads(p.read_text(encoding="utf-8"))
    pack = pack_mod.load(raw.get("pack") or pack_mod.DEFAULT)
    return reading.prepare(skeleton.migrate(raw, pack), root / cid)


def apply_facts_to_case(
    root,
    cid,
    raw_facts,
    *,
    engine="agent",
    create_copy=True,
    label="模式A精读",
    preverified=False,
    expected_version=None,
):
    """将 facts JSON 经本机 OCR 坐标验真后写入独立副本（默认）或目标案卷，完整继承既有 decisions 与 changes。"""
    root = Path(root)
    src = _load_case(root, cid)
    if expected_version is not None and str(src.get("version")) != str(expected_version):
        raise ValueError("案件有新版本（可能已有新裁决或修订），请刷新后重试")
    if preverified:
        bundle = raw_facts
        report = dict(errors=[], warnings=[], redo=[], stats=bundle.get("stats") or {})
    else:
        bundle, report = case_facts.verify_and_ground(src, raw_facts, engine=engine)
    if not bundle.get("facts"):
        raise ValueError("导入失败：没有任何事实通过本机 OCR 原文回查。错误：" + "；".join(report["errors"][:5]))

    if not create_copy:
        src["case_facts"] = bundle
        src["version"] += 1
        p = root / cid / "case.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(src, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return src, bundle, report

    c = copy.deepcopy(src)
    new_id = uuid.uuid4().hex
    now = datetime.now()
    base_name = reorganize._base_case_name(reading.name(src))
    tag = f"（{label}）" if label else ""
    c["reprocessed_from"] = dict(id=cid, version=src["version"], name=reading.name(src))
    c.update(
        id=new_id,
        name=f"{base_name} · {label or '模式A精读'} {now.strftime('%Y%m%d %H:%M')}",
        created=now.strftime("%m-%d %H:%M"),
        version=1,
        exports={},
    )
    c["case_facts"] = bundle

    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / new_id
        stage.mkdir()
        for s in c.get("sources", []):
            sid = s["id"]
            if re.fullmatch(r"(?:E[0-9]+|F[0-9a-f]{32})", sid) and (root / cid / sid).exists():
                shutil.copytree(root / cid / sid, stage / sid)
        for sidecar_name in ("coverage.json", "ledger.json"):
            sc_src = root / cid / sidecar_name
            if sc_src.is_file():
                shutil.copy2(sc_src, stage / sidecar_name)
        (stage / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        stage.rename(root / new_id)
    return c, bundle, report


def main():
    parser = argparse.ArgumentParser(description="模式 A 全案事实表导出 / 验真导入 / 可插拔大脑调用工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_exp = sub.add_parser("export", help="导出案卷 OCR 数据包")
    p_exp.add_argument("target", help="案卷 32 位 ID 或名称关键词")
    p_exp.add_argument("--out", default=None, help="输出文件路径（不填则打印到 stdout）")
    p_exp.add_argument("--max-chars", type=int, default=2600)

    p_imp = sub.add_parser("import", help="导入任意大脑生成的 facts.json 并本机验真绑定原图坐标")
    p_imp.add_argument("target", help="案卷 32 位 ID 或名称关键词")
    p_imp.add_argument("facts_file", help="facts.json 文件路径")
    p_imp.add_argument("--engine", default="agent", help="来源大脑标识（如 antigravity / claude / gpt / qwen3-14b）")
    p_imp.add_argument("--in-place", action="store_true", help="直接写入目标案卷（默认生成独立副本不改原案）")
    p_imp.add_argument("--label", default="模式A精读", help="独立副本名称标签")

    p_call = sub.add_parser("call", help="调用指定 OpenAI 兼容接口生成全案事实表并本机验真")
    p_call.add_argument("target", help="案卷 32 位 ID 或名称关键词")
    p_call.add_argument("--base-url", required=True)
    p_call.add_argument("--model", required=True)
    p_call.add_argument("--api-key", default="")
    p_call.add_argument("--in-place", action="store_true")
    p_call.add_argument("--label", default="强模型精读")

    args = parser.parse_args()
    root = Path(os.getenv("CASE_DATA") or (BASE / "data"))
    cid = reorganize.find_case_id(root, args.target)

    if args.cmd == "export":
        c = _load_case(root, cid)
        pkt = case_facts.export_ocr_packet(c, max_chars_per_doc=args.max_chars)
        text = json.dumps(pkt, ensure_ascii=False, indent=2)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"已导出 {pkt['docs_count']} 份材料 OCR 包至 {args.out}（{len(text)} 字符）")
        else:
            print(text)
    elif args.cmd == "import":
        raw_obj = json.loads(Path(args.facts_file).read_text(encoding="utf-8"))
        out_case, bundle, report = apply_facts_to_case(
            root,
            cid,
            raw_obj,
            engine=args.engine,
            create_copy=not args.in_place,
            label=args.label,
        )
        port = os.getenv("CASE_PORT", "5178")
        st = report["stats"]
        print(
            f"验真完成（大脑={bundle['engine']}）：接收事实 {st['facts_accepted']} 条、"
            f"记载 {st['recs_total'] - st['recs_rejected']}/{st['recs_total']} 条通过原图坐标回查、"
            f"自动检出跨文档冲突 {st['conflicts_found']} 项、待留意事项 {st['attentions_accepted']} 项。"
        )
        if report["errors"]:
            print("拒收提示:", "；".join(report["errors"][:5]))
        if report["warnings"]:
            print("规范提醒:", "；".join(report["warnings"][:5]))
        print(f"案卷名称：{out_case['name']}")
        print(f"浏览器直达（全案事实表）：http://127.0.0.1:{port}/#{out_case['id']}/facts")
    elif args.cmd == "call":
        src = _load_case(root, cid)
        bundle, report = llm_bridge.run_external_facts(
            src,
            base_url=args.base_url,
            model=args.model,
            api_key=args.api_key,
        )
        out_case, _, _ = apply_facts_to_case(
            root,
            cid,
            bundle,
            engine=bundle["engine"],
            create_copy=not args.in_place,
            label=args.label,
        )
        port = os.getenv("CASE_PORT", "5178")
        print(f"强模型精读并本机验真完成：{out_case['name']} -> http://127.0.0.1:{port}/#{out_case['id']}/facts")


if __name__ == "__main__":
    main()
