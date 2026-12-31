"""P0 回归测试：人工整理成果保护 + 并发版本快照 + 「已定位 / 已核对原文 / 律师采信」语义统一。

严格在 TemporaryDirectory 隔离目录中使用合成测试夹具运行，绝不触碰真实案卷。
"""

import sys as _sys
from pathlib import Path as _Path

_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
import hashlib
import json
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

import app
from folio.ai import runner as ai_runner
from folio.classic import pack as pack_mod
from folio.deliverables import drafts
from folio.facts import case_facts, decisions
from folio.reading import reading, reorganize
from folio.trust import coverage, ledger, snapshot


def _make_blank_png(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (200, 400), (255, 255, 255)).save(path)


def _seed_rich_reorg_case(root, cid):
    """构造含通用文书、同文两页、同一原件重复导入、短信/聊天与忽略候选的合成测试卷。"""
    cdir = root / cid
    src_bytes_same = b"%PDF-1.4 synthetic-duplicate-source"
    same_sha = hashlib.sha256(src_bytes_same).hexdigest()
    src_bytes_chat = b"PNG-synthetic-chat"
    chat_sha = hashlib.sha256(src_bytes_chat).hexdigest()

    for sid, content in [("E01", src_bytes_same), ("E02", src_bytes_same), ("E03", chat_sha.encode()), ("E04", b"src-e04")]:
        sdir = cdir / sid
        sdir.mkdir(parents=True, exist_ok=True)
        _make_blank_png(sdir / "0.png")
        if sid == "E01":
            _make_blank_png(sdir / "1.png")
            (sdir / "source.pdf").write_bytes(content)
        elif sid == "E02":
            (sdir / "source.pdf").write_bytes(content)
        elif sid == "E03":
            (sdir / "source.png").write_bytes(src_bytes_chat)
        else:
            (sdir / "source.pdf").write_bytes(content)

    e04_sha = hashlib.sha256(b"src-e04").hexdigest()

    case = dict(
        id=cid,
        name="P0合成测试卷",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="合成测试人工成果保护与核对状态",
        created="12-31 09:00",
        version=1,
        exports={},
        custom_groups=[],
        sources=[
            dict(id="E01", filename="合同文本A.pdf", pages=2, sha=same_sha),
            dict(id="E02", filename="合同文本A_重复导入.pdf", pages=1, sha=same_sha),
            dict(id="E03", filename="短信通知.PNG", pages=1, sha=chat_sha),
            dict(id="E04", filename="背景说明.pdf", pages=1, sha=e04_sha),
        ],
        docs=[
            # E01: 两页完全相同原文的通用文书，测试同文两页绝不串页
            dict(
                id="E01",
                title="合同文本A",
                filename="合同文本A.pdf",
                kind="其他",
                category="其他材料",
                pages=2,
                profile=None,
                profiles={},
                refs=[["E01", 0], ["E01", 1]],
                spans=[
                    dict(id="E01-S1", page=0, box=[0.10, 0.12, 0.72, 0.03], text="合同总价：人民币10000元", score=1.0),
                    dict(id="E01-S2", page=0, box=[0.10, 0.22, 0.72, 0.03], text="交付日期：2025年5月10日", score=1.0),
                    dict(id="E01-S3", page=0, box=[0.10, 0.32, 0.72, 0.03], text="补充说明：双方签章确认", score=1.0),
                    dict(id="E01-S4", page=1, box=[0.10, 0.12, 0.72, 0.03], text="合同总价：人民币10000元", score=1.0),
                    dict(id="E01-S5", page=1, box=[0.10, 0.22, 0.72, 0.03], text="交付日期：2025年5月10日", score=1.0),
                ],
                text=[
                    "合同总价：人民币10000元\n交付日期：2025年5月10日\n补充说明：双方签章确认",
                    "合同总价：人民币10000元\n交付日期：2025年5月10日",
                ],
                warnings=[],
                marks=[dict(id="MK1", page=0, type="note", text="保留批注", quote="合同总价", box=[0.10, 0.12, 0.2, 0.03])],
                ocr_ok=[],
                checked=False,
                doubtful=False,
                page_records=[
                    {"page": 0, "status": "parsed", "reason": "", "span_count": 3},
                    {"page": 1, "status": "parsed", "reason": "", "span_count": 2},
                ],
            ),
            # E02: 与 E01 相同 SHA 且第0页原文相同，但属于独立 source_instance="E02"
            dict(
                id="E02",
                title="合同文本A_重复导入",
                filename="合同文本A_重复导入.pdf",
                kind="其他",
                category="其他材料",
                pages=1,
                profile=None,
                profiles={},
                refs=[["E02", 0]],
                spans=[
                    dict(id="E02-S1", page=0, box=[0.10, 0.12, 0.72, 0.03], text="合同总价：人民币10000元", score=1.0),
                    dict(id="E02-S2", page=0, box=[0.10, 0.22, 0.72, 0.03], text="交付日期：2025年5月10日", score=1.0),
                ],
                text=["合同总价：人民币10000元\n交付日期：2025年5月10日"],
                warnings=[],
                marks=[],
                ocr_ok=[],
                checked=False,
                doubtful=False,
                page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 2}],
            ),
            # E03: 短信截图（版面材料）
            dict(
                id="E03",
                title="短信通知",
                filename="短信通知.PNG",
                kind="其他",
                category="其他材料",
                pages=1,
                profile=None,
                profiles={},
                refs=[["E03", 0]],
                spans=[
                    dict(id="T1", box=[0.05, 0.008, 0.16, 0.016], page=0, text="中国电信", score=1.0),
                    dict(id="T2", box=[0.78, 0.008, 0.16, 0.016], page=0, text="上午8:49", score=1.0),
                    dict(id="T3", box=[0.26, 0.120, 0.48, 0.022], page=0, text="106851234567890", score=1.0),
                    dict(id="T4", box=[0.46, 0.170, 0.08, 0.018], page=0, text="短信", score=1.0),
                    dict(id="T5", box=[0.30, 0.192, 0.40, 0.018], page=0, text="5月17日周五 上午9:54", score=1.0),
                    dict(id="T6", box=[0.08, 0.240, 0.62, 0.022], page=0, text="【系统通知】您好，您提交的备案申请暂不受理，请补正材料。", score=1.0),
                ],
                text=["中国电信\n上午8:49\n106851234567890\n短信\n5月17日周五 上午9:54\n【系统通知】您好，您提交的备案申请暂不受理，请补正材料。"],
                warnings=[],
                marks=[],
                ocr_ok=[],
                checked=False,
                doubtful=False,
                page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 6}],
            ),
            # E04: 将被人工忽略的背景材料
            dict(
                id="E04",
                title="背景说明",
                filename="背景说明.pdf",
                kind="其他",
                category="其他材料",
                pages=1,
                profile=None,
                profiles={},
                refs=[["E04", 0]],
                spans=[
                    dict(id="E04-S1", page=0, box=[0.10, 0.15, 0.72, 0.03], text="2025年5月17日收到10000元备注说明", score=1.0),
                ],
                text=["2025年5月17日收到10000元备注说明"],
                warnings=[],
                marks=[],
                ocr_ok=[],
                checked=False,
                doubtful=False,
                page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 1}],
            ),
        ],
        records=[],
        confirmations=[],
        chat_claims=[],
    )
    (cdir / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
    return cdir / "case.json"


def _apply_and_save(root, c, body):
    pack = pack_mod.load(c.get("pack") or pack_mod.DEFAULT)
    reading.apply(c, body, pack, lambda x: x)
    c["version"] = int(c.get("version") or 1) + 1
    (root / c["id"] / "case.json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")


def test_p0_manual_preservation_fast_and_ai_and_consecutive():
    """1. 快速重整与完整 AI 重整共用人工保护；连续重整两次零丢失、零误匹配、零忽略回流、核算守恒。"""
    cid = "1" * 32
    with TemporaryDirectory() as td:
        root = Path(td)
        _seed_rich_reorg_case(root, cid)
        # 首次整理进入稳态
        c1, _ = reorganize.reorganize_case(root, cid, use_ai=False)
        cid1 = c1["id"]

        # 在副本 c1 上施加完整人工操作集合
        # a) 自定义分组顺序
        _apply_and_save(root, c1, dict(op="group_op", action="create", name="核心合同组"))
        _apply_and_save(root, c1, dict(op="group_op", action="create", name="辅助沟通组"))
        # b) E01 改名 + 改分类
        _apply_and_save(root, c1, dict(op="meta", doc="E01", title="人工定名-主合同", category="核心合同组"))
        # c) E03 仅改名，不改分类（验证只改名不锁死分类）
        e03_orig_cat = next(d for d in c1["docs"] if d["id"] == "E03")["category"]
        _apply_and_save(root, c1, dict(op="meta", doc="E03", title="人工短信名", category=e03_orig_cat))
        # d) E04 忽略
        _apply_and_save(root, c1, dict(op="ignore", doc="E04", ignored=True, reason="纯背景材料"))

        e01 = next(d for d in c1["docs"] if d["id"] == "E01")
        p0_items = [it for it in e01["items"] if it["page"] == 0]
        assert len(p0_items) >= 3
        it_edit = p0_items[0]
        it_pin = p0_items[1]
        it_rm = p0_items[2]

        # e) E01 第0页：人工修订第1条、置顶切换第2条、删除第3条、手工无OCR框新增1条、确认第1条
        _apply_and_save(root, c1, dict(op="edit", doc="E01", id=it_edit["id"], title="合同价款(人工)", text="合同价款为10000元(律师核改)"))
        _apply_and_save(root, c1, dict(op="pin", doc="E01", id=it_pin["id"]))
        pin_expected = next(x for x in e01["items"] if x["id"] == it_pin["id"])["key"]
        _apply_and_save(root, c1, dict(op="remove", doc="E01", id=it_rm["id"]))
        _apply_and_save(
            root,
            c1,
            dict(op="add", doc="E01", page=0, box=[0.60, 0.70, 0.30, 0.08], title="手录签章备注", text="右下角见双方骑缝章"),
        )
        _apply_and_save(root, c1, dict(op="confirm", doc="E01", page=0, ids=[it_edit["id"]]))

        # f) E03 版面材料（短信）修订消息
        e03 = next(d for d in c1["docs"] if d["id"] == "E03")
        sms_it = e03["items"][0]
        _apply_and_save(root, c1, dict(op="edit", doc="E03", id=sms_it["id"], title="系统短信(人工)", text="备案申请需补正(人工改写)"))

        src_bytes = (root / cid1 / "case.json").read_bytes()
        src_sha = hashlib.sha256(src_bytes).hexdigest()

        # 路径1：快速规则重整
        c2, diff2 = reorganize.reorganize_case(root, cid1, use_ai=False)
        assert hashlib.sha256((root / cid1 / "case.json").read_bytes()).hexdigest() == src_sha, "原案字节不得变化"

        # 校验核算守恒
        mr = diff2.get("manual_report")
        assert isinstance(mr, dict), "必须产出 manual_report"
        assert mr["accounting_ok"] is True
        assert mr["totals"]["input"] == mr["totals"]["kept"] + mr["totals"]["invalidated"] + mr["totals"]["unmatched"]
        assert mr["totals"]["invalidated"] == 0 and mr["totals"]["unmatched"] == 0, mr

        # 校验全部人工成果保留
        assert c2["custom_groups"] == ["核心合同组", "辅助沟通组"]
        e01_2 = next(d for d in c2["docs"] if d["id"] == "E01")
        e02_2 = next(d for d in c2["docs"] if d["id"] == "E02")
        e03_2 = next(d for d in c2["docs"] if d["id"] == "E03")
        e04_2 = next(d for d in c2["docs"] if d["id"] == "E04")

        assert e01_2["title"] == "人工定名-主合同" and e01_2["category"] == "核心合同组"
        assert e03_2["title"] == "人工短信名"
        assert e04_2["ignored"] is True and e04_2["ignored_reason"] == "纯背景材料"
        # 忽略件绝不回流到聊天陈述或对外证据目录
        assert all(
            a.get("doc") != "E04"
            for cl in c2.get("chat_claims", [])
            for a in (cl.get("anchors") or [])
        )
        ext_snap2 = snapshot.resolve_case_snapshot(c2, audience="external", case_dir=root / c2["id"])
        assert all("E04" not in r["docs"] for r in ext_snap2["evidence"]["rows"])

        # E01 第0页人工修订、确认、置顶、删除、手录新增全部保留，且绝不串到 E01 第1页或同 SHA 的 E02！
        e01_p0_edited = [x for x in e01_2["items"] if x["page"] == 0 and x.get("edited") and not x.get("manual_added")]
        assert len(e01_p0_edited) == 1 and e01_p0_edited[0]["text"] == "合同价款为10000元(律师核改)"
        assert e01_p0_edited[0]["status"] == "confirmed"
        e01_p0_added = [x for x in e01_2["items"] if x.get("manual_added")]
        assert len(e01_p0_added) == 1 and e01_p0_added[0]["title"] == "手录签章备注"
        e01_p0_pinned = [x for x in e01_2["items"] if x["page"] == 0 and x.get("pinned") and not x.get("manual_added")]
        assert len(e01_p0_pinned) == 1 and e01_p0_pinned[0]["key"] == pin_expected
        # 被删除的第3条不得复活
        assert not any("双方签章确认" in x.get("text", "") for x in e01_2["items"] if x["page"] == 0)
        # 同文第1页与同SHA的E02绝不被污染
        assert all(not x.get("edited") for x in e01_2["items"] if x["page"] == 1), "同文第1页被误污染"
        assert all(not x.get("edited") for x in e02_2["items"]), "相同SHA的不同导入文件E02被误污染"
        # 版面材料 E03 人工修订保留
        assert any(x.get("edited") and "人工改写" in x["text"] for x in e03_2["items"])

        # 路径2：连续重整第二次（含模拟 AI 路径），验证无重复摘录、无丢失、AI 与规则共用保护
        orig_avail, orig_run = ai_runner.available, ai_runner.run_jobs
        try:
            ai_runner.available = lambda model_dir=None: True
            ai_runner.run_jobs = lambda jobs, **kw: [dict(key=[1], title="AI自动标题", category="合同材料") for _ in jobs]
            c3, diff3 = reorganize.reorganize_case(root, c2["id"], use_ai=True)
        finally:
            ai_runner.available, ai_runner.run_jobs = orig_avail, orig_run

        e01_3 = next(d for d in c3["docs"] if d["id"] == "E01")
        assert e01_3["title"] == "人工定名-主合同" and e01_3["category"] == "核心合同组"
        assert len([x for x in e01_3["items"] if x.get("manual_added")]) == 1, "连续重整不得产生重复手录项"
        assert len([x for x in e01_3["items"] if x["page"] == 0 and x.get("edited") and not x.get("manual_added")]) == 1
        assert diff3["manual_report"]["accounting_ok"] is True


def test_p0_content_drift_invalidates_and_queues_for_review():
    """2. 单数字改动、坐标漂移、相邻否定词变化、字段类型变更与无匹配均撤销旧确认并入待核队列。"""
    cid = "2" * 32
    with TemporaryDirectory() as td:
        root = Path(td)
        _seed_rich_reorg_case(root, cid)
        c1, _ = reorganize.reorganize_case(root, cid, use_ai=False)
        cid1 = c1["id"]

        e01 = next(d for d in c1["docs"] if d["id"] == "E01")
        p0_items = [it for it in e01["items"] if it["page"] == 0]
        it0, it1 = p0_items[0], p0_items[1]
        # 人工修订并确认两条
        _apply_and_save(root, c1, dict(op="edit", doc="E01", id=it0["id"], title="合同总价(核)", text="人工价款10000元"))
        _apply_and_save(root, c1, dict(op="confirm", doc="E01", page=0, ids=[it0["id"], it1["id"]]))

        # 模拟底层 OCR 发生三类真实变化：
        # (a) E01-S1 仅改一个数字 10000 -> 10001
        # (b) E01-S2 坐标漂移超过阈值
        # (c) 注入一条无法唯一还原的旧版纯 ID removed_items
        raw = json.loads((root / cid1 / "case.json").read_text(encoding="utf-8"))
        d0 = next(d for d in raw["docs"] if d["id"] == "E01")
        for sp in d0["spans"]:
            if sp["id"] == "E01-S1":
                sp["text"] = "合同总价：人民币10001元"
            if sp["id"] == "E01-S2":
                sp["box"] = [0.10, 0.55, 0.72, 0.03]  # 坐标大幅漂移
        d0["text"][0] = "\n".join(s["text"] for s in d0["spans"] if s["page"] == 0)
        d0.setdefault("removed_items", []).append("legacy-unresolvable-id-999")
        (root / cid1 / "case.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

        c2, diff2 = reorganize.reorganize_case(root, cid1, use_ai=False)
        mr = diff2["manual_report"]
        assert mr["accounting_ok"] is True
        assert mr["totals"]["invalidated"] >= 2, f"单数字变动与坐标漂移必须标失效: {mr}"
        assert mr["totals"]["unmatched"] >= 1, f"无法还原的旧删除 ID 必须入未匹配: {mr}"

        # 失效项必须撤销旧确认，保留旧值与新值并列进入 reorg_manual_review
        e01_2 = next(d for d in c2["docs"] if d["id"] == "E01")
        s1_item = next(x for x in e01_2["items"] if "E01-S1" in (x.get("sids") or []))
        assert s1_item["status"] != "confirmed", "底层单数字变动不得沿用旧确认"
        assert s1_item.get("recheck") is True
        reviews = c2.get("reorg_manual_review") or []
        assert any(r["status"] == "invalidated" and "10000" in str(r.get("old_value", "")) and "10001" in str(r.get("new_value", "")) for r in reviews)
        assert any(r["status"] == "unmatched" and r.get("op_type") == "item_remove" for r in reviews)

        # 对外快照必须拦截未解决的重整人工待核项，且不泄漏内部理由
        ext = snapshot.resolve_case_snapshot(c2, audience="external", case_dir=root / c2["id"])
        assert ext["pending_gate"]["pending_reorg_reviews"] >= 3
        assert ext["pending_gate"]["has_pending_blockers"] is True
        ext_dump = json.dumps(ext, ensure_ascii=False)
        assert "legacy-unresolvable-id-999" not in ext_dump
        assert "坐标漂移" not in ext_dump


def test_p0_concurrent_source_drift_and_sidecar_snapshot():
    """3. 运行中修改源卷或仅改侧车文件：不混入新侧车、完成时提示“基于 vN，原卷现为 vM”，保留两版。"""
    cid = "3" * 32
    with TemporaryDirectory() as td:
        root = Path(td)
        _seed_rich_reorg_case(root, cid)
        cdir = root / cid
        # 初始侧车状态
        (cdir / "coverage.json").write_text(json.dumps({"schema": "coverage-actions/1", "actions": {"K1": {"action": "keep_pending"}}}), encoding="utf-8")

        # 冻结快照（模拟提交任务时在锁内取快照）
        snap = reorganize.capture_reorg_snapshot(root, cid)
        assert snap["source_version"] == 1

        # 模拟运行中源卷被编辑（版本 1 -> 2 且侧车 coverage.json 更新为 K2）
        raw = json.loads((cdir / "case.json").read_text(encoding="utf-8"))
        raw["version"] = 2
        raw["brief"] = "运行中新增的案情"
        (cdir / "case.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        (cdir / "coverage.json").write_text(json.dumps({"schema": "coverage-actions/1", "actions": {"K2": {"action": "keep_pending"}}}), encoding="utf-8")

        new_c, diff = reorganize.reorganize_case(root, cid, use_ai=False, frozen_snapshot=snap)
        # 新副本必须保留冻结时的旧侧车 K1，绝不能把运行中修改后的 K2 混配进旧正文
        copied_cov = json.loads((root / new_c["id"] / "coverage.json").read_text(encoding="utf-8"))
        assert "K1" in copied_cov["actions"] and "K2" not in copied_cov["actions"]
        assert diff["source_changed_during_run"] is True
        assert diff["source_version"] == 1
        assert diff["source_version_at_finish"] == 2
        assert diff["source_sidecars_changed"] is True
        assert "基于 v1" in diff["version_notice"] and "v2" in diff["version_notice"]
        # 原卷保留 v2 不被覆盖
        assert json.loads((cdir / "case.json").read_text(encoding="utf-8"))["version"] == 2


def test_p0_verification_semantics_no_fake_verified():
    """4. 修复未经人工核对误标「已核」：有/无 case_facts 下人工核对数均从 0 开始，三态严格分离。"""
    cid = "4" * 32
    with TemporaryDirectory() as td:
        root = Path(td)
        _seed_rich_reorg_case(root, cid)
        c1, _ = reorganize.reorganize_case(root, cid, use_ai=False)
        c1_dir = root / c1["id"]

        # A) 无 case_facts：0 人工确认 → verified/human_verified/adopted 均为 0，状态不得为「已核」
        tbl_no_cf = drafts.build_issue_table(c1, case_dir=c1_dir)
        assert tbl_no_cf["summary"]["human_verified_rows"] == 0
        assert tbl_no_cf["summary"]["adopted_rows"] == 0
        assert all(r["status_label"] != "已核" for r in tbl_no_cf["rows"]), [(r["row_id"], r["status_label"]) for r in tbl_no_cf["rows"]]

        # B) 导入 case_facts（含客观事实 + 单方陈述短信），0 人工确认 → 人工核对数仍为 0，绝不得出现「已核」
        payload = dict(
            facts=[
                dict(id="F01", t="agree", state="agr", title="合同总价约定10000元", recs=[dict(d="E01", ln=1)]),
                dict(id="F02", t="comm", state="occ", title="短信通知补正材料", recs=[dict(d="E03", ln=6)]),
            ]
        )
        bundle, _ = case_facts.verify_and_ground(c1, payload)
        c1["case_facts"] = bundle
        tbl_cf = drafts.build_issue_table(c1, case_dir=c1_dir)
        assert tbl_cf["summary"]["human_verified_rows"] == 0
        assert tbl_cf["summary"]["adopted_rows"] == 0
        f01_row = next(r for r in tbl_cf["rows"] if r.get("fact_id") == "F01")
        f02_row = next(r for r in tbl_cf["rows"] if r.get("fact_id") == "F02")
        assert f01_row["status"] == "located"
        assert f01_row["status_label"] == "已定位，未人工核对"
        assert f02_row["fact_kind"] == "stmt_only"
        assert f02_row["status_label"] != "已核"

        # C) 律师对 F01 和 F02 执行「已核对原文」
        coverage.apply_coverage_action(
            c1,
            dict(op="row_verify", row_id=f01_row["row_id"], stage="source_verified"),
            case_dir=c1_dir,
        )
        coverage.apply_coverage_action(
            c1,
            dict(op="row_verify", row_id=f02_row["row_id"], stage="source_verified"),
            case_dir=c1_dir,
        )
        tbl_sv = drafts.build_issue_table(c1, case_dir=c1_dir)
        f01_sv = next(r for r in tbl_sv["rows"] if r.get("fact_id") == "F01")
        f02_sv = next(r for r in tbl_sv["rows"] if r.get("fact_id") == "F02")
        assert f01_sv["status"] == "source_verified" and f01_sv["status_label"] == "已核对原文"
        # 单方陈述即使核对原图，仍保留 stmt_only 性质，绝不升级；且后端硬拦截对 stmt_only 直接标「律师采信」！
        assert f02_sv["fact_kind"] == "stmt_only"
        assert f02_sv["status"] == "stmt_only"
        assert "单方陈述" in f02_sv["status_label"] and "已核对原文" in f02_sv["status_label"]
        try:
            coverage.apply_coverage_action(
                c1,
                dict(op="row_verify", row_id=f02_row["row_id"], stage="adopted"),
                case_dir=c1_dir,
            )
            raise AssertionError("后端必须拦截对单方陈述直接标为客观律师采信")
        except ValueError as err:
            assert "单方陈述" in str(err)

        # D) 律师对 F01 执行「律师采信」
        coverage.apply_coverage_action(
            c1,
            dict(op="row_verify", row_id=f01_row["row_id"], stage="adopted"),
            case_dir=c1_dir,
        )
        tbl_ad = drafts.build_issue_table(c1, case_dir=c1_dir)
        f01_ad = next(r for r in tbl_ad["rows"] if r.get("fact_id") == "F01")
        assert f01_ad["status"] == "adopted" and f01_ad["status_label"] == "律师采信"
        assert tbl_ad["summary"]["adopted_rows"] == 1

        # E) 仅修改 E01 的 OCR 文字 → 仅 F01 失效标 stale，F02 不受影响！
        e01_doc = next(d for d in c1["docs"] if d["id"] == "E01")
        e01_doc["spans"][0]["text"] = "合同总价：人民币12000元"
        tbl_after_ocr = drafts.build_issue_table(c1, case_dir=c1_dir)
        f01_st = next(r for r in tbl_after_ocr["rows"] if r.get("fact_id") == "F01")
        f02_st = next(r for r in tbl_after_ocr["rows"] if r.get("fact_id") == "F02")
        assert f01_st["status"] == "stale", f"受影响的 F01 必须标 stale: {f01_st}"
        assert f02_st["source_verified"] is True and f02_st["status"] != "stale", "未变动的 F02 不应被连带撤销"


def test_p0_negation_field_change_split_legacy_sha_and_resolve_api():
    """5. 相邻否定词变化、字段类型变更、手工拆页保序、旧卷无人工记录纠偏、原件篡改拦截与差异处置API。"""
    cid = "5" * 32
    with TemporaryDirectory() as td:
        root = Path(td)
        _seed_rich_reorg_case(root, cid)
        c1, _ = reorganize.reorganize_case(root, cid, use_ai=False)
        cid1 = c1["id"]

        # 1) 仅改名不改分类：验证 manual_fields 只锁 title，不锁 category
        e01_cur_cat = next(d for d in c1["docs"] if d["id"] == "E01")["category"]
        _apply_and_save(root, c1, dict(op="meta", doc="E01", title="仅改名合同", category=e01_cur_cat))
        e01 = next(d for d in c1["docs"] if d["id"] == "E01")
        assert e01.get("manual_fields", {}).get("title") is True
        assert not e01.get("manual_fields", {}).get("category")

        # 2) 手工拆页（把 E01 2页拆成 E01 与 E05）后再重整，验证拆页结构保留
        _apply_and_save(root, c1, dict(op="split", doc="E01", at=1, title="拆分后第2页"))
        assert len(c1["docs"]) == 5
        split_doc = next(d for d in c1["docs"] if d["title"] == "拆分后第2页")
        assert split_doc["refs"] == [["E01", 1]]

        # 3) 对 E01 第0页第1条编辑+确认，然后修改相邻第2行加入否定词“但尚未支付”
        e01 = next(d for d in c1["docs"] if d["id"] == "E01")
        it0 = e01["items"][0]
        _apply_and_save(root, c1, dict(op="edit", doc="E01", id=it0["id"], title="总价(核)", text="总价10000元"))
        _apply_and_save(root, c1, dict(op="confirm", doc="E01", page=0, ids=[it0["id"]]))

        raw = json.loads((root / cid1 / "case.json").read_text(encoding="utf-8"))
        d0 = next(d for d in raw["docs"] if d["id"] == "E01")
        for sp in d0["spans"]:
            if sp["id"] == "E01-S2":
                sp["text"] = "交付日期：2025年5月10日，但尚未支付尾款"
        d0["text"][0] = "\n".join(s["text"] for s in d0["spans"] if s["page"] == 0)
        # 构造一条字段语义变更场景（把 E03 原短信改写为非短信文本，令其字段语义由 code:msg 变为 free_text）
        d3 = next(d for d in raw["docs"] if d["id"] == "E03")
        if d3["items"]:
            d3["items"][0]["edited"] = True
            d3["items"][0]["source_anchor"] = reading.build_item_source_anchor(raw, d3, d3["items"][0])
        for sp in d3["spans"]:
            if sp["id"] == "T4":
                sp["text"] = "普通公文"
        d3["text"][0] = "\n".join(s["text"] for s in d3["spans"])
        (root / cid1 / "case.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

        c2, diff2 = reorganize.reorganize_case(root, cid1, use_ai=False)
        assert len(c2["docs"]) == 5, "手工拆分后的文档数量和页序必须保留"
        assert any(d["refs"] == [["E01", 1]] and d["title"] == "拆分后第2页" for d in c2["docs"])
        reviews = c2.get("reorg_manual_review") or []
        assert any("否定" in (r.get("reason") or "") for r in reviews), f"相邻否定词变化必须触发失效: {reviews}"

        # 4) 通过 HTTP API 处置所有待核重整差异，校验对外门禁同步解除
        saved_root = app.ROOT
        app.ROOT = root
        try:
            client = app.app.test_client()
            cid2 = c2["id"]
            ver = c2["version"]
            for rev in reviews:
                r = client.post(
                    f"/api/{cid2}/reading",
                    headers={"X-Case": "local", "X-Version": str(ver)},
                    json=dict(op="resolve_reorg_review", review_id=rev["review_id"], action="keep_new"),
                )
                assert r.status_code == 200, r.get_data(as_text=True)
                ver = r.get_json()["version"]
            snap_after = client.get(f"/api/{cid2}/snapshot?audience=external").get_json()
            assert snap_after["pending_gate"]["pending_reorg_reviews"] == 0
        finally:
            app.ROOT = saved_root

        # 5) 旧卷仅有机器 confirmed/checked 但无 confirmations 审计流水：显示「已定位，未人工核对」且不删原数据
        legacy_case = copy.deepcopy(c2)
        legacy_case["confirmations"] = []
        legacy_case.pop("case_facts", None)
        e02_leg = next(d for d in legacy_case["docs"] if d["id"] == "E02")
        for it in e02_leg["items"]:
            it["status"] = "confirmed"
            it.pop("human_verified", None)
            it.pop("verified", None)
        e02_leg["checked"] = True
        tbl_leg = drafts.build_issue_table(legacy_case)
        e02_rows = [r for r in tbl_leg["rows"] if any(sr["doc"] == "E02" for sr in r["support_refs"])]
        assert e02_rows and all(r["status"] == "located" and r["status_label"] == "已定位，未人工核对" for r in e02_rows)
        assert all(it["status"] == "confirmed" for it in e02_leg["items"]), "严禁无提示删除旧卷原始状态字段"

        # 6) 原件磁盘文件被篡改（SHA 不一致）必须中止重整
        (root / cid / "E01" / "source.pdf").write_bytes(b"TAMPERED-CONTENT")
        try:
            reorganize.reorganize_case(root, cid, use_ai=False)
            raise AssertionError("原件哈希不匹配时必须中止重整")
        except ValueError as err:
            assert "哈希校验" in str(err)


if __name__ == "__main__":
    test_p0_manual_preservation_fast_and_ai_and_consecutive()
    test_p0_content_drift_invalidates_and_queues_for_review()
    test_p0_concurrent_source_drift_and_sidecar_snapshot()
    test_p0_verification_semantics_no_fake_verified()
    test_p0_negation_field_change_split_legacy_sha_and_resolve_api()
    print("PASS P0 人工成果保护、并发版本快照与核对三态语义全部回归测试通过")
