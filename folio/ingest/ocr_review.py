"""Secondary local read of difficult photographs. Called once per batch, never changes source images."""

import sys
import json
from pathlib import Path

import cv2
from paddleocr import PaddleOCR, TextRecognition

home = Path.home() / ".paddlex/official_models"
det, rec = ["PP-OCRv6_medium_" + n for n in ("det", "rec")]
options = dict(device="cpu", cpu_threads=1, enable_mkldnn=False)
engine = reader = None


def read(task):
    global engine, reader
    im = cv2.imread(task["path"])
    if im is None:
        return {}
    H, W = im.shape[:2]
    vertical = task["turn"] == 270
    # Re-read existing regions as well as detecting handwriting: a full-page detector
    # sometimes misses a date where the baseline crosses the handwriting.
    if reader is None:
        reader = TextRecognition(model_dir=str(home / rec), model_name=rec, **options)
    crops = []
    ids = []
    for line in task["lines"]:
        x, y, w, h = line["box"]
        mx, my = (0.05 * w, 0.01) if vertical else (0.01, 0.12 * h)
        crop = im[
            max(0, int((y - my) * H)) : int((y + h + my) * H),
            max(0, int((x - mx) * W)) : int((x + w + mx) * W),
        ]
        if not crop.size:
            continue
        if vertical:
            crop = cv2.rotate(crop, cv2.ROTATE_90_COUNTERCLOCKWISE)
        crops.append(crop)
        ids.append(line["id"])
    reread = {}
    if crops:
        for index, r in zip(ids, reader.predict(crops, batch_size=4)):
            reread[index] = [r["rec_text"], round(float(r["rec_score"]), 3)]
    detected = []
    if task["detect"]:
        if engine is None:
            engine = PaddleOCR(
                text_detection_model_dir=str(home / det),
                text_detection_model_name=det,
                text_recognition_model_dir=str(home / rec),
                text_recognition_model_name=rec,
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                **options,
            )
        if vertical:
            im = cv2.rotate(im, cv2.ROTATE_90_COUNTERCLOCKWISE)
        r = next(iter(engine.predict(im)))
        for s, score, b in zip(r["rec_texts"], r["rec_scores"], r["rec_boxes"]):
            if not s.strip() or score < 0.65:
                continue
            l, t, right, bot = map(int, b)
            box = (
                [1 - bot / W, l / H, (bot - t) / W, (right - l) / H]
                if vertical
                else [l / W, t / H, (right - l) / W, (bot - t) / H]
            )
            detected.append(dict(text=s.strip(), score=round(float(score), 3), box=box))
    return dict(reread=reread, detected=detected)


for task in json.load(sys.stdin):
    try:
        result = read(task)
    except Exception:
        result = {}
    print(json.dumps([task["id"], result]), flush=True)
