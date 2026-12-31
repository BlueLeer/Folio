"""Non-destructive OCR fusion. Boxes stay in the original orientation (normalized)."""

from concurrent.futures import ThreadPoolExecutor
import json, os, re, subprocess
from pathlib import Path
from PIL import Image
from folio.core.config import PROJECT_ROOT as BASE, user_data_root

_DEFAULT_OCR_WORKERS = 2


def _ocr_workers():
    raw = os.environ.get("FOLIO_OCR_WORKERS", str(_DEFAULT_OCR_WORKERS))
    try:
        return max(1, min(4, int(raw)))
    except ValueError:
        return _DEFAULT_OCR_WORKERS


def _partition_tasks(tasks, workers):
    """Balance PaddleOCR tasks across workers (heavier detect=True tasks spread first)."""
    n = max(1, min(workers, len(tasks)))
    if n <= 1:
        return [list(tasks)]
    shards = [[] for _ in range(n)]
    loads = [0] * n
    weighted = sorted(
        enumerate(tasks),
        key=lambda item: (
            -(30 if item[1].get("detect") else 0) - max(1, len(item[1].get("lines") or [])),
            item[0],
        ),
    )
    for _, task in weighted:
        slot = min(range(n), key=lambda idx: (loads[idx], len(shards[idx]), idx))
        shards[slot].append(task)
        loads[slot] += (30 if task.get("detect") else 0) + max(1, len(task.get("lines") or []))
    return [shard for shard in shards if shard]


def _run_paddle_shard(shard_tasks, py, env):
    args = [
        "/usr/bin/sandbox-exec",
        "-p",
        "(version 1)(allow default)(deny network*)",
        py,
        (BASE / "folio/ingest/ocr_review.py") if (BASE / "folio/ingest/ocr_review.py").exists() else (BASE / "ocr_review.py"),
    ]
    try:
        output = subprocess.run(
            args,
            input=json.dumps(shard_tasks).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            timeout=min(240, 20 + 40 * len(shard_tasks)),
        ).stdout
    except subprocess.TimeoutExpired as error:
        output = error.stdout or b""
    except OSError:
        return {}
    results = {}
    for line in output.splitlines():
        if not line.startswith(b'["E'):
            continue
        try:
            eid, data = json.loads(line)
        except ValueError:
            continue
        results[eid] = data
    return results


def angle(lines):
    long = [s["box"] for s in lines if s.get("box") and len(s["text"]) >= 5]
    return 270 if len(long) >= 3 and sum(b[3] > b[2] * 1.5 for b in long) > len(long) * 0.6 else 0


def overlap(a, b):
    area = 1
    for i in (0, 1):
        area *= max(0, min(a[i] + a[i + 2], b[i] + b[i + 2]) - max(a[i], b[i]))
    return area / max(1e-8, min(a[2] * a[3], b[2] * b[3]))


def _bubble_color_hits(im, box):
    w, h = im.size
    x, y, a, b = box
    region = im.crop((int(w * x), int(h * y), int((x + a) * w), int((y + b) * h)))
    if min(region.size) < 1:
        return 0, 0
    rgb = region.resize((18, 8)).convert("RGB")
    pixels = rgb.get_flattened_data()
    green = sum(g > r + 24 and g > blue + 38 for r, g, blue in pixels)
    blue_hits = sum(blue > r + 35 and blue > g + 15 for r, g, blue in pixels)
    return green, blue_hits


def probe_chat_colors(doc, path):
    """Read-only check for colored chat bubbles (WeChat green / enterprise blue) in body region."""
    if not path or not Path(path).exists():
        return 0
    hits = 0
    try:
        with Image.open(path) as im:
            for s in doc.get("spans", []):
                box = s.get("box")
                if not box or box[1] < 0.10 or box[1] > 0.92:
                    continue
                green, blue_hits = _bubble_color_hits(im, box)
                if green > 24 or blue_hits > 32:
                    hits += 1
    except OSError:
        return 0
    return hits


def chat_colors(doc, path):
    # Test background pixels in a text region. A long outgoing bubble can start on the left.
    with Image.open(path) as im:
        for s in doc["spans"]:
            if not s.get("box"):
                continue
            x, y, a, b = s["box"]
            green, blue_hits = _bubble_color_hits(im, s["box"])
            if green > 24 or blue_hits > 32:
                s["bubble"] = "右侧"
            elif 0.15 < x < 0.30 and a < 0.72:
                s["bubble"] = "左侧"
            elif x >= 0.38 and 0.70 <= x + a <= 0.90:
                s["bubble"] = "右侧"


def _record_reading(s, engine_name, text, score, box):
    readings = s.setdefault(
        "readings",
        [
            dict(
                engine=s.get("engine") or "apple-vision-accurate-v1",
                text=s.get("vision_text", s["text"]),
                score=s.get("vision_score", s.get("score")),
                box=s.get("vision_box", s.get("box")),
            )
        ],
    )
    entry = dict(engine=engine_name, text=text, score=score, box=box)
    if not any(r.get("engine") == engine_name and r.get("text") == text for r in readings):
        readings.append(entry)


def fuse(doc, result):
    if not result:
        return
    reread = result.get("reread") or {}
    detected = result.get("detected") or []
    if not reread and not detected:
        return
    lines = doc["spans"]

    def replace(s, v, score, new_box=None):
        s.setdefault("vision_text", s["text"])
        s.setdefault("vision_score", s["score"])
        if s.get("box") and "vision_box" not in s:
            s["vision_box"] = list(s["box"])
        _record_reading(s, "paddle-ocr-v6", v, score, new_box or s.get("box"))
        s.update(text=v, score=score, engine="paddle-ocr-v6")
        if new_box is not None:
            s["box"] = new_box

    for s in lines:
        if "original" in s:
            continue
        alt = reread.get(s["id"])
        if not alt or alt[1] < 0.65:
            continue
        text, score = alt
        _record_reading(s, "paddle-ocr-v6", text, score, s.get("box"))
        if text == s["text"]:
            continue
        s["alternative"] = text
        if not re.search(r"[一-鿿]", text):
            continue
        if (
            re.search(
                r"同志于20\d\d年|检查日期|报告时间|打印时间|法定代表人|信用代码|医院$|急诊报告|病情证明|诊断证明|临床印象|诊断意见|(?:处理|治疗)或建议",
                text,
            )
            or score >= 0.8
            and len(text) >= 4
            and score > (s.get("score") or 0) + 0.1
        ):
            replace(s, text, score)
    blind_regions = list(doc.get("blind_regions") or [])

    def _add_blind(idx_j, alt_item, reason):
        box = alt_item.get("box")
        if not (isinstance(box, (list, tuple)) and len(box) == 4 and box[2] > 0 and box[3] > 0):
            return
        # 若该框已被高置信度且有完整文字的 span 覆盖，则不误报为盲区
        if any(
            s.get("box")
            and overlap(s["box"], box) > 0.55
            and (s.get("score") is None or s.get("score") >= 0.72)
            and len(str(s.get("text") or "").strip()) >= 3
            for s in lines
        ):
            return
        if any(overlap(b.get("box") or [0, 0, 0, 0], box) > 0.65 for b in blind_regions):
            return
        blind_regions.append(
            dict(
                id=f"BR-{doc['id']}-{idx_j}",
                page=int(alt_item.get("page") or 0),
                box=[float(v) for v in box],
                raw_text=str(alt_item.get("text") or "").strip(),
                score=float(alt_item.get("score") or 0.0),
                reason=reason,
                engine="paddle-ocr-v6-det",
            )
        )

    for j, alt in enumerate(detected):
        text = str(alt.get("text") or "")
        score = float(alt.get("score") or 0.0)
        if score < 0.72 or len(text.strip()) < 3:
            _add_blind(
                j,
                alt,
                "OCR 检出疑似手写/模糊区域但未识别出可靠文字" if not text.strip() else f"OCR 检出低置信度/过短区域（{text.strip()[:12]}，score={score:.2f}）",
            )
            continue
        if not (
            re.search(r"[一-鿿]{2,}", text)
            or re.search(r"20[0-9]{2}年[0-9]{1,2}月[0-9]{1,2}日", text)
        ):
            _add_blind(j, alt, f"OCR 检出非标准文字区域（{text.strip()[:12]}）")
            continue
        near = [s for s in lines if s.get("box") and overlap(s["box"], alt["box"]) > 0.48]
        if any("original" in s or text == s["text"] for s in near):
            continue
        best = max(near, key=lambda s: overlap(s["box"], alt["box"]) * len(s["text"]), default=None)
        if best and len(best["text"]) >= 4 and len(text) >= 0.65 * len(best["text"]):
            if "同志于20" in best["text"] and "同志于20" in text:
                continue
            replace(best, text, alt["score"], new_box=alt["box"])
        else:
            lines.append(
                dict(
                    id=f"S-{doc['id']}-extra-{j}",
                    page=0,
                    origin="top-left",
                    engine="paddle-ocr-v6",
                    readings=[
                        dict(
                            engine="paddle-ocr-v6",
                            text=text,
                            score=alt["score"],
                            box=alt["box"],
                        )
                    ],
                    **alt,
                )
            )
    if doc.get("rotation") == 270:
        lines.sort(key=lambda s: 1 - s["box"][0] - s["box"][2] / 2)
    doc["text"][0] = "\n".join(s["text"] for s in lines)
    doc["page_records"][0]["span_count"] = len(lines)
    if blind_regions:
        doc["blind_regions"] = blind_regions
    doc["second_pass"] = True
    doc["second_pass_stats"] = {"reread": len(reread), "detected": len(detected), "blind_regions": len(blind_regions)}


def process(docs, root):
    tasks = []
    for d in docs:
        profile = d.get("profile")
        if d["pages"] != 1 or not profile:
            continue
        sid, n = d["refs"][0]
        path = root / sid / f"{n}.png"
        d["rotation"] = angle(d["spans"])
        if profile == "chat":
            chat_colors(d, path)
        if profile not in ("certificate", "report", "business") or d.get("second_pass") or d["ocr_ok"]:
            continue
        lines = [
            dict(id=s["id"], box=s["box"])
            for s in d["spans"]
            if s.get("box")
            and (
                profile != "business"
                or re.search("法定|代表人|信用代码|注册资本|成立日期|地址", s["text"])
            )
        ]
        tasks.append(
            dict(
                id=d["id"],
                path=str(path),
                turn=d["rotation"],
                detect=profile == "certificate",
                lines=lines,
            )
        )
    env_py = os.environ.get("FOLIO_OCR_PYTHON")
    if env_py:
        py = Path(env_py).expanduser()
    else:
        ext_py = user_data_root() / "extensions/.venv-ocr/bin/python"
        py = ext_py if (ext_py != BASE / "extensions/.venv-ocr/bin/python" and ext_py.exists()) else (BASE / ".venv-ocr/bin/python")
    if (
        not tasks
        or not py.exists()
        or not (Path.home() / ".paddlex/official_models/PP-OCRv6_medium_rec/inference.pdiparams").exists()
    ):
        return
    env = dict(
        os.environ,
        PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True",
        PADDLE_PDX_DISABLE_PIPELINE_MODELS_CHECK="True",
        VECLIB_MAXIMUM_THREADS="1",
        OMP_NUM_THREADS="1",
        HF_HUB_OFFLINE="1",
    )
    shards = _partition_tasks(tasks, _ocr_workers())
    results = {}
    if len(shards) <= 1:
        results = _run_paddle_shard(shards[0], py, env)
    else:
        with ThreadPoolExecutor(max_workers=len(shards)) as pool:
            futures = [pool.submit(_run_paddle_shard, shard, py, env) for shard in shards]
            for future in futures:
                results.update(future.result())
    for d in docs:
        data = results.get(d["id"])
        if data is not None:
            fuse(d, data)
