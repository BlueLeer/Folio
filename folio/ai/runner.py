"""本地离线大模型流式 JSONL 任务调度器。

单进程加载一次权重，每完成一个任务即输出一行 JSONL。
即使大卷触发总超时，已完成的任务结果全部保留，未完成任务安全回退到规则结果。
"""

import json
import os
import selectors
import subprocess
import time
from pathlib import Path

from folio.core.config import PROJECT_ROOT, user_data_root

BASE = PROJECT_ROOT


def _ai_python():
    env_py = os.environ.get("FOLIO_AI_PYTHON")
    if env_py and BASE == PROJECT_ROOT:
        return Path(env_py).expanduser()
    if BASE == PROJECT_ROOT:
        ext_py = user_data_root() / "extensions/.venv-ai/bin/python"
        if ext_py.exists():
            return ext_py
    return BASE / ".venv-ai/bin/python"


def model_path(override=None):
    raw = override or os.environ.get("LOCAL_AI_MODEL")
    if raw:
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (BASE / p)
    roots = []
    if BASE == PROJECT_ROOT:
        env_dir = os.environ.get("FOLIO_MODELS_DIR")
        if env_dir:
            roots.append(Path(env_dir).expanduser())
        udr = user_data_root()
        if udr != BASE:
            roots.append(udr / "models")
    roots.append(BASE / ".models")
    for root in roots:
        for name in ("qwen3-8b-4bit", "qwen"):
            cand = root / name
            if cand.is_dir() and any(cand.glob("*.safetensors")):
                return cand
    return BASE / ".models/qwen3-8b-4bit"


def available(model_dir=None):
    python = _ai_python()
    mp = model_path(model_dir)
    return python.exists() and mp.is_dir() and any(mp.glob("*.safetensors"))


def run_jobs(jobs, per_job_timeout=35.0, load_grace=60.0, total_timeout=None, model_dir=None, stats=None, on_progress=None):
    """流式运行一批本地推理任务，返回与 jobs 等长的 dict 列表（未完成/失败项为空 dict）。"""
    if not jobs or not available(model_dir):
        return [{} for _ in jobs]
    if callable(on_progress):
        try:
            on_progress(0, len(jobs))
        except Exception:
            pass
    python = _ai_python()
    mp = model_path(model_dir)
    if total_timeout is None:
        total_timeout = min(600.0, load_grace + len(jobs) * 14.0)
    results = [{} for _ in jobs]
    env = {
        **os.environ,
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "LOCAL_AI_MODEL": str(mp),
    }
    local_script = BASE / "folio/ai/local_ai.py"
    if not local_script.exists():
        local_script = BASE / "local_ai.py"
    cmd = [str(python), str(local_script), "--stream"]
    if stats is not None:
        cmd.append("--stats")
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        )
    except OSError:
        return results

    try:
        payload = json.dumps(jobs, ensure_ascii=False).encode("utf-8")
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(payload)
        proc.stdin.close()

        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ)
        start = time.monotonic()
        last_activity = start
        got_first = False
        buf = b""
        done = 0

        while done < len(jobs):
            now = time.monotonic()
            rem_total = total_timeout - (now - start)
            step_limit = per_job_timeout if got_first else load_grace
            rem_step = step_limit - (now - last_activity)
            wait = min(rem_total, rem_step)
            if wait <= 0:
                break
            events = sel.select(timeout=min(wait, 1.0))
            if not events:
                if proc.poll() is not None:
                    break
                continue
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                text = line.decode("utf-8", errors="ignore").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                idx = msg.get("idx")
                if isinstance(idx, int) and 0 <= idx < len(jobs):
                    res = msg.get("result")
                    if isinstance(res, dict):
                        results[idx] = res
                    if isinstance(stats, list):
                        stats.append(
                            {
                                "idx": idx,
                                "ok": bool(msg.get("ok")),
                                "sec": msg.get("sec"),
                                "load_sec": msg.get("load_sec"),
                                "peak_gb": msg.get("peak_gb"),
                            }
                        )
                    done += 1
                    got_first = True
                    last_activity = time.monotonic()
                    if callable(on_progress):
                        try:
                            on_progress(done, len(jobs))
                        except Exception:
                            pass
        sel.close()
    except OSError:
        pass
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                except OSError:
                    pass
    return results
