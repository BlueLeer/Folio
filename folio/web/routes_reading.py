"""阅卷交互修订、重新整理副本、旧卷复核及智能目录规划路由。"""

from datetime import datetime
from pathlib import Path
import json
import re
import shutil
import tempfile
import uuid
from flask import Blueprint, request

from folio.core import jobs, store
from folio.facts import case_facts
from folio.reading import chat_summary, cross_audit, evidence, organizer, reading, reorganize

bp = Blueprint("reading_routes", __name__)


@bp.post("/api/<cid>/reorganize")
def reorganize_endpoint(cid):
    body = request.get_json(silent=True) or {}
    use_ai = bool(body.get("use_ai", True))
    label = store.clean(body.get("label", ""))[:20]
    run_async = request.args.get("async") == "1" or bool(body.get("async"))
    root_snapshot = store.ROOT

    # 提交任务时按案卷加锁检查版本，在同一时间点冻结 case.json、侧车处置文件与原件哈希校验
    with store.case_lock(cid):
        c = store.load(cid, locate=False)
        store.check_version(c)
        frozen_snap = reorganize.capture_reorg_snapshot(root_snapshot, cid)
        case_title = reading.name(frozen_snap["src_case"])

    def _abort_check():
        return jobs.is_case_purged(cid) or not (root_snapshot / cid / "case.json").exists()

    if run_async:
        title = f"重新整理「{case_title[:18]}」" + ("（含本地 AI）" if use_ai else "（规则模式）")

        def _work(report):
            report(5, "已冻结原案快照，开始识别与整理…")
            new_case, diff = reorganize.reorganize_case(
                root_snapshot,
                cid,
                use_ai=use_ai,
                label=label,
                progress_cb=report,
                frozen_snapshot=frozen_snap,
                abort_check=_abort_check,
            )
            report(98, "正在保存改前后对比…")
            return dict(
                cid=new_case["id"],
                route="diff",
                display_name=reading.name(new_case),
                version_notice=diff.get("version_notice") or "",
            )

        return jobs.submit("reorganize", title, _work, cid=cid), 202

    new_case, _ = reorganize.reorganize_case(
        root_snapshot,
        cid,
        use_ai=use_ai,
        label=label,
        frozen_snapshot=frozen_snap,
        abort_check=_abort_check,
    )
    return store.view(new_case)


@bp.post("/api/<cid>/reread")
def reread(cid):
    c = store.load(cid)
    store.check_version(c)
    if c.get("reprocessed_from"):
        raise ValueError("请从原案创建新的复核副本")
    c["reprocessed_from"] = dict(id=cid, version=c["version"])
    c.update(
        id=uuid.uuid4().hex,
        name=f"{reading.name(c)} · 复核副本 {datetime.now().strftime('%Y%m%d')}",
        created=datetime.now().strftime("%m-%d %H:%M"),
        version=1,
        exports={},
    )
    with tempfile.TemporaryDirectory(dir=store.ROOT) as tmp:
        stage = Path(tmp) / c["id"]
        stage.mkdir()
        for s in c["sources"]:
            sid = s["id"]
            if not re.fullmatch(r"(?:E[0-9]+|F[0-9a-f]{32})", sid):
                raise ValueError("原件索引不正确")
            shutil.copytree(store.ROOT / cid / sid, stage / sid)
        targets = evidence.prepare(c, c["docs"], stage)
        if not targets:
            raise ValueError("当前没有适用新版识别的旧材料")
        reading.rank(c, targets, True)
        cues = cross_audit.build_structured_cues(c, use_ai=False)
        if any(chat_summary._doc_has_chat_page(d) for d in c["docs"]):
            c["chat_claims"] = chat_summary.summarize(c, use_ai=True, cues=cues)
            chat_summary.sync_chat_keys(c)
        if isinstance(c.get("case_facts"), dict) and c["case_facts"].get("facts"):
            case_facts.rebind_case_facts(c)
        result = store.view(c)
        (stage / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        stage.rename(store.ROOT / c["id"])
    return result


@bp.get("/api/organizer/engines")
def organizer_engines():
    return organizer.available_engines()


@bp.get("/api/<cid>/organize/plan")
def get_organize_plan(cid):
    c = store.load(cid, locate=False)
    plan_id = request.args.get("plan_id") or None
    plan = organizer.load_plan_sidecar(store.ROOT / cid, plan_id=plan_id)
    if not plan:
        return {"plan": None}
    return {"plan": plan, "stale": plan.get("case_version") != c.get("version")}


@bp.post("/api/<cid>/organize/plan")
def create_organize_plan(cid):
    body = request.json or {}
    engine = str(body.get("engine") or "rules").strip()
    desensitize = body.get("desensitize")
    if desensitize is not None:
        if type(desensitize) is not bool:
            raise ValueError("脱敏参数格式无效")
    timeout = max(30, min(300, int(body.get("timeout") or 180)))
    async_mode = request.args.get("async") == "1" or bool(body.get("async"))
    if engine.startswith("cli:"):
        if body.get("authorized") is not True:
            raise ValueError("调用本机 CLI 规划引擎前须由律师显式勾选授权")

    with store.case_lock(cid):
        c = store.load(cid)
        store.check_version(c)
        frozen_case = json.loads(json.dumps(c, ensure_ascii=False))
        frozen_version = c.get("version", 0)
        submitted_at = datetime.now().isoformat(timespec="microseconds")

    def _abort_check():
        return jobs.is_case_purged(cid) or not (store.ROOT / cid / "case.json").exists()

    if async_mode and engine != "rules":
        def _worker(rep):
            case_dir = store.ROOT / cid
            if _abort_check():
                raise ValueError("案卷已删除，规划任务已终止")
            plan = organizer.generate_plan(
                frozen_case,
                engine=engine,
                desensitize=desensitize,
                case_dir=None,
                audit_dir=case_dir,
                audit_lock=store.case_lock(cid),
                abort_check=_abort_check,
                submitted_at=submitted_at,
                timeout=timeout,
                progress_cb=rep,
            )
            with store.case_lock(cid):
                if _abort_check():
                    raise ValueError("案卷已删除，已丢弃规划结果")
                organizer.save_plan_sidecar(case_dir, plan)
            return dict(cid=cid, plan_id=plan["plan_id"], case_version=frozen_version, route="orgplan")

        job = jobs.submit(
            "organize_plan",
            f"智能整理提案 · {engine}",
            _worker,
            cid=cid,
        )
        return job, 202

    plan = organizer.generate_plan(
        frozen_case,
        engine=engine,
        desensitize=desensitize,
        case_dir=None,
        audit_dir=store.ROOT / cid,
        audit_lock=store.case_lock(cid),
        abort_check=_abort_check,
        submitted_at=submitted_at,
        timeout=timeout,
    )
    with store.case_lock(cid):
        if not _abort_check():
            organizer.save_plan_sidecar(store.ROOT / cid, plan)
    return plan


@bp.post("/api/<cid>/reading")
def revise(cid):
    with store.case_lock(cid):
        c = store.load(cid)
        store.check_version(c)
        body = request.json or {}
        if body.get("op") == "apply_plan" and body.get("plan_id"):
            saved_plan = organizer.load_plan_sidecar(store.ROOT / cid, plan_id=body.get("plan_id"))
            if not saved_plan:
                raise ValueError("未找到对应的整理提案，请重新生成")
            if saved_plan.get("case_id") and saved_plan.get("case_id") != cid:
                raise ValueError("整理提案不属于当前案卷，已拒绝应用")
            if int(saved_plan.get("case_version", -1)) != int(c.get("version", 0)):
                raise ValueError("整理提案已过期（案卷已有新改动），请重新生成提案后再应用")
        reading.apply(c, body, store.get_pack(c), store.validate_amount)
        brief_summary = c.pop("_brief_update_summary", None)
        if (
            body.get("op") in ("split", "merge", "recompose", "ocr", "meta", "ignore", "batch_move", "restore_categories", "apply_plan")
            and isinstance(c.get("case_facts"), dict)
            and c["case_facts"].get("facts")
        ):
            case_facts.rebind_case_facts(c)
        c["version"] += 1
        result = store.view(c)
        if brief_summary is not None:
            result["brief_update_summary"] = brief_summary
        store.save(c)
        return result
