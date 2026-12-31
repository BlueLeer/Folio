"""隔离回归测试：纯本地争点聊天折叠降噪 + 本机 CLI 模式 A 全案精读（脱敏还原、外发授权闸口、争点目录引导与侧车继承）。"""

import json
import sys as _sys
from pathlib import Path as _Path
from tempfile import TemporaryDirectory

_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import app
from folio.ai import llm_bridge
from folio.cli import facts_cli
from folio.core import store
from folio.deliverables import drafts
from folio.reading import organizer


def _build_synthetic_labor_case():
    chat_items = [
        dict(
            id=f"CH-{i}",
            title="沟通内容",
            text=f"4月{(i % 20) + 1}日 工作汇报：已完成第 {i} 项现场对接任务",
            page=i % 5,
            sids=[f"S-CH-{i}"],
            box=[0.1, 0.1, 0.8, 0.15],
            key=True,
            status="pending",
        )
        for i in range(1, 31)
    ]
    # 再加入 1 条律师手动置顶的聊天摘录（必须 100% 保留单行，不得被折叠）
    chat_items.append(
        dict(
            id="CH-PIN",
            title="外勤批准",
            text="4月12日 部门负责人回复：同意你今天外勤去工地对接",
            page=0,
            sids=["S-CH-PIN"],
            box=[0.1, 0.2, 0.8, 0.25],
            key=True,
            pinned=True,
            status="pending",
        )
    )
    chat_spans = [
        dict(id=it["sids"][0], page=it["page"], text=it["text"], box=it["box"])
        for it in chat_items
    ]
    return dict(
        id="a" * 32,
        name="张某与测试科技公司劳动争议",
        cause="劳动争议",
        cause_subtype="劳动合同解除纠纷",
        cause_confirmed=True,
        role="劳动者代理",
        brief="张某诉请确认违法解除劳动合同。",
        version=1,
        groups=["通知与函件", "沟通记录", "其他材料"],
        sources=[
            dict(id="SRC1", filename="解除通知.pdf", pages=1, sha="sha1"),
            dict(id="SRC2", filename="微信记录.pdf", pages=5, sha="sha2"),
            dict(id="SRC3", filename="培训广告.png", pages=1, sha="sha3"),
        ],
        docs=[
            dict(
                id="E01",
                title="解除劳动合同通知",
                filename="解除通知.pdf",
                category="通知与函件",
                kind="其他",
                pages=1,
                refs=[["SRC1", 0]],
                page_records=[dict(page=0, status="parsed")],
                text=["张某（身份证号 110101199001011234，手机 13800138000）：因2024年4月缺勤，测试科技有限公司决定自2024年7月10日起解除劳动合同。"],
                spans=[
                    dict(
                        id="S-E01-1",
                        page=0,
                        text="张某（身份证号 110101199001011234，手机 13800138000）：因2024年4月缺勤，测试科技有限公司决定自2024年7月10日起解除劳动合同。",
                        box=[0.1, 0.2, 0.9, 0.3],
                    )
                ],
                items=[
                    dict(
                        id="IT-1",
                        title="解除理由与时间",
                        text="因2024年4月缺勤，决定自2024年7月10日起解除劳动合同。",
                        page=0,
                        sids=["S-E01-1"],
                        box=[0.1, 0.2, 0.9, 0.3],
                        key=True,
                        status="pending",
                    )
                ],
                marks=[],
                ocr_ok=[0],
                profile=None,
                profiles={},
                turns={},
                warnings=[],
                checked=False,
                doubtful=False,
            ),
            dict(
                id="E02",
                title="微信 · 部门工作群",
                filename="微信记录.pdf",
                category="沟通记录",
                kind="其他",
                pages=5,
                refs=[["SRC2", i] for i in range(5)],
                page_records=[dict(page=i, status="parsed") for i in range(5)],
                text=[f"微信记录第 {i + 1} 页" for i in range(5)],
                spans=chat_spans,
                items=chat_items,
                marks=[],
                ocr_ok=list(range(5)),
                profile="chat",
                profiles={},
                turns={},
                warnings=[],
                checked=False,
                doubtful=False,
            ),
            dict(
                id="E03",
                title="无关月度培训",
                filename="培训广告.png",
                category="其他材料",
                kind="其他",
                pages=1,
                refs=[["SRC3", 0]],
                page_records=[dict(page=0, status="parsed")],
                text=["无关内部培训通知 SECRET_IGNORED_TOKEN"],
                spans=[dict(id="S-E03-1", page=0, text="无关内部培训通知 SECRET_IGNORED_TOKEN", box=[0.1, 0.1, 0.5, 0.2])],
                items=[],
                marks=[],
                ocr_ok=[0],
                profile=None,
                profiles={},
                turns={},
                warnings=[],
                checked=False,
                doubtful=False,
                ignored=True,
                ignored_reason="无关材料",
            ),
        ],
        records=[],
        confirmations=[],
    )


def test_local_fallback_chat_folding_and_manual_protection():
    case = _build_synthetic_labor_case()
    tbl = drafts.build_issue_table(case)
    summary = tbl["summary"]
    assert summary["issue_mode"] == "local_fallback"
    assert summary["chat_collapsed_items"] == 30, summary
    assert summary["chat_grouped_rows"] == 1, summary
    assert summary["issue_group_count"] >= 6
    # 30条自动聊天摘录折叠为1行 + 1条手动置顶聊天保留单行 + 1条解除通知 = 3行（而不是32行）
    row_ids = [r["row_id"] for r in tbl["rows"]]
    assert len(row_ids) == 3, row_ids
    assert "ROW-ITEM-E02-CH-PIN" in row_ids
    assert "ROW-CHAT-DOC-E02" in row_ids
    assert "ROW-ITEM-E01-IT-1" in row_ids


def test_cli_mode_a_auth_desensitize_unmask_and_ground():
    case = _build_synthetic_labor_case()

    # 1) 未显式授权必须拒绝
    blocked = False
    try:
        llm_bridge.run_cli_facts(case, engine="cli:codex", desensitize=True, authorized=False)
    except ValueError:
        blocked = True
    assert blocked, "未授权调用本机 CLI 必须拦截"

    # 2) Mock 本机 CLI 推理，验证脱敏、忽略排除、issues_catalog 注入与回本机还原+OCR验真
    captured = {}
    orig_call = organizer._call_local_cli

    def fake_cli(engine, prompt_text, **kwargs):
        captured["engine"] = engine
        captured["prompt"] = prompt_text
        captured["purpose"] = kwargs.get("purpose")
        # 校验绝不泄露身份证号、手机号、已忽略材料
        assert "110101199001011234" not in prompt_text
        assert "13800138000" not in prompt_text
        assert "SECRET_IGNORED_TOKEN" not in prompt_text
        assert "issues_catalog" in prompt_text and "L-01" in prompt_text
        # 模型返回脱敏后的机构占位符 + 真实 1-based 行号 ln=1
        masker = organizer._Desensitizer(case)
        masked_org = masker.mask("测试科技有限公司")
        return (
            dict(
                cause="劳动合同解除纠纷",
                summary=f"{masked_org}于2024年7月10日向劳动者发出解除劳动合同通知。",
                parties=[dict(name=masked_org, role="用人单位")],
                threads=[dict(id="T1", title="解除经过", facts=["F01"])],
                facts=[
                    dict(
                        id="F01",
                        issue_id="L-01",
                        t="notice",
                        title=f"{masked_org}发出解除通知",
                        state="occ",
                        key=True,
                        recs=[dict(d="E01", ln=1, raw="2024年7月10日", s="2024-07-10", p="day", stmt=True)],
                    )
                ],
                claims=[],
                relations=[],
                attention=[],
                checks=[],
            ),
            1.2,
        )

    organizer._call_local_cli = fake_cli
    try:
        bundle, report = llm_bridge.run_cli_facts(case, engine="cli:codex", desensitize=True, authorized=True)
    finally:
        organizer._call_local_cli = orig_call

    assert captured["purpose"] == "mode_a_full_facts"
    assert bundle["engine"] == "cli:codex"
    assert len(bundle["facts"]) == 1
    assert "测试科技有限公司" in bundle["summary"]
    assert "测试科技有限公司" in bundle["facts"][0]["title"]
    assert bundle["facts"][0]["issue_id"] == "L-01"
    assert bundle["facts"][0]["recs"][0]["sids"] == ["S-E01-1"]


def test_copy_preserves_sidecars_and_http_routes():
    with TemporaryDirectory(prefix="folio-cli-mode-a-") as tmp:
        root = _Path(tmp)
        old_app_root, old_store_root = app.ROOT, store.ROOT
        app.ROOT = root
        store.ROOT = root
        try:
            case = _build_synthetic_labor_case()
            cdir = root / case["id"]
            cdir.mkdir(parents=True)
            (cdir / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
            cov_bytes = json.dumps({"actions": {"K1": {"action": "ocr_reviewed"}}}, ensure_ascii=False)
            led_bytes = json.dumps({"allocations": []}, ensure_ascii=False)
            (cdir / "coverage.json").write_text(cov_bytes, encoding="utf-8")
            (cdir / "ledger.json").write_text(led_bytes, encoding="utf-8")

            # 测试副本继承 coverage.json 与 ledger.json 侧车
            raw_facts = dict(
                cause="劳动合同解除纠纷",
                summary="用人单位发出解除劳动合同通知。",
                facts=[
                    dict(
                        id="F01",
                        issue_id="L-01",
                        t="notice",
                        title="发出解除劳动合同通知",
                        state="occ",
                        key=True,
                        recs=[dict(d="E01", ln=1, raw="2024年7月10日", s="2024-07-10", p="day", stmt=True)],
                    )
                ],
            )
            new_case, _, _ = facts_cli.apply_facts_to_case(root, case["id"], raw_facts, engine="cli:codex", create_copy=True)
            new_dir = root / new_case["id"]
            assert (new_dir / "coverage.json").read_text(encoding="utf-8") == cov_bytes
            assert (new_dir / "ledger.json").read_text(encoding="utf-8") == led_bytes

            # 测试 HTTP 路由：engines / preview / 未授权拦截
            client = app.app.test_client()
            r_eng = client.get(f"/api/{case['id']}/facts/engines")
            assert r_eng.status_code == 200
            eids = {e["id"] for e in r_eng.get_json()["engines"]}
            assert {"cli:antigravity", "cli:codex", "cli:claude", "cli:codebuddy"}.issubset(eids)

            r_prev = client.post(
                f"/api/{case['id']}/facts/preview",
                json=dict(mode="cli", engine="cli:codex", desensitized=True),
                headers={"X-Case": "local"},
            )
            assert r_prev.status_code == 200
            pv = r_prev.get_json()
            assert pv["active_doc_count"] == 2 and pv["ignored_excluded_count"] == 1
            assert pv["desensitized"] is True

            r_unauth = client.post(
                f"/api/{case['id']}/facts",
                json=dict(mode="cli", engine="cli:codex", desensitized=True, authorized=False),
                headers={"X-Case": "local", "X-Version": "1"},
            )
            assert r_unauth.status_code == 400
        finally:
            app.ROOT = old_app_root
            store.ROOT = old_store_root


if __name__ == "__main__":
    test_local_fallback_chat_folding_and_manual_protection()
    test_cli_mode_a_auth_desensitize_unmask_and_ground()
    test_copy_preserves_sidecars_and_http_routes()
    print("PASS 纯本地争点降噪与本机 CLI 模式 A 全案精读全量隔离回归测试通过")
