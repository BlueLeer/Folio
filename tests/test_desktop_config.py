"""macOS 桌面端只读代码根（APP_ROOT）与用户可写数据根（USER_DATA_ROOT）路径解析回归测试。"""

import os
import sys as _sys
from pathlib import Path as _Path
from tempfile import TemporaryDirectory
from unittest import mock

_ROOT = str(_Path(__file__).resolve().parents[1])
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

from folio.core import config
from folio.ai import runner as ai_runner


def test_user_data_root_and_vision_binary_resolution():
    with TemporaryDirectory() as td:
        tmp = _Path(td)
        # 1) 默认回退到 PROJECT_ROOT
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FOLIO_USER_DATA", None)
            os.environ.pop("FOLIO_VISION_BIN", None)
            assert config.user_data_root() == config.PROJECT_ROOT

        # 2) 桌面模式 FOLIO_USER_DATA 指向 Application Support
        app_support = tmp / "Application Support/Folio"
        with mock.patch.dict(os.environ, {"FOLIO_USER_DATA": str(app_support)}):
            assert config.user_data_root() == app_support.resolve()

        # 3) FOLIO_VISION_BIN 显式优先
        custom_vision = tmp / "custom_vision"
        with mock.patch.dict(os.environ, {"FOLIO_VISION_BIN": str(custom_vision)}):
            assert config.vision_binary() == custom_vision

        # 4) .app/Contents/Resources -> 自动回查 .app/Contents/MacOS/vision
        bundle_res = tmp / "Folio.app/Contents/Resources"
        bundle_macos = tmp / "Folio.app/Contents/MacOS"
        bundle_res.mkdir(parents=True)
        bundle_macos.mkdir(parents=True)
        bundle_vision = bundle_macos / "vision"
        bundle_vision.write_bytes(b"bin")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FOLIO_VISION_BIN", None)
            assert config.vision_binary(bundle_res) == bundle_vision

        # 5) 桌面外置模型目录优先于项目目录
        models_dir = app_support / "models/qwen3-8b-4bit"
        models_dir.mkdir(parents=True)
        (models_dir / "model.safetensors").write_bytes(b"weights")
        with mock.patch.dict(os.environ, {"FOLIO_USER_DATA": str(app_support)}, clear=False):
            os.environ.pop("LOCAL_AI_MODEL", None)
            os.environ.pop("FOLIO_MODELS_DIR", None)
            assert ai_runner.model_path() == models_dir.resolve()


if __name__ == "__main__":
    test_user_data_root_and_vision_binary_resolution()
    print("PASS test_desktop_config")
