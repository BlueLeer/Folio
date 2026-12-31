"""理卷 · Folio 本地服务入口。"""

from pathlib import Path
import sys
import types

from folio.classic import pack as pack_mod
from folio.core import store
from folio.core.config import PROJECT_ROOT as BASE
from folio.web import create_app
from folio.web.helpers import import_workers as _import_workers
from folio.web.helpers import run_ingest_pipeline as _run_ingest_pipeline

PORT = store.PORT
ROOT = store.ROOT
load = store.load
save = store.save
view = store.view
summary = store.summary
_case_lock = store.case_lock
app = create_app()


class _AppModule(types.ModuleType):
    """保持 `app.ROOT` 与 `folio.core.store.ROOT` 同步，兼容测试直接赋值与 mock.patch.object。"""

    def __getattribute__(self, name):
        if name == "ROOT":
            return store.ROOT
        return super().__getattribute__(name)

    def __setattr__(self, name, value):
        if name == "ROOT":
            value = Path(value)
            store.ROOT = value
        super().__setattr__(name, value)


if __name__ != "__main__":
    sys.modules[__name__].__class__ = _AppModule


if __name__ == "__main__":
    app.run("127.0.0.1", port=store.PORT, threaded=True)
