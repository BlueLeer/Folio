"""案件重新整理引擎（人机皆可触发，绝不覆盖原案，保护律师人工整理成果并生成改前后对比报告）。

Web 端通过 POST /api/<cid>/reorganize 调用；
命令行/Agent 可直接运行：
  .venv/bin/python reorganize.py <案卷ID或名称关键词> [--no-ai] [--model .models/qwen3-8b-4bit] [--label 标签] [--dry-run]
"""

import argparse
import copy
import hashlib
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

from folio.ai import runner as ai_runner
from folio.classic import pack as pack_mod
from folio.classic import skeleton
from folio.core.config import PROJECT_ROOT
from folio.facts import case_facts, decisions
from folio.reading import chat_summary, cross_audit, evidence, reading

BASE = PROJECT_ROOT
SIDECAR_FILES = ("coverage.json", "ledger.json", "outbound_audit.jsonl")
BOX_DRIFT_TOL = 0.015

MANUAL_OP_ORDER = (
    "custom_groups",
    "doc_title",
    "doc_category",
    "doc_ignored",
    "item_edit",
    "item_pin",
    "item_flag",
    "item_confirm",
    "item_add",
    "item_remove",
)
MANUAL_OP_LABELS = {
    "custom_groups": "自建分类顺序",
    "doc_title": "材料改名",
    "doc_category": "手工分类",
    "doc_ignored": "忽略状态",
    "item_edit": "摘录修订",
    "item_pin": "置顶设置",
    "item_flag": "待核留疑",
    "item_confirm": "人工核对",
    "item_add": "手工新增",
    "item_remove": "删除记录",
}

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


def _norm_text(s):
    return re.sub(r"\s+", "", str(s or ""))


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _verify_immutable_sources(root, cid, raw_case):
    """校验不可变原件索引与磁盘原件 SHA-256，防止原件损坏或非法路径。"""
    cdir = Path(root) / cid
    sources = raw_case.get("sources") or []
    src_by_id = {}
    for s in sources:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "")
        if not re.fullmatch(r"(?:E[0-9]+|F[0-9a-f]{32})", sid):
            raise ValueError("原件索引不正确")
        src_by_id[sid] = s
        sdir = cdir / sid
        expected_sha = str(s.get("sha") or "").strip().lower()
        if expected_sha and sdir.exists():
            source_files = sorted(p for p in sdir.glob("source.*") if p.is_file())
            if source_files:
                actual_sha = _sha256_bytes(source_files[0].read_bytes()).lower()
                if actual_sha != expected_sha:
                    raise ValueError(f"原件 {sid} 哈希校验不一致，已中止重新整理以保护原卷")

    if src_by_id:
        for d in raw_case.get("docs") or []:
            for ref in d.get("refs") or []:
                if not isinstance(ref, (list, tuple)) or len(ref) < 2:
                    continue
                sid, pg = str(ref[0]), int(ref[1])
                if sid not in src_by_id or pg < 0:
                    raise ValueError(f"材料 {d.get('id', '')} 的原件页引用无效（{sid}/{pg}）")


def _read_sidecars_state(cdir):
    """读取案卷目录中的侧车文件原文与 SHA-256 哈希。"""
    cdir = Path(cdir)
    raw_map = {}
    hash_map = {}
    for name in SIDECAR_FILES:
        p = cdir / name
        if p.exists() and p.is_file():
            data = p.read_bytes()
            raw_map[name] = data
            hash_map[name] = _sha256_bytes(data)
        else:
            hash_map[name] = ""
    return raw_map, hash_map


def capture_reorg_snapshot(root, cid):
    """在同一时间点冻结原案 case.json、侧车处置文件与原件哈希校验结果（建议在 case_lock 内调用）。"""
    root = Path(root)
    src_path = root / cid / "case.json"
    if not re.fullmatch(r"[0-9a-f]{32}", cid) or not src_path.exists():
        raise ValueError("未找到要重新整理的案卷")

    raw_bytes = src_path.read_bytes()
    raw = json.loads(raw_bytes.decode("utf-8"))
    _verify_immutable_sources(root, cid, raw)
    sidecar_bytes, sidecar_hashes = _read_sidecars_state(root / cid)
    pack = pack_mod.load(raw.get("pack") or pack_mod.DEFAULT)
    src_case = reading.prepare(skeleton.migrate(raw, pack), root / cid)
    return dict(
        source_id=cid,
        source_version=int(src_case.get("version") or 1),
        source_case_sha=_sha256_bytes(raw_bytes),
        src_case=copy.deepcopy(src_case),
        sidecars=sidecar_bytes,
        sidecar_hashes=sidecar_hashes,
        captured_at=datetime.now().isoformat(timespec="seconds"),
    )


def inspect_source_live_status(root, source_id, base_version, base_sidecar_hashes=None):
    """检查原案当前版本与侧车文件是否已相对重整基线发生变化（纯只读）。"""
    root = Path(root)
    if not source_id or not re.fullmatch(r"[0-9a-f]{32}", str(source_id)):
        return dict(
            source_exists=False,
            base_version=int(base_version or 1),
            current_version=None,
            version_changed=False,
            sidecars_changed=False,
            changed_sidecars=[],
            changed=False,
            notice="",
        )
    cdir = root / source_id
    cpath = cdir / "case.json"
    if not cpath.exists():
        return dict(
            source_exists=False,
            base_version=int(base_version or 1),
            current_version=None,
            version_changed=False,
            sidecars_changed=False,
            changed_sidecars=[],
            changed=False,
            notice=f"基于 v{int(base_version or 1)}（原卷已不存在）",
        )
    try:
        live_raw = json.loads(cpath.read_text(encoding="utf-8"))
        cur_ver = int(live_raw.get("version") or 1)
    except (OSError, ValueError):
        cur_ver = None

    base_v = int(base_version or 1)
    ver_changed = cur_ver is not None and cur_ver != base_v
    changed_sc = []
    if isinstance(base_sidecar_hashes, dict):
        _, live_hashes = _read_sidecars_state(cdir)
        for name in SIDECAR_FILES:
            if live_hashes.get(name, "") != base_sidecar_hashes.get(name, ""):
                changed_sc.append(name)
    sc_changed = bool(changed_sc)
    changed = ver_changed or sc_changed

    notice = ""
    if ver_changed and sc_changed:
        notice = f"基于 v{base_v}，原卷现为 v{cur_ver}（处置记录亦已更新：{', '.join(changed_sc)}），已保留两版且未自动合并"
    elif ver_changed:
        notice = f"基于 v{base_v}，原卷现为 v{cur_ver}，已保留两版且未自动合并"
    elif sc_changed:
        notice = f"基于 v{base_v}，原卷处置记录已更新（{', '.join(changed_sc)}），已保留两版且未自动合并"

    return dict(
        source_exists=True,
        base_version=base_v,
        current_version=cur_ver,
        version_changed=ver_changed,
        sidecars_changed=sc_changed,
        changed_sidecars=changed_sc,
        changed=changed,
        notice=notice,
    )


def _confirmed_item_pairs(case):
    """提取 confirmations 审计流水中可核验的人工确认 (doc_id, item_id) 集合。"""
    pairs = set()
    for cf in case.get("confirmations") or []:
        if not isinstance(cf, dict):
            continue
        ttype = cf.get("target_type")
        if ttype == "item" and cf.get("target_id"):
            pairs.add((str(cf.get("doc") or ""), str(cf["target_id"])))
        elif ttype == "doc" and cf.get("target_id"):
            did = str(cf["target_id"])
            for iid in cf.get("items") or []:
                pairs.add((did, str(iid)))
    return pairs


def _has_verifiable_item_confirmation(case, doc_id, it, confirmed_pairs):
    if it.get("status") != "confirmed" or it.get("recheck") or it.get("verify"):
        return False
    if isinstance(it.get("human_verified"), dict) and it["human_verified"].get("status"):
        return True
    if it.get("verified"):
        return True
    iid = str(it.get("id") or "")
    return (doc_id, iid) in confirmed_pairs or ("", iid) in confirmed_pairs


def _extract_manual_ledger(src_case):
    """在重置任何机器派生字段前，完整提取全部人工整理操作及其不可变来源锚点。"""
    ops = []
    seq = 0

    def _add_op(op_type, **kw):
        nonlocal seq
        seq += 1
        rec = dict(
            op_id=f"MO-{seq:04d}",
            op_type=op_type,
            op_label=MANUAL_OP_LABELS.get(op_type, op_type),
            **kw,
        )
        ops.append(rec)
        return rec

    custom_groups = list(src_case.get("custom_groups") or [])
    if custom_groups:
        _add_op(
            "custom_groups",
            doc="",
            doc_title="全卷分组",
            page=0,
            old_value=list(custom_groups),
            groups=list(custom_groups),
        )

    confirmed_pairs = _confirmed_item_pairs(src_case)
    custom_groups_set = set(custom_groups)

    for d in src_case.get("docs") or []:
        did = d["id"]
        dtitle = d.get("title") or did
        stem = Path(d.get("filename") or "").stem
        default_cat = reading.group((stem or dtitle) + str(d.get("kind") or ""))
        mf = d.get("manual_fields") if isinstance(d.get("manual_fields"), dict) else {}
        legacy_manual = bool(d.get("manual")) and not mf

        title_manual = bool(mf.get("title")) or (
            legacy_manual and bool(dtitle) and dtitle != stem and not dtitle.startswith("微信 · ")
        )
        cat_manual = bool(mf.get("category")) or (
            legacy_manual
            and bool(d.get("category"))
            and (d.get("category") in custom_groups_set or d.get("category") != default_cat)
        )

        if title_manual:
            _add_op(
                "doc_title",
                doc=did,
                doc_title=dtitle,
                page=0,
                old_value=dtitle,
            )
        if cat_manual:
            _add_op(
                "doc_category",
                doc=did,
                doc_title=dtitle,
                page=0,
                old_value=d.get("category") or "其他材料",
            )
        if d.get("ignored"):
            _add_op(
                "doc_ignored",
                doc=did,
                doc_title=dtitle,
                page=0,
                old_value=d.get("ignored_reason") or "已忽略",
                ignored_reason=d.get("ignored_reason") or "已忽略",
                ignored_at=d.get("ignored_at") or "",
            )
            # 忽略材料整体保持冻结，不重提取其 items，避免忽略件回流
            continue

        for it in d.get("items") or []:
            anc = copy.deepcopy(it.get("source_anchor") or reading.build_item_source_anchor(src_case, d, it))
            is_manual_added = bool(it.get("manual_added")) or (
                bool(it.get("edited"))
                and not anc.get("sids")
                and not it.get("code")
                and not it.get("rid")
            )
            has_conf = _has_verifiable_item_confirmation(src_case, did, it, confirmed_pairs)

            if is_manual_added:
                _add_op(
                    "item_add",
                    doc=did,
                    doc_title=dtitle,
                    page=int(it.get("page") or 0),
                    item_id=it["id"],
                    old_title=it.get("title") or "补充事实",
                    old_value=it.get("text") or "",
                    item_copy=copy.deepcopy(it),
                    source_anchor=anc,
                )
                if has_conf:
                    _add_op(
                        "item_confirm",
                        doc=did,
                        doc_title=dtitle,
                        page=int(it.get("page") or 0),
                        item_id=it["id"],
                        old_title=it.get("title") or "",
                        old_value="已核对原文",
                        for_manual_added=True,
                        verified=bool(it.get("verified")),
                        human_verified=copy.deepcopy(it.get("human_verified")),
                        source_anchor=anc,
                    )
                continue

            if it.get("edited"):
                _add_op(
                    "item_edit",
                    doc=did,
                    doc_title=dtitle,
                    page=int(it.get("page") or 0),
                    item_id=it["id"],
                    old_title=it.get("title") or "",
                    old_value=it.get("text") or "",
                    old_values=copy.deepcopy(it.get("values") or {}),
                    origin_text=it.get("origin_text", ""),
                    origin_title=it.get("origin_title", ""),
                    source_anchor=anc,
                )
            if it.get("pinned"):
                _add_op(
                    "item_pin",
                    doc=did,
                    doc_title=dtitle,
                    page=int(it.get("page") or 0),
                    item_id=it["id"],
                    old_title=it.get("title") or "",
                    old_key=bool(it.get("key")),
                    old_value="置顶重点" if it.get("key") else "移出重点",
                    source_anchor=anc,
                )
            if it.get("status") == "doubtful":
                _add_op(
                    "item_flag",
                    doc=did,
                    doc_title=dtitle,
                    page=int(it.get("page") or 0),
                    item_id=it["id"],
                    old_title=it.get("title") or "",
                    old_value="标为待核实(留疑)",
                    source_anchor=anc,
                )
            if has_conf:
                _add_op(
                    "item_confirm",
                    doc=did,
                    doc_title=dtitle,
                    page=int(it.get("page") or 0),
                    item_id=it["id"],
                    old_title=it.get("title") or "",
                    old_value="已核对原文",
                    for_manual_added=False,
                    verified=bool(it.get("verified")),
                    human_verified=copy.deepcopy(it.get("human_verified")),
                    source_anchor=anc,
                )

        seen_rm_ids = set()
        for rr in d.get("removed_records") or []:
            if not isinstance(rr, dict):
                continue
            rid_str = str(rr.get("id") or "")
            if rid_str:
                seen_rm_ids.add(rid_str)
            anc = copy.deepcopy(rr.get("source_anchor") or {})
            _add_op(
                "item_remove",
                doc=did,
                doc_title=dtitle,
                page=int(anc.get("source_page") or 0),
                item_id=rid_str,
                old_title=rr.get("title") or "已删除摘录",
                old_value=rr.get("text") or "",
                removed_record=copy.deepcopy(rr),
                source_anchor=anc,
                legacy_id_only=not bool(anc.get("source_instance")),
            )
        for rid_str in d.get("removed_items") or []:
            rid_str = str(rid_str or "")
            if not rid_str or rid_str in seen_rm_ids:
                continue
            seen_rm_ids.add(rid_str)
            _add_op(
                "item_remove",
                doc=did,
                doc_title=dtitle,
                page=0,
                item_id=rid_str,
                old_title="历史删除记录",
                old_value=f"旧编号 {rid_str}",
                removed_record=None,
                source_anchor={},
                legacy_id_only=True,
            )

    return dict(ops=ops, custom_groups=custom_groups)


def _boxes_drifted(old_boxes, new_boxes):
    if not old_boxes and not new_boxes:
        return False
    if len(old_boxes) != len(new_boxes):
        return True
    for ob, nb in zip(old_boxes, new_boxes):
        if len(ob) != 4 or len(nb) != 4:
            return True
        if max(abs(float(ob[i]) - float(nb[i])) for i in range(4)) > BOX_DRIFT_TOL:
            return True
    return False


def _build_source_page_index(c):
    """建立 (source_instance, source_page) -> [(doc, doc_page_idx), ...] 索引。"""
    idx = {}
    for d in c.get("docs") or []:
        if d.get("ignored"):
            continue
        for pg_i, ref in enumerate(d.get("refs") or []):
            if isinstance(ref, (list, tuple)) and len(ref) >= 2:
                key = (str(ref[0]), int(ref[1]))
            else:
                key = (str(d["id"]), pg_i)
            idx.setdefault(key, []).append((d, pg_i))
    return idx


def _match_and_check_anchor(c, sp_index, anc):
    """严格按原件实例 + 原始页 + span/框匹配候选并校验底层原文/坐标/否定语境/字段语义。"""
    src_inst = str(anc.get("source_instance") or "")
    src_pg = anc.get("source_page")
    if not src_inst or src_pg is None:
        return "unmatched", None, "缺少原件来源锚点，禁止按标题或文本相似度自动关联"

    locs = sp_index.get((src_inst, int(src_pg))) or []
    if not locs:
        return "unmatched", None, f"未找到原件页 {src_inst}/P{int(src_pg) + 1}"

    page_cands = []
    for doc, pg_i in locs:
        for it in doc.get("items") or []:
            if it.get("manual_added"):
                continue
            if int(it.get("page") or 0) == pg_i:
                page_cands.append((doc, pg_i, it))

    old_sids = [str(s) for s in (anc.get("sids") or []) if s]
    old_boxes = [b for b in (anc.get("boxes") or []) if isinstance(b, (list, tuple)) and len(b) == 4]

    matched = []
    if old_sids:
        old_set = set(old_sids)
        exact = []
        overlap = []
        for doc, pg_i, it in page_cands:
            c_sids = set(str(s) for s in (it.get("sids") or ([it["sid"]] if it.get("sid") else [])) if s)
            if c_sids == old_set:
                exact.append((doc, pg_i, it))
            elif c_sids & old_set:
                overlap.append((doc, pg_i, it))
        matched = exact if exact else overlap
    elif old_boxes:
        for doc, pg_i, it in page_cands:
            c_boxes = list(it.get("regions") or ([it["box"]] if it.get("box") else []))
            if any(
                reading._box_overlap_ratio(ob, cb) >= 0.70
                for ob in old_boxes
                for cb in c_boxes
                if isinstance(cb, (list, tuple)) and len(cb) == 4
            ):
                matched.append((doc, pg_i, it))
    else:
        return "unmatched", None, "无行号或原图框锚点，禁止模糊匹配"

    if not matched:
        return "unmatched", None, "重整后该原件位置未生成对应条目"
    if len(matched) > 1:
        return "unmatched", None, f"同一原件锚点命中 {len(matched)} 条候选，存在歧义，待人工选择"

    cand_doc, cand_pg, cand_it = matched[0]
    new_anc = reading.build_item_source_anchor(c, cand_doc, cand_it)

    reasons = []
    old_texts_norm = [_norm_text(t) for t in (anc.get("span_texts") or [])]
    new_texts_norm = [_norm_text(t) for t in (new_anc.get("span_texts") or [])]
    if old_texts_norm != new_texts_norm:
        reasons.append("底层原文内容已变化")
    if _boxes_drifted(old_boxes, new_anc.get("boxes") or []):
        reasons.append("原图坐标框发生漂移")
    if sorted(anc.get("adj_neg_tokens") or []) != sorted(new_anc.get("adj_neg_tokens") or []):
        reasons.append("相邻行否定或限定语境发生变化")
    if anc.get("field_kind") and new_anc.get("field_kind") and anc["field_kind"] != new_anc["field_kind"]:
        reasons.append(f"字段语义类型变更（{anc['field_kind']} → {new_anc['field_kind']}）")

    if reasons:
        return "invalidated", (cand_doc, cand_pg, cand_it, new_anc), "；".join(reasons)
    return "kept", (cand_doc, cand_pg, cand_it, new_anc), ""


def _reconcile_manual_ledger(c, ledger):
    """将提取的人工操作按严格锚点与不可变规则回贴到重整后案卷，并执行 100% 核算守恒校验。"""
    docs_by_id = {d["id"]: d for d in c.get("docs") or []}
    sp_index = _build_source_page_index(c)
    ops = ledger.get("ops") or []

    kept_entries = []
    invalidated_entries = []
    unmatched_entries = []
    review_queue = []

    by_type = {
        k: dict(op_type=k, label=MANUAL_OP_LABELS[k], input=0, kept=0, invalidated=0, unmatched=0)
        for k in MANUAL_OP_ORDER
    }

    def _record_outcome(op, status, *, reason="", new_value="", doc_id=None, page=None, item_id="", regions=None, source_anchor=None):
        ot = op["op_type"]
        by_type.setdefault(ot, dict(op_type=ot, label=MANUAL_OP_LABELS.get(ot, ot), input=0, kept=0, invalidated=0, unmatched=0))
        by_type[ot]["input"] += 1
        by_type[ot][status] += 1

        eff_doc = doc_id if doc_id is not None else op.get("doc", "")
        eff_doc_obj = docs_by_id.get(eff_doc)
        eff_doc_title = (eff_doc_obj.get("title") if eff_doc_obj else op.get("doc_title")) or eff_doc
        eff_page = int(page if page is not None else op.get("page", 0))
        anc = source_anchor if source_anchor is not None else (op.get("source_anchor") or {})
        eff_regions = list(regions) if regions is not None else list(anc.get("boxes") or [])
        src_ref = f"{anc.get('source_instance')}/P{int(anc.get('source_page', 0)) + 1}" if anc.get("source_instance") else ""

        entry = dict(
            review_id=f"REV-{op['op_id']}",
            op_id=op["op_id"],
            op_type=ot,
            op_label=MANUAL_OP_LABELS.get(ot, ot),
            status=status,
            doc=eff_doc,
            doc_title=eff_doc_title,
            page=eff_page,
            item_id=item_id or op.get("item_id", ""),
            source_ref=src_ref,
            source_anchor=copy.deepcopy(anc),
            regions=eff_regions,
            old_title=op.get("old_title", ""),
            old_value=op.get("old_value", ""),
            old_key=op.get("old_key"),
            new_value=new_value,
            reason=reason,
            resolved=False,
        )
        if status == "kept":
            kept_entries.append(entry)
        elif status == "invalidated":
            invalidated_entries.append(entry)
            review_queue.append(entry)
        else:
            unmatched_entries.append(entry)
            review_queue.append(entry)
        return entry

    # 按顺序处理：先分组与文档级属性，再处理手工新增，再处理编辑/置顶/留疑/确认，最后处理删除
    restored_manual_added = {}  # old_item_id -> (doc, new_item, invalidated_bool)
    to_remove_items = []  # (doc, item_id, op, rm_rec)

    # 1) 全卷自定义分组 & 文档级人工字段
    for op in ops:
        ot = op["op_type"]
        if ot == "custom_groups":
            c["custom_groups"] = list(op.get("groups") or [])
            _record_outcome(op, "kept", new_value="、".join(c["custom_groups"]))
        elif ot == "doc_title":
            d = docs_by_id.get(op["doc"])
            if d:
                auto_t = d.get("title") or ""
                if auto_t and auto_t != op["old_value"]:
                    d["auto_title_suggestion"] = auto_t
                d["title"] = op["old_value"]
                reading._mark_manual_field(d, "title")
                _record_outcome(op, "kept", new_value=d["title"], doc_id=d["id"])
            else:
                _record_outcome(op, "unmatched", reason="对应材料已不存在")
        elif ot == "doc_category":
            d = docs_by_id.get(op["doc"])
            if d:
                cat = op["old_value"]
                if cat not in reading.GROUPS and cat not in (c.get("custom_groups") or []):
                    c.setdefault("custom_groups", []).append(cat)
                d["category"] = cat
                reading._mark_manual_field(d, "category")
                _record_outcome(op, "kept", new_value=cat, doc_id=d["id"])
            else:
                _record_outcome(op, "unmatched", reason="对应材料已不存在")
        elif ot == "doc_ignored":
            d = docs_by_id.get(op["doc"])
            if d:
                d["ignored"] = True
                d["ignored_reason"] = op.get("ignored_reason") or "已忽略"
                if op.get("ignored_at"):
                    d["ignored_at"] = op["ignored_at"]
                _record_outcome(op, "kept", new_value=d["ignored_reason"], doc_id=d["id"])
            else:
                _record_outcome(op, "unmatched", reason="对应材料已不存在")

    # 2) 手工新增条目（含无 OCR 行的原图框手录项）
    for op in ops:
        if op["op_type"] != "item_add":
            continue
        anc = op.get("source_anchor") or {}
        src_inst, src_pg = str(anc.get("source_instance") or ""), anc.get("source_page")
        locs = sp_index.get((src_inst, int(src_pg))) if (src_inst and src_pg is not None) else []
        if not locs:
            _record_outcome(op, "unmatched", reason="手工新增条目的原件页未找到")
            continue
        target_doc, target_pg = locs[0]
        it_copy = copy.deepcopy(op["item_copy"])
        it_copy["page"] = target_pg
        it_copy["manual_added"] = True
        it_copy["edited"] = True
        it_copy["pinned"] = True
        # 检查手录框内重叠 OCR 原文是否变化
        new_anc = reading.build_item_source_anchor(c, target_doc, it_copy)
        old_ov = [_norm_text(t) for t in (anc.get("span_texts") or [])]
        new_ov = [_norm_text(t) for t in (new_anc.get("span_texts") or [])]
        if old_ov != new_ov:
            it_copy["status"] = "pending"
            it_copy["recheck"] = True
            it_copy.pop("human_verified", None)
            it_copy["reorg_notice"] = "框内底层原文已变化，请复核手录内容"
            target_doc.setdefault("items", []).append(it_copy)
            restored_manual_added[op["item_id"]] = (target_doc, it_copy, True)
            _record_outcome(
                op,
                "invalidated",
                reason="框内底层原文已变化，已保留手录项并撤去旧确认待核",
                new_value=" / ".join(new_anc.get("span_texts") or []),
                doc_id=target_doc["id"],
                page=target_pg,
                item_id=it_copy["id"],
                regions=it_copy.get("regions") or ([it_copy["box"]] if it_copy.get("box") else []),
                source_anchor=anc,
            )
        else:
            it_copy["source_anchor"] = new_anc
            it_copy["status"] = "pending"  # 确认态由 item_confirm 单独核对决定
            it_copy.pop("human_verified", None)
            target_doc.setdefault("items", []).append(it_copy)
            restored_manual_added[op["item_id"]] = (target_doc, it_copy, False)
            _record_outcome(
                op,
                "kept",
                new_value=it_copy.get("text") or "",
                doc_id=target_doc["id"],
                page=target_pg,
                item_id=it_copy["id"],
                regions=it_copy.get("regions") or ([it_copy["box"]] if it_copy.get("box") else []),
                source_anchor=new_anc,
            )

    # 3) 摘录修订 / 置顶 / 标疑 / 人工核对
    for op in ops:
        ot = op["op_type"]
        if ot not in ("item_edit", "item_pin", "item_flag", "item_confirm"):
            continue
        if ot == "item_confirm" and op.get("for_manual_added"):
            hit = restored_manual_added.get(op["item_id"])
            if not hit:
                _record_outcome(op, "unmatched", reason="对应手录条目未找到，旧核对未沿用")
                continue
            tdoc, tit, was_inv = hit
            if was_inv:
                _record_outcome(
                    op,
                    "invalidated",
                    reason="手录框内底层原文已变化，已撤销旧人工核对",
                    new_value="已撤销核对，待重新核实",
                    doc_id=tdoc["id"],
                    page=tit["page"],
                    item_id=tit["id"],
                )
            else:
                tit["status"] = "confirmed"
                if op.get("verified"):
                    tit["verified"] = True
                if op.get("human_verified"):
                    tit["human_verified"] = copy.deepcopy(op["human_verified"])
                _record_outcome(
                    op,
                    "kept",
                    new_value="已核对原文",
                    doc_id=tdoc["id"],
                    page=tit["page"],
                    item_id=tit["id"],
                )
            continue

        anc = op.get("source_anchor") or {}
        st, match_data, reason = _match_and_check_anchor(c, sp_index, anc)
        if st == "unmatched":
            _record_outcome(op, "unmatched", reason=reason, source_anchor=anc)
            continue

        cand_doc, cand_pg, cand_it, new_anc = match_data
        cand_regs = list(cand_it.get("regions") or ([cand_it["box"]] if cand_it.get("box") else []))

        if st == "invalidated":
            cand_it["status"] = "pending"
            cand_it["recheck"] = True
            cand_it["verified"] = False
            cand_it.pop("human_verified", None)
            cand_it["reorg_notice"] = f"{op['op_label']}因{reason}已失效，请对照旧值与新值复核"
            _record_outcome(
                op,
                "invalidated",
                reason=reason,
                new_value=cand_it.get("text") or "",
                doc_id=cand_doc["id"],
                page=cand_pg,
                item_id=cand_it["id"],
                regions=cand_regs,
                source_anchor=anc,
            )
            continue

        # st == "kept": 原文与坐标/语义/语境未变且唯一命中，安全沿用人工决定
        if ot == "item_edit":
            if "origin_text" not in cand_it:
                cand_it["origin_text"] = op.get("origin_text") or cand_it.get("text", "")
            if "origin_title" not in cand_it:
                cand_it["origin_title"] = op.get("origin_title") or cand_it.get("title", "")
            cand_it["title"] = op.get("old_title") or cand_it.get("title", "")
            cand_it["text"] = op.get("old_value")
            if op.get("old_values"):
                cand_it["values"] = copy.deepcopy(op["old_values"])
            cand_it["edited"] = True
            cand_it["verify"] = ""
            cand_it["source_anchor"] = new_anc
            _record_outcome(
                op,
                "kept",
                new_value=cand_it["text"],
                doc_id=cand_doc["id"],
                page=cand_pg,
                item_id=cand_it["id"],
                regions=cand_regs,
                source_anchor=new_anc,
            )
        elif ot == "item_pin":
            cand_it["key"] = bool(op.get("old_key"))
            cand_it["pinned"] = True
            cand_it["source_anchor"] = new_anc
            _record_outcome(
                op,
                "kept",
                new_value="置顶重点" if cand_it["key"] else "移出重点",
                doc_id=cand_doc["id"],
                page=cand_pg,
                item_id=cand_it["id"],
                regions=cand_regs,
                source_anchor=new_anc,
            )
        elif ot == "item_flag":
            cand_it["status"] = "doubtful"
            cand_it["source_anchor"] = new_anc
            _record_outcome(
                op,
                "kept",
                new_value="标为待核实(留疑)",
                doc_id=cand_doc["id"],
                page=cand_pg,
                item_id=cand_it["id"],
                regions=cand_regs,
                source_anchor=new_anc,
            )
        elif ot == "item_confirm":
            if cand_it.get("status") != "doubtful" and not cand_it.get("recheck"):
                cand_it["status"] = "confirmed"
                cand_it["verify"] = ""
                if op.get("verified"):
                    cand_it["verified"] = True
                hv = copy.deepcopy(op.get("human_verified") or {})
                hv.setdefault("status", "source_verified")
                hv.setdefault("actor", "律师")
                hv["content_fp"] = new_anc["content_fp"]
                hv["source_anchor"] = new_anc
                cand_it["human_verified"] = hv
                cand_it["source_anchor"] = new_anc
                _record_outcome(
                    op,
                    "kept",
                    new_value="已核对原文",
                    doc_id=cand_doc["id"],
                    page=cand_pg,
                    item_id=cand_it["id"],
                    regions=cand_regs,
                    source_anchor=new_anc,
                )
            else:
                _record_outcome(
                    op,
                    "invalidated",
                    reason="条目当前处于待核实或复核态，旧确认未沿用",
                    new_value=cand_it.get("text") or "",
                    doc_id=cand_doc["id"],
                    page=cand_pg,
                    item_id=cand_it["id"],
                    regions=cand_regs,
                    source_anchor=anc,
                )

    # 4) 删除记录（支持带来源锚点的新版记录与仅存旧 ID 的历史记录）
    for op in ops:
        if op["op_type"] != "item_remove":
            continue
        if op.get("legacy_id_only"):
            d = docs_by_id.get(op["doc"])
            hits = [it for it in (d.get("items") or []) if it["id"] == op["item_id"]] if d else []
            if len(hits) == 1:
                cand_it = hits[0]
                anc_hit = reading.build_item_source_anchor(c, d, cand_it)
                to_remove_items.append(
                    (
                        d,
                        cand_it["id"],
                        dict(
                            id=cand_it["id"],
                            title=cand_it.get("title", ""),
                            text=cand_it.get("text", ""),
                            code=cand_it.get("code", ""),
                            field_kind=anc_hit["field_kind"],
                            source_anchor=anc_hit,
                            removed_at=reading.stamp(),
                        ),
                    )
                )
                _record_outcome(
                    op,
                    "kept",
                    new_value="已沿用删除",
                    doc_id=d["id"],
                    page=cand_it.get("page", 0),
                    item_id=cand_it["id"],
                    source_anchor=anc_hit,
                )
            else:
                _record_outcome(
                    op,
                    "unmatched",
                    reason="历史删除仅存旧编号且无法唯一还原，相关候选禁止自动进入正式稿，请人工核查",
                    new_value="未自动删除",
                )
            continue

        anc = op.get("source_anchor") or {}
        st, match_data, reason = _match_and_check_anchor(c, sp_index, anc)
        if st == "unmatched":
            # 保留旧删除锚点，并进入未匹配待核确保无静默丢失
            d = docs_by_id.get(op["doc"])
            if d and op.get("removed_record"):
                d.setdefault("removed_records", []).append(copy.deepcopy(op["removed_record"]))
            _record_outcome(op, "unmatched", reason=reason, source_anchor=anc)
        elif st == "invalidated":
            cand_doc, cand_pg, cand_it, _ = match_data
            cand_it["status"] = "pending"
            cand_it["recheck"] = True
            cand_it["reorg_notice"] = f"原删除记录因{reason}失效，未自动删除新条目，请复核"
            _record_outcome(
                op,
                "invalidated",
                reason=f"原删除位置{reason}，未自动删除新候选",
                new_value=cand_it.get("text") or "",
                doc_id=cand_doc["id"],
                page=cand_pg,
                item_id=cand_it["id"],
                regions=list(cand_it.get("regions") or ([cand_it["box"]] if cand_it.get("box") else [])),
                source_anchor=anc,
            )
        else:
            cand_doc, cand_pg, cand_it, new_anc = match_data
            rm_rec = copy.deepcopy(op.get("removed_record") or {})
            rm_rec["id"] = cand_it["id"]
            rm_rec["source_anchor"] = new_anc
            to_remove_items.append((cand_doc, cand_it["id"], rm_rec))
            _record_outcome(
                op,
                "kept",
                new_value="已沿用删除",
                doc_id=cand_doc["id"],
                page=cand_pg,
                item_id=cand_it["id"],
                regions=list(cand_it.get("regions") or ([cand_it["box"]] if cand_it.get("box") else [])),
                source_anchor=new_anc,
            )

    # 执行已确认沿用的删除
    for doc_obj, rm_id, rm_rec in to_remove_items:
        doc_obj["items"] = [x for x in (doc_obj.get("items") or []) if x["id"] != rm_id]
        doc_obj.setdefault("removed_records", []).append(rm_rec)
        if rm_rec.get("code") and rm_id not in (doc_obj.get("removed_items") or []):
            doc_obj.setdefault("removed_items", []).append(rm_id)

    # 重算每份材料的核对进度、留疑与未覆盖行提示
    for d in c.get("docs") or []:
        if d.get("ignored"):
            continue
        d["doubtful"] = any(x.get("status") == "doubtful" for x in (d.get("items") or []))
        d["checked"] = bool(d.get("items")) and all(
            x.get("status") == "confirmed" and not x.get("recheck") for x in (d.get("items") or [])
        )
        if d.get("profile"):
            d["uncovered_spans"] = evidence.coverage(d)

    # 严格逐条核算守恒检查（缺记录或重复计入时直接阻断发布，保留原卷）
    input_ids = [op["op_id"] for op in ops]
    kept_ids = [x["op_id"] for x in kept_entries]
    inv_ids = [x["op_id"] for x in invalidated_entries]
    unm_ids = [x["op_id"] for x in unmatched_entries]
    all_out = kept_ids + inv_ids + unm_ids
    accounting_ok = (
        len(all_out) == len(input_ids)
        and len(set(all_out)) == len(input_ids)
        and set(all_out) == set(input_ids)
    )
    if not accounting_ok:
        raise RuntimeError("人工成果核算守恒校验失败，已中止发布新副本并保留原卷")

    c["reorg_manual_review"] = review_queue

    categories = [by_type[k] for k in MANUAL_OP_ORDER if by_type[k]["input"] > 0]
    totals = dict(
        input=len(input_ids),
        kept=len(kept_ids),
        invalidated=len(inv_ids),
        unmatched=len(unm_ids),
    )
    return dict(
        accounting_ok=True,
        totals=totals,
        categories=categories,
        kept=kept_entries,
        invalidated=invalidated_entries,
        unmatched=unmatched_entries,
    )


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


def build_diff(before, after, meta, manual_report=None):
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

    doc_changes.sort(
        key=lambda ch: (
            ch["before_profile"] == ch["after_profile"],
            ch["before_title"] == ch["after_title"],
            -abs(ch["after_items"] - ch["before_items"]),
            ch["doc"],
        )
    )

    parts = []
    if manual_report and manual_report["totals"]["input"] > 0:
        mt = manual_report["totals"]
        m_bits = [f"沿用 {mt['kept']}"]
        if mt["invalidated"]:
            m_bits.append(f"失效待核 {mt['invalidated']}")
        if mt["unmatched"]:
            m_bits.append(f"未匹配 {mt['unmatched']}")
        parts.append(f"人工操作 {mt['input']} 项（{'，'.join(m_bits)}）")
    if profile_changed_count:
        parts.append(f"分类调整 {profile_changed_count} 份")
    if after["sms_docs"] != before["sms_docs"]:
        parts.append(f"短信识别 {before['sms_docs']}→{after['sms_docs']} 份")
    if after["conversations_count"]:
        parts.append(f"会话归组 {after['conversations_count']} 个")
    parts.append(f"聊天陈述 {before['chat_claims_total']}→{after['chat_claims_total']} 条（AI直通 {after['chat_claims_ai']} 条）")
    parts.append(f"核查项 {before['checks_total']}→{after['checks_total']} 条")
    parts.append(f"耗时 {meta['elapsed_sec']}s")

    out = dict(
        **meta,
        summary="，".join(parts),
        profile_changed_count=profile_changed_count,
        doc_changes_total=len(doc_changes),
        metrics=metrics,
        doc_changes=doc_changes[:40],
        conversations_after=after["conversations"],
        ai_direct_claims=after["chat_claims_ai"],
    )
    if manual_report is not None:
        out["manual_report"] = manual_report
    return out


def _reset_doc_for_reorg(c, d):
    """仅清空机器可重建字段；绝不抹除原件索引、页序、OCR修订原值、笔记标注与忽略状态。"""
    if d.get("ignored"):
        return
    for s in d.get("spans", []):
        s.pop("bubble", None)
    d["profile"] = None
    d["profiles"] = {}
    d["conversation"] = None
    d["items"] = []
    d["removed_items"] = []
    d["removed_records"] = []
    d["warnings"] = []
    d["uncovered_spans"] = []
    d["blocks"] = []
    d["manual"] = False
    d["manual_fields"] = {}
    d.pop("auto_title_suggestion", None)
    d["reader"] = ""
    d["checked"] = False
    d["doubtful"] = False
    stem = Path(d.get("filename", "")).stem
    if stem:
        d["title"] = stem
    d["category"] = reading.group(d["title"] + d.get("kind", ""))


def reorganize_case(
    root,
    cid,
    *,
    use_ai=True,
    model_dir=None,
    label="",
    dry_run=False,
    progress_cb=None,
    frozen_snapshot=None,
    abort_check=None,
):
    """用最新识别与整理管线对指定案卷执行全量重新整理，生成独立副本与改前后对比。

    绝不修改原案目录 root/cid；快速整理与完整 AI 整理共用同一套人工操作保护与核算机制。
    """
    def _rep(pct, stage):
        if progress_cb:
            progress_cb(pct, stage)

    root = Path(root)
    snap = frozen_snapshot if frozen_snapshot is not None else capture_reorg_snapshot(root, cid)
    src_case = copy.deepcopy(snap["src_case"])
    before_snap = snapshot_case(src_case)
    src_name = reading.name(src_case)
    src_ver = int(snap["source_version"])
    frozen_sidecars = snap["sidecars"]
    frozen_sidecar_hashes = snap["sidecar_hashes"]

    # 0) 在重置任何机器字段前，完整提取人工成果账本
    manual_ledger = _extract_manual_ledger(src_case)

    c = copy.deepcopy(src_case)
    new_id = uuid.uuid4().hex
    now = datetime.now()
    base_name = _base_case_name(src_name)
    tag = f"（{label}）" if label else ""
    c["reprocessed_from"] = dict(
        id=cid,
        version=src_ver,
        name=src_name,
        sidecar_hashes=dict(frozen_sidecar_hashes),
        captured_at=snap.get("captured_at") or now.isoformat(timespec="seconds"),
    )
    c.update(
        id=new_id,
        name=f"{base_name} · 重新整理{tag} {now.strftime('%Y%m%d %H:%M')}",
        created=now.strftime("%m-%d %H:%M"),
        version=1,
        exports={},
    )
    c["chat_claims"] = []
    c["reorg_manual_review"] = []
    # 保留既有 custom_groups 顺序（不再清空）
    c["custom_groups"] = list(manual_ledger.get("custom_groups") or [])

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

        if abort_check and abort_check():
            raise ValueError("原案已删除，重新整理已中止")

        active_docs = [d for d in c["docs"] if not d.get("ignored")]
        for d in active_docs:
            _reset_doc_for_reorg(c, d)

        # 1) 全量重新检测版面并刷新结构化事实（仅针对未忽略的有效材料）
        _rep(28, "正在重新识别版面与结构化提取…")
        t_ev = time.monotonic()
        evidence.prepare(c, active_docs, stage)
        ev_sec = round(time.monotonic() - t_ev, 2)

        # 2) 非版面通用文书（合同/通知/证书等）用最新段落聚合重建候选事实 + 多页逐页分型与表格备注
        _rep(48, "正在执行通用段落聚合与多页分型…")
        t_cand = time.monotonic()
        for d in active_docs:
            if not d.get("profile"):
                d["items"] = reading.candidates(c, d)
                cross_audit.enrich_multipage_doc(d)
                d["warnings"] = reading.warnings(d)
                d["uncovered_spans"] = evidence.coverage(d)
        cross_audit.detect_photo_contract_groups(c)
        cand_sec = round(time.monotonic() - t_cand, 2)

        # 3) 全量智能/规则选重点与命名分类（仅针对有效材料）
        _rep(64, "正在本地 AI 选重点…" if effective_ai else "正在按规则选重点…")
        t_rank = time.monotonic()
        reading.rank(c, active_docs, ai=effective_ai, model_dir=model_dir)
        rank_sec = round(time.monotonic() - t_rank, 2)

        # 4) Stage-1 确定性结构化待核线索 + Stage-2 会话级聊天梳理 + 安全反标单图重点（已忽略材料绝不回流）
        _rep(76, "正在梳理聊天会话与跨材料核查线索…")
        t_chat = time.monotonic()
        cues = cross_audit.build_structured_cues(c, use_ai=False)
        if any(chat_summary._doc_has_chat_page(d) for d in active_docs):
            c["chat_claims"] = chat_summary.summarize(c, use_ai=effective_ai, model_dir=model_dir, cues=cues)
            chat_summary.sync_chat_keys(c)
        chat_sec = round(time.monotonic() - t_chat, 2)

        # 5) 人工成果回贴、差异分流与 100% 核算守恒校验（快速与完整 AI 共用）
        _rep(86, "正在校验并恢复人工整理成果…")
        manual_report = _reconcile_manual_ledger(c, manual_ledger)

        # 6) 若原案已有模式 A 全案事实表，按最新 spans/items 重绑坐标并重算裁决与反证状态
        _rep(92, "正在继承律师裁决并生成改前对比…")
        if isinstance(c.get("case_facts"), dict) and c["case_facts"].get("facts"):
            case_facts.rebind_case_facts(c)
        decisions.reconcile(c)

        if abort_check and abort_check():
            raise ValueError("原案已删除，重新整理已中止")

        # 7) 检查运行期间原案及侧车是否发生变化（仅报告并保留两版，绝不自动切换或合并）
        live_status = inspect_source_live_status(root, cid, src_ver, frozen_sidecar_hashes)
        elapsed = round(time.monotonic() - t0, 2)
        after_snap = snapshot_case(c)
        diff = build_diff(
            before_snap,
            after_snap,
            meta=dict(
                source_id=cid,
                source_name=src_name,
                source_version=src_ver,
                source_version_at_finish=live_status["current_version"],
                source_sidecars_changed=live_status["sidecars_changed"],
                source_changed_sidecars=live_status["changed_sidecars"],
                source_changed_during_run=live_status["changed"],
                version_notice=live_status["notice"],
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
            manual_report=manual_report,
        )
        c["reorg_diff"] = diff

        if not dry_run:
            # 写入提交时刻冻结的侧车字节（绝不把运行期间刚改的新侧车混配到旧正文副本！）
            for sc_name, sc_bytes in frozen_sidecars.items():
                (stage / sc_name).write_bytes(sc_bytes)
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
    ]
    if diff.get("version_notice"):
        lines.append(f"- 版本提示：{diff['version_notice']}")
    mr = diff.get("manual_report") or {}
    if mr.get("categories"):
        mt = mr["totals"]
        lines.extend(
            [
                "",
                f"#### 人工整理成果保护核算（共 {mt['input']} 项：沿用 {mt['kept']} / 失效待核 {mt['invalidated']} / 未匹配 {mt['unmatched']}）",
                "| 人工操作类型 | 输入 | 沿用 | 失效待核 | 未匹配 |",
                "| :--- | ---: | ---: | ---: | ---: |",
            ]
        )
        for cat in mr["categories"]:
            lines.append(f"| {cat['label']} | {cat['input']} | {cat['kept']} | {cat['invalidated']} | {cat['unmatched']} |")
    lines.extend(
        [
            "",
            "| 指标 | 改前 | 改后 | 变化 |",
            "| :--- | ---: | ---: | ---: |",
        ]
    )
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
