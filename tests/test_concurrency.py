"""并发导入（4 线程）与 PaddleOCR 二遍并发（2 进程）确定性与加速回归测试。"""


import sys as _sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import copy
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

import app as app_mod
from folio.web import helpers as web_helpers
from folio.ingest import photo as photo_mod


def _make_base_case(cid="case-conc-test"):
    return {
        "id": cid,
        "pack": app_mod.pack_mod.DEFAULT,
        "demo": False,
        "sources": [],
        "docs": [],
        "name": "并发回归测试卷",
        "brief": "",
        "records": [],
        "confirmations": [],
        "custom_facts": [],
        "version": 0,
        "created": "01-01 00:00",
        "exports": {},
        "history": [],
    }


def _fake_scan(path, out_dir):
    """按文件编号反向延时，专门制造乱序完成场景，验证并发汇合保序。"""
    payload = Path(path).read_text(encoding="utf-8")
    idx = int(payload.split("-")[-1])
    # 编号越靠前耗时越长，单线程按 0..5 执行，并发时后排文件会先完成
    time.sleep(0.08 - idx * 0.008)
    page_img = Path(out_dir) / "0.png"
    page_img.write_bytes(b"PNG-STUB")
    pages = [
        [
            {
                "text": f"合成证据文本第{idx}份 金额 {1000 + idx} 元",
                "box": [0.1, 0.1, 0.5, 0.05],
                "score": 0.99,
                "engine": "stub-ocr",
            }
        ]
    ]
    page_records = [
        {
            "page": 0,
            "source_mode": "ocr",
            "engine": "stub-ocr",
            "span_count": 1,
        }
    ]
    return page_records, [], pages


def test_worker_env_defaults_and_clamping():
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("FOLIO_IMPORT_WORKERS", None)
        os.environ.pop("FOLIO_OCR_WORKERS", None)
        assert app_mod._import_workers() == 4
        assert photo_mod._ocr_workers() == 2

    with mock.patch.dict(os.environ, {"FOLIO_IMPORT_WORKERS": "99", "FOLIO_OCR_WORKERS": "99"}):
        assert app_mod._import_workers() == 8
        assert photo_mod._ocr_workers() == 4

    with mock.patch.dict(os.environ, {"FOLIO_IMPORT_WORKERS": "0", "FOLIO_OCR_WORKERS": "-3"}):
        assert app_mod._import_workers() == 1
        assert photo_mod._ocr_workers() == 1

    with mock.patch.dict(os.environ, {"FOLIO_IMPORT_WORKERS": "bad", "FOLIO_OCR_WORKERS": "bad"}):
        assert app_mod._import_workers() == 4
        assert photo_mod._ocr_workers() == 2


def test_import_pipeline_4_workers_order_and_speedup():
    files = [(f"doc_{i}.png", f"synthetic-payload-{i}".encode()) for i in range(6)]
    # 在中间插入同批次重复文件与不支持类型，验证错误顺序与去重判定与串行完全一致
    files.insert(2, ("doc_0_dup.png", b"synthetic-payload-0"))
    files.insert(5, ("notes.txt", b"unsupported-text"))

    results = {}
    timings = {}
    for workers in (1, 4):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cid = f"c-{workers}"
            base = _make_base_case(cid)
            with (
                mock.patch.dict(os.environ, {"FOLIO_IMPORT_WORKERS": str(workers)}),
                mock.patch.object(web_helpers, "scan", side_effect=_fake_scan),
                mock.patch.object(photo_mod, "process", return_value=None),
            ):
                t0 = time.perf_counter()
                c_out, errs, _before = app_mod._run_ingest_pipeline(
                    root, cid, copy.deepcopy(base), files, keep=set(), use_ai=False, expected_version=None
                )
                timings[workers] = time.perf_counter() - t0
                results[workers] = (c_out, errs)

    c1, e1 = results[1]
    c4, e4 = results[4]
    assert [s["filename"] for s in c1["sources"]] == [s["filename"] for s in c4["sources"]]
    assert [s["sha"] for s in c1["sources"]] == [s["sha"] for s in c4["sources"]]
    assert [d["text"] for d in c1["docs"]] == [d["text"] for d in c4["docs"]]
    assert [d["id"] for d in c1["docs"]] == [d["id"] for d in c4["docs"]]
    assert e1 == e4
    assert len(e4) == 2
    assert "已跳过重复文件" in e4[0]
    assert "文件类型暂不支持" in e4[1]
    assert timings[4] < timings[1] * 0.65, f"期望 4 并发明显加速: 1w={timings[1]:.3f}s, 4w={timings[4]:.3f}s"
    print(f"  [PASS] import 1w={timings[1]:.3f}s vs 4w={timings[4]:.3f}s ({timings[1]/timings[4]:.2f}x), 保序与错误一致")


def test_photo_partition_and_2_workers_equivalence():
    tasks = [
        {"id": "E10", "path": "/tmp/a.png", "turn": 0, "detect": True, "lines": [{"id": "S1", "box": [0, 0, 0.1, 0.1]}] * 8},
        {"id": "E11", "path": "/tmp/b.png", "turn": 0, "detect": True, "lines": [{"id": "S2", "box": [0, 0, 0.1, 0.1]}] * 6},
        {"id": "E12", "path": "/tmp/c.png", "turn": 0, "detect": False, "lines": [{"id": "S3", "box": [0, 0, 0.1, 0.1]}] * 10},
        {"id": "E13", "path": "/tmp/d.png", "turn": 0, "detect": False, "lines": [{"id": "S4", "box": [0, 0, 0.1, 0.1]}] * 10},
        {"id": "E14", "path": "/tmp/e.png", "turn": 0, "detect": False, "lines": [{"id": "S5", "box": [0, 0, 0.1, 0.1]}] * 4},
    ]
    shards = photo_mod._partition_tasks(tasks, 2)
    assert len(shards) == 2
    assert sum(1 for t in shards[0] if t["detect"]) == 1
    assert sum(1 for t in shards[1] if t["detect"]) == 1
    assert sorted(t["id"] for s in shards for t in s) == ["E10", "E11", "E12", "E13", "E14"]

    def _make_docs():
        docs = []
        for idx, prof in enumerate(["certificate", "certificate", "report", "report", "business"], 10):
            docs.append(
                {
                    "id": f"E{idx}",
                    "pages": 1,
                    "profile": prof,
                    "ocr_ok": False,
                    "refs": [(f"F{idx}", 0)],
                    "text": [f"法定代表人 测试文本{idx}"],
                    "page_records": [{"page": 0, "span_count": 1}],
                    "spans": [
                        {
                            "id": f"S-E{idx}-0",
                            "page": 0,
                            "text": f"法定代表人 测试文本{idx}",
                            "box": [0.1, 0.2, 0.4, 0.05],
                            "score": 0.60,
                            "engine": "apple-vision-accurate-v1",
                        }
                    ],
                }
            )
        return docs

    active_threads = set()
    lock = threading.Lock()

    def _fake_shard(shard_tasks, _py, _env):
        with lock:
            active_threads.add(threading.get_ident())
        out = {}
        for t in shard_tasks:
            time.sleep(0.05 if t["detect"] else 0.03)
            sid = t["lines"][0]["id"]
            out[t["id"]] = {
                "reread": {sid: [f"法定代表人 修正后文本{t['id']}", 0.96]},
                "detected": [],
            }
        return out

    docs_by_w = {}
    timings = {}
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        fake_py = root / "python"
        fake_py.write_text("", encoding="utf-8")
        fake_model = root / "inference.pdiparams"
        fake_model.write_bytes(b"ok")

        orig_exists = Path.exists

        def _fake_exists(self):
            if str(self).endswith(".venv-ocr/bin/python") or str(self).endswith("inference.pdiparams"):
                return True
            return orig_exists(self)

        for workers in (1, 2):
            docs = _make_docs()
            with (
                mock.patch.dict(os.environ, {"FOLIO_OCR_WORKERS": str(workers)}),
                mock.patch.object(Path, "exists", _fake_exists),
                mock.patch.object(photo_mod, "_run_paddle_shard", side_effect=_fake_shard),
            ):
                t0 = time.perf_counter()
                photo_mod.process(docs, root)
                timings[workers] = time.perf_counter() - t0
            docs_by_w[workers] = docs

    assert docs_by_w[1] == docs_by_w[2], "1 进程与 2 进程融合结果必须字节级一致"
    assert all(d.get("second_pass") is True for d in docs_by_w[2])
    assert timings[2] < timings[1] * 0.75, f"期望 2 并发明显加速: 1w={timings[1]:.3f}s, 2w={timings[2]:.3f}s"
    print(f"  [PASS] paddle 1w={timings[1]:.3f}s vs 2w={timings[2]:.3f}s ({timings[1]/timings[2]:.2f}x), 融合结果完全一致")


if __name__ == "__main__":
    test_worker_env_defaults_and_clamping()
    test_import_pipeline_4_workers_order_and_speedup()
    test_photo_partition_and_2_workers_equivalence()
    print("ALL CONCURRENCY TESTS PASSED")
