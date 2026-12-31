"""Flask 应用工厂：安全拦截、响应头、全局错误处理与分域 Blueprint 注册。"""

from flask import Flask, abort, request

from folio.core import store
from folio.core.config import PROJECT_ROOT
from folio.web.routes_cases import bp as cases_bp
from folio.web.routes_classic import bp as classic_bp
from folio.web.routes_deliverables import bp as deliverables_bp
from folio.web.routes_facts import bp as facts_bp
from folio.web.routes_reading import bp as reading_bp
from folio.web.routes_trust import bp as trust_bp


def create_app():
    flask_app = Flask(
        "app",
        static_folder=str(PROJECT_ROOT / "static"),
        static_url_path="/static",
    )
    flask_app.config["MAX_CONTENT_LENGTH"] = 80 * 1024**2

    @flask_app.before_request
    def local():
        port = store.PORT
        if request.host not in [f"127.0.0.1:{port}", f"localhost:{port}", "localhost"]:
            abort(403)
        if request.method == "POST" and (
            request.headers.get("X-Case") != "local"
            or request.headers.get("Origin", request.host_url.rstrip("/")) != request.host_url.rstrip("/")
        ):
            abort(403)

    @flask_app.after_request
    def no_cache(r):
        r.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'",
            }
        )
        return r

    @flask_app.errorhandler(413)
    def big(e):
        return {"error": "单批上传超出大小限制（请分批导入）"}, 413

    @flask_app.errorhandler(ValueError)
    def bad(e):
        return {"error": str(e)}, 400

    flask_app.register_blueprint(cases_bp)
    flask_app.register_blueprint(reading_bp)
    flask_app.register_blueprint(facts_bp)
    flask_app.register_blueprint(trust_bp)
    flask_app.register_blueprint(deliverables_bp)
    flask_app.register_blueprint(classic_bp)
    return flask_app
