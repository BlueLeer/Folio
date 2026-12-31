"""案件重新整理功能回归测试（API + CLI + 非破坏性副本 + 改前后对比准确度）。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import app
from folio.classic import pack as pack_mod
from folio.reading import reorganize


def _seed_case(root, cid):
    """构造一个含旧版误判（证书误标chat、短信未识别）的最小测试案卷。"""
    cdir = root / cid
    (cdir / "E01").mkdir(parents=True)
    (cdir / "E02").mkdir(parents=True)
    # 模拟 1x1 占位页图
    from PIL import Image
    Image.new("RGB", (200, 400), (255, 255, 255)).save(cdir / "E01/0.png")
    Image.new("RGB", (200, 400), (255, 255, 255)).save(cdir / "E02/0.png")

    case = dict(
        id=cid,
        name="旧案测试卷",
        pack=pack_mod.DEFAULT,
        demo=False,
        brief="测试重新整理",
        created="12-28 10:00",
        version=3,
        exports={},
        sources=[
            dict(id="E01", filename="资质证书.pdf", pages=1, sha="a" * 64),
            dict(id="E02", filename="短信办件-1.PNG", pages=1, sha="b" * 64),
        ],
        docs=[
            # E01：旧版误标为 chat 的 PDF 证书
            dict(
                id="E01",
                title="微信 · 资质证书",
                filename="资质证书.pdf",
                kind="其他",
                pages=1,
                profile="chat",
                profiles={"E01/0": "chat"},
                refs=[["E01", 0]],
                spans=[
                    dict(id="S1", box=[0.12, 0.15, 0.72, 0.03], page=0, text="房地产开发企业资质证书", score=1.0, bubble="左侧"),
                    dict(id="S2", box=[0.12, 0.25, 0.70, 0.03], page=0, text="企业名称：测试文化传播有限公司", score=1.0),
                ],
                text=["房地产开发企业资质证书\n企业名称：测试文化传播有限公司"],
                items=[dict(id="old1", code="msg:S1", title="左侧消息", text="“房地产开发企业资质证书”", page=0, status="pending", key=True, sid="S1", sids=["S1"], regions=[[0.12, 0.15, 0.72, 0.03]])],
                warnings=[],
                marks=[dict(id="M1", page=0, type="note", text="保留手工笔记", quote="资质证书", box=[0.12, 0.15, 0.2, 0.03])],
                ocr_ok=[],
                checked=False,
                doubtful=False,
                page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 2}],
            ),
            # E02：旧版未识别为短信截图
            dict(
                id="E02",
                title="短信办件-1",
                filename="短信办件-1.PNG",
                kind="其他",
                pages=1,
                profile=None,
                profiles={},
                refs=[["E02", 0]],
                spans=[
                    dict(id="T1", box=[0.05, 0.008, 0.16, 0.016], page=0, text="中国电信", score=1.0),
                    dict(id="T2", box=[0.78, 0.008, 0.16, 0.016], page=0, text="上午8:49", score=1.0),
                    dict(id="T3", box=[0.26, 0.120, 0.48, 0.022], page=0, text="106851234567890", score=1.0),
                    dict(id="T4", box=[0.46, 0.170, 0.08, 0.018], page=0, text="短信", score=1.0),
                    dict(id="T5", box=[0.30, 0.192, 0.40, 0.018], page=0, text="5月17日周五 上午9:54", score=1.0),
                    dict(id="T6", box=[0.08, 0.240, 0.62, 0.022], page=0, text="【渝快办】您好，您提交的备案申请暂不受理，请补正材料。", score=1.0),
                ],
                text=["中国电信\n上午8:49\n106851234567890\n短信\n5月17日周五 上午9:54\n【渝快办】您好，您提交的备案申请暂不受理，请补正材料。"],
                items=[],
                warnings=[],
                marks=[],
                ocr_ok=[],
                checked=False,
                doubtful=False,
                page_records=[{"page": 0, "status": "parsed", "reason": "", "span_count": 6}],
            ),
        ],
        records=[],
        confirmations=[],
        chat_claims=[],
    )
    (cdir / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
    return cdir / "case.json"


def test_reorganize_core_and_api_and_dry_run():
    cid = "a" * 32
    with TemporaryDirectory() as td:
        root = Path(td)
        orig_file = _seed_case(root, cid)
        h_before = hashlib.sha256(orig_file.read_bytes()).hexdigest()

        # 1) dry_run 模式：不生成任何新目录，但准确产出改前后对比
        dry_case, dry_diff = reorganize.reorganize_case(root, cid, use_ai=False, dry_run=True)
        assert len(list(root.glob("*/case.json"))) == 1, "dry-run 不得写盘"
        assert dry_diff["profile_changed_count"] == 2
        e01_dry = next(d for d in dry_case["docs"] if d["id"] == "E01")
        e02_dry = next(d for d in dry_case["docs"] if d["id"] == "E02")
        assert e01_dry["profile"] is None, "E01 资质证书必须纠偏为通用文书"
        assert e01_dry["marks"] and e01_dry["marks"][0]["id"] == "M1", "手工笔记必须完整保留"
        assert e02_dry["profile"] == "chat" and e02_dry["conversation"]["channel"] == "sms"

        # 2) HTTP API POST /api/<cid>/reorganize：生成独立副本并返回 reorg_diff
        saved_root = app.ROOT
        try:
            app.ROOT = root
            client = app.app.test_client()
            resp = client.post(
                f"/api/{cid}/reorganize",
                headers={"X-Case": "local", "X-Version": "3"},
                json={"use_ai": False, "label": "规则测试"},
            )
            assert resp.status_code == 200, resp.get_data(as_text=True)
            data = resp.get_json()
            new_id = data["id"]
            assert new_id != cid
            assert "重新整理（规则测试）" in data["name"]
            assert data["reprocessed_from"]["id"] == cid
            assert data["reorg_diff"]["profile_changed_count"] == 2
            assert (root / new_id / "case.json").exists()
            # 按关键词查找仍优先命中原案
            assert reorganize.find_case_id(root, "旧案测试") == cid
            # 对副本再次整理也不会叠床架屋变成“重新整理 · 重新整理”
            c2, _ = reorganize.reorganize_case(root, new_id, use_ai=False, dry_run=True)
            assert c2["name"].count("重新整理") == 1
        finally:
            app.ROOT = saved_root

        # 原案文件字节级零改动
        assert hashlib.sha256(orig_file.read_bytes()).hexdigest() == h_before


if __name__ == "__main__":
    test_reorganize_core_and_api_and_dry_run()
    print("PASS 重新整理回归测试全通过（非破坏性副本、误判纠偏、笔记保留、API 与 dry-run 对比）")
