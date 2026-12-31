"""全系统材料物理锚点与视图投影中枢。

核心架构原则（物理源页不可变 × 卷宗视图动态投影）：
1. 任何跨材料引用（target）以不可变物理源页 `src = [source_id, source_page]`（0-based）与 `sids` / `item` 为锚；
2. 逻辑材料编号（`E01` / `doc["id"]`）与逻辑页码仅作为当前组织视图的投影，绝不再作为展示标识或审计指纹依据；
3. 严格区分「导航定位状态」（active / ignored / missing / ambiguous）与「证据/核验有效性」，绝不在失配时静默回退到第 1 页。
"""

import re
from collections import Counter


def page_src_ref(doc, page):
    """读取文档指定逻辑页（0-based）对应的不可变物理源页 [source_id, source_page]。"""
    if not isinstance(doc, dict):
        return None
    try:
        pg = int(page or 0)
    except (TypeError, ValueError):
        return None
    refs = doc.get("refs") or []
    if 0 <= pg < len(refs):
        r = refs[pg]
        if isinstance(r, (list, tuple)) and len(r) >= 2 and r[0]:
            try:
                return [str(r[0]), int(r[1])]
            except (TypeError, ValueError):
                return None
    return None


def _norm_title_key(title):
    return re.sub(r"\s+", " ", str(title or "").strip()).lower()


def _strip_doc_code_suffix(title, doc_id=""):
    s = str(title or "").strip()
    if doc_id:
        s = re.sub(rf"\s*[·•]\s*{re.escape(str(doc_id))}\b", "", s).strip()
    return s


class CaseRefIndex:
    """单次构建的全卷物理页、span、item 与同名消歧索引。"""

    def __init__(self, case):
        self.case = case or {}
        docs = self.case.get("docs") or []
        self.docs = docs
        self.docs_by_id = {}
        self.sid_to_loc = {}
        self.item_to_loc = {}
        self.src_to_locs = {}
        self._internal_labels = {}
        self._client_labels = {}

        for d in docs:
            if not isinstance(d, dict) or not d.get("id"):
                continue
            did = str(d["id"])
            self.docs_by_id[did] = d
            for pg, r in enumerate(d.get("refs") or []):
                if isinstance(r, (list, tuple)) and len(r) >= 2 and r[0]:
                    try:
                        key = (str(r[0]), int(r[1]))
                    except (TypeError, ValueError):
                        continue
                    self.src_to_locs.setdefault(key, []).append((d, pg))
            for sp in d.get("spans") or []:
                if isinstance(sp, dict) and sp.get("id"):
                    self.sid_to_loc[str(sp["id"])] = (d, int(sp.get("page") or 0), sp)
            for it in d.get("items") or []:
                if isinstance(it, dict) and it.get("id"):
                    self.item_to_loc[str(it["id"])] = (d, int(it.get("page") or 0), it)

        self._build_disambiguated_labels()

    def _build_disambiguated_labels(self):
        # 仅在同卷有效（及整体）材料出现完全同名时附加人类可读消歧后缀，绝不默认暴露 E\d+
        active = [d for d in self.docs if isinstance(d, dict) and d.get("id") and not d.get("ignored")]
        groups = {}
        for d in active:
            raw_t = str(d.get("title") or "").strip() or "未命名材料"
            groups.setdefault(_norm_title_key(raw_t), []).append(d)

        for _, grp in groups.items():
            if len(grp) == 1:
                d = grp[0]
                t = str(d.get("title") or "").strip() or "未命名材料"
                self._internal_labels[d["id"]] = t
                self._client_labels[d["id"]] = t
                continue

            # 多份同名材料：优先按页数消歧，其次按日期/文件名（仅内部），最终按稳定顺序“第1份/第2份”兜底
            pages_list = [int(d.get("pages") or len(d.get("refs") or []) or 1) for d in grp]
            distinct_pages = len(set(pages_list)) == len(grp)
            dates_list = [str(d.get("date") or "").strip() for d in grp]
            distinct_dates = all(dates_list) and len(set(dates_list)) == len(grp)
            stems_list = [
                re.sub(r"\.[A-Za-z0-9]{2,5}$", "", str(d.get("filename") or "").strip())[:18]
                for d in grp
            ]
            distinct_stems = all(stems_list) and len(set(stems_list)) == len(grp)

            for idx, d in enumerate(grp, 1):
                base = str(d.get("title") or "").strip() or "未命名材料"
                if distinct_dates:
                    suffix_int = dates_list[idx - 1]
                    suffix_cli = dates_list[idx - 1]
                elif distinct_pages:
                    suffix_int = f"{pages_list[idx - 1]}页"
                    suffix_cli = f"{pages_list[idx - 1]}页"
                else:
                    suffix_cli = f"第{idx}份"
                    suffix_int = stems_list[idx - 1] if distinct_stems and stems_list[idx - 1] != base else f"第{idx}份"
                self._internal_labels[d["id"]] = f"{base}（{suffix_int}）"
                self._client_labels[d["id"]] = f"{base}（{suffix_cli}）"

        # 已忽略材料也兜底生成可读名
        for d in self.docs:
            if not isinstance(d, dict) or not d.get("id"):
                continue
            did = d["id"]
            if did not in self._internal_labels:
                t = str(d.get("title") or "").strip() or "已忽略材料"
                self._internal_labels[did] = t
                self._client_labels[did] = t

    def doc_label(self, doc_or_id, *, client_safe=False, book=False):
        did = doc_or_id.get("id") if isinstance(doc_or_id, dict) else str(doc_or_id or "").strip()
        if client_safe:
            label = self._client_labels.get(did)
        else:
            label = self._internal_labels.get(did)
        if not label:
            if isinstance(doc_or_id, dict):
                label = str(doc_or_id.get("title") or "").strip() or "相关材料"
            else:
                label = "相关材料"
        if book:
            return label if label.startswith("《") else f"《{label}》"
        return label


def build_index(case):
    return CaseRefIndex(case)


def doc_display_label(case_or_idx, doc_or_id, *, page=None, client_safe=False, book=False):
    idx = case_or_idx if isinstance(case_or_idx, CaseRefIndex) else CaseRefIndex(case_or_idx)
    base = idx.doc_label(doc_or_id, client_safe=client_safe, book=book)
    if page is not None:
        try:
            pg_i = int(page)
        except (TypeError, ValueError):
            return base
        return f"{base}第{pg_i + 1}页" if book else f"{base} · 第{pg_i + 1}页"
    return base


def make_target(
    case_or_idx,
    doc,
    *,
    page=0,
    item=None,
    sids=None,
    regions=None,
    role="",
    snippet="",
    precision=None,
    label="",
):
    """构造带不可变物理源页坐标（src）与展示元数据的标准导航目标。"""
    idx = case_or_idx if isinstance(case_or_idx, CaseRefIndex) else CaseRefIndex(case_or_idx)
    if not isinstance(doc, dict) or not doc.get("id"):
        return None
    pg = int(page or 0)
    if item is not None and isinstance(item, dict):
        pg = int(item.get("page") if item.get("page") is not None else pg)
        item_id = str(item.get("id") or "")
        eff_sids = list(sids) if sids is not None else list(item.get("sids") or ([item["sid"]] if item.get("sid") else []))
        eff_regs = list(regions) if regions is not None else list(item.get("regions") or ([item["box"]] if item.get("box") else []))
        eff_prec = precision or ("item" if item_id else ("span" if eff_sids else "page"))
    else:
        item_id = str(item or "")
        eff_sids = list(sids or [])
        eff_regs = list(regions or [])
        eff_prec = precision or ("item" if item_id else ("span" if eff_sids else "page"))

    src = page_src_ref(doc, pg)
    title = str(label or "").strip() or idx.doc_label(doc)
    out = dict(
        doc=doc["id"],
        page=pg,
        title=title,
        item=item_id,
        sids=[str(x) for x in eff_sids if x],
        regions=[list(b) for b in eff_regs if isinstance(b, (list, tuple)) and len(b) == 4],
        precision=eff_prec,
    )
    if src:
        out["src"] = src
    if role:
        out["role"] = str(role)
    if snippet:
        out["snippet"] = str(snippet)
    return out


def resolve_target(case_or_idx, target):
    """按严格优先级将任意历史/实时 target 投影到当前最新视图坐标与状态，绝不静默误跳。"""
    idx = case_or_idx if isinstance(case_or_idx, CaseRefIndex) else CaseRefIndex(case_or_idx)
    if not isinstance(target, dict):
        return None
    out = dict(target)
    sids = [str(x) for x in (target.get("sids") or ([target["sid"]] if target.get("sid") else [])) if x]
    item_id = str(target.get("item") or "").strip()
    raw_src = target.get("src")
    src_key = None
    if isinstance(raw_src, (list, tuple)) and len(raw_src) >= 2 and raw_src[0]:
        try:
            src_key = (str(raw_src[0]), int(raw_src[1]))
        except (TypeError, ValueError):
            src_key = None

    resolved_doc = None
    resolved_pg = None
    resolved_item = item_id
    resolved_regs = list(target.get("regions") or [])
    precision = str(target.get("precision") or "")
    status = "missing"

    # 1) 优先按 sids 定位（要求所有命中的 sid 位于同一文档同一页，跨页则标记 ambiguous）
    if sids:
        hits = [idx.sid_to_loc[sid] for sid in sids if sid in idx.sid_to_loc]
        if hits:
            loc_set = {(d["id"], pg) for d, pg, _ in hits}
            if len(loc_set) == 1:
                resolved_doc, resolved_pg, _ = hits[0]
                live_regs = [list(sp["box"]) for _, _, sp in hits if isinstance(sp.get("box"), (list, tuple)) and len(sp["box"]) == 4]
                if live_regs:
                    resolved_regs = live_regs
                if resolved_item and resolved_item in idx.item_to_loc:
                    it_d, it_pg, _ = idx.item_to_loc[resolved_item]
                    if it_d["id"] != resolved_doc["id"] or it_pg != resolved_pg:
                        resolved_item = ""
                elif resolved_item:
                    resolved_item = ""
                precision = "item" if resolved_item else "span"
                status = "ignored" if resolved_doc.get("ignored") else "active"
            else:
                resolved_doc, resolved_pg, _ = hits[0]
                status = "ambiguous"
                precision = "page"

    # 2) 其次按 item_id 定位
    if status == "missing" and item_id and item_id in idx.item_to_loc:
        resolved_doc, resolved_pg, it_obj = idx.item_to_loc[item_id]
        it_sids = list(it_obj.get("sids") or ([it_obj["sid"]] if it_obj.get("sid") else []))
        it_regs = list(it_obj.get("regions") or ([it_obj["box"]] if it_obj.get("box") else []))
        if it_sids:
            sids = it_sids
        if it_regs:
            resolved_regs = [list(b) for b in it_regs if isinstance(b, (list, tuple)) and len(b) == 4]
        precision = "item"
        status = "ignored" if resolved_doc.get("ignored") else "active"

    # 3) 其次按不可变物理源页 src = [src_id, src_pg] 定位
    if status == "missing" and src_key and src_key in idx.src_to_locs:
        locs = idx.src_to_locs[src_key]
        if len(locs) == 1:
            resolved_doc, resolved_pg = locs[0]
            resolved_item = ""
            precision = precision or "page"
            status = "ignored" if resolved_doc.get("ignored") else "active"
        elif len(locs) > 1:
            resolved_doc, resolved_pg = locs[0]
            resolved_item = ""
            precision = "page"
            status = "ambiguous"

    # 4) 最后才按旧逻辑坐标 (doc, page) 定位（必须严格校验页码合法，绝不静默夹断到第 1 页）
    if status == "missing":
        raw_did = str(target.get("doc") or "").strip()
        d_obj = idx.docs_by_id.get(raw_did)
        if d_obj:
            try:
                pg_i = int(target.get("page") or 0)
            except (TypeError, ValueError):
                pg_i = -1
            page_cnt = int(d_obj.get("pages") or len(d_obj.get("refs") or []) or 1)
            if 0 <= pg_i < page_cnt:
                resolved_doc = d_obj
                resolved_pg = pg_i
                if resolved_item and not any(x.get("id") == resolved_item and int(x.get("page") or 0) == pg_i for x in (d_obj.get("items") or [])):
                    resolved_item = ""
                precision = precision or ("item" if resolved_item else ("span" if sids else "page"))
                status = "ignored" if d_obj.get("ignored") else "active"

    if resolved_doc is not None and resolved_pg is not None:
        live_src = page_src_ref(resolved_doc, resolved_pg)
        out["doc"] = resolved_doc["id"]
        out["page"] = resolved_pg
        out["title"] = idx.doc_label(resolved_doc)
        out["item"] = resolved_item
        out["sids"] = sids
        out["regions"] = resolved_regs
        out["precision"] = precision or "page"
        out["status"] = status
        if live_src:
            out["src"] = live_src
    else:
        out["status"] = "missing"
        out["precision"] = precision or "page"
        raw_t = str(target.get("title") or "").strip()
        if not raw_t or re.fullmatch(r"E\d+", raw_t):
            out["title"] = "原件已变动或移除"
    return out


def project_targets(case_or_idx, targets):
    """批量投影并按精确键去重（区分同页无 item 但不同 sid/role 的目标）。"""
    idx = case_or_idx if isinstance(case_or_idx, CaseRefIndex) else CaseRefIndex(case_or_idx)
    out = []
    seen = set()
    for tg in targets or []:
        res = resolve_target(idx, tg)
        if not res:
            continue
        sig = (
            res.get("doc") or "",
            int(res.get("page") or 0),
            res.get("item") or "",
            tuple(res.get("sids") or ()),
            res.get("role") or "",
            res.get("status") or "",
        )
        if sig in seen:
            continue
        seen.add(sig)
        out.append(res)
    return out


def stamp_targets_src(case_or_idx, targets):
    """在持久化前为 targets 补齐不可变物理源页 src（不改写已有的合法 src）。"""
    idx = case_or_idx if isinstance(case_or_idx, CaseRefIndex) else CaseRefIndex(case_or_idx)
    out = []
    for tg in targets or []:
        if not isinstance(tg, dict):
            continue
        nt = dict(tg)
        if not nt.get("src"):
            d_obj = idx.docs_by_id.get(str(nt.get("doc") or ""))
            src = page_src_ref(d_obj, nt.get("page", 0)) if d_obj else None
            if src:
                nt["src"] = src
        out.append(nt)
    return out


def rebind_persisted_refs(case, *, merged_id_map=None):
    """拆并/重组/改名后同步重绑持久化在 case.json 中的补证目标与关联材料引用。"""
    idx = CaseRefIndex(case)
    # 1) custom_gaps[].targets：仅对能明确解析的目标更新视图坐标，保留物理 src
    for cg in case.get("custom_gaps") or []:
        if not isinstance(cg, dict) or not isinstance(cg.get("targets"), list):
            continue
        new_tgs = []
        for tg in cg["targets"]:
            res = resolve_target(idx, tg)
            if res:
                new_tgs.append(res)
        cg["targets"] = new_tgs

    # 2) gap_checks[].linked_docs：合并材料后将旧 doc_id 迁移到目标 doc_id 并去重
    if merged_id_map:
        gap_checks = case.get("gap_checks")
        if isinstance(gap_checks, dict):
            for st in gap_checks.values():
                if not isinstance(st, dict) or not isinstance(st.get("linked_docs"), list):
                    continue
                remapped = []
                for did in st["linked_docs"]:
                    nd = merged_id_map.get(did, did)
                    if nd in idx.docs_by_id and nd not in remapped:
                        remapped.append(nd)
                st["linked_docs"] = remapped

    # 3) reorg_manual_review：若仍未处理，尝试按 source_anchor 刷新展示用 doc/doc_title/page（保留原始 source_anchor）
    for rev in case.get("reorg_manual_review") or []:
        if not isinstance(rev, dict) or rev.get("resolved"):
            continue
        anc = rev.get("source_anchor") if isinstance(rev.get("source_anchor"), dict) else {}
        probe = dict(
            doc=rev.get("doc") or "",
            page=rev.get("page", 0),
            item=rev.get("item_id") or "",
            sids=list(anc.get("sids") or []),
            src=[anc["source_instance"], anc["source_page"]]
            if anc.get("source_instance") and anc.get("source_page") is not None
            else None,
            title=rev.get("doc_title") or "",
        )
        res = resolve_target(idx, probe)
        if res and res.get("status") in ("active", "ignored"):
            rev["doc"] = res["doc"]
            rev["page"] = res["page"]
            rev["doc_title"] = res["title"]
            if res.get("item"):
                rev["item_id"] = res["item"]
        elif res:
            rev["anchor_status"] = res.get("status", "missing")
