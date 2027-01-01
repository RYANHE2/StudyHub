import json
import logging
import sys
import time

from flask import Flask, g, jsonify, redirect, render_template, request, url_for
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import load_config
from .models import db
from .storage import Storage

csrf = CSRFProtect()
migrate = Migrate()


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "message": record.getMessage(),
            **getattr(record, "fields", {}),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def _configure_logging(app):
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    app.logger.handlers = [handler]
    app.logger.propagate = False
    app.logger.setLevel(logging.INFO)


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(config if config is not None else load_config())
    _configure_logging(app)

    hops = app.config.get("PROXY_HOPS", 0)
    if hops:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=1)

    db.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)
    app.extensions["storage"] = Storage(
        bucket=app.config["S3_BUCKET"],
        region=app.config["AWS_REGION"],
        endpoint_url=app.config.get("S3_ENDPOINT_URL"),
    )

    from . import admin, auth, cli, files, groups, health

    for module in (admin, auth, files, groups, health):
        app.register_blueprint(module.bp)
    cli.register(app)

    _register_hooks(app)
    _register_errors(app)
    app.jinja_env.filters["filesize"] = _filesize
    return app


def _filesize(size):
    for unit in ("B", "KB", "MB"):
        if size < 1024 or unit == "MB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


def _register_hooks(app):
    csp = "; ".join([
        "default-src 'self'",
        "connect-src 'self' " + " ".join(app.extensions["storage"].origins()),
        "object-src 'none'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ])

    @app.before_request
    def start_timer():
        g.started = time.perf_counter()

    @app.after_request
    def finish(response):
        response.headers["Content-Security-Policy"] = csp
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        # Health checks arrive every few seconds from each zone; log only failures.
        if request.endpoint not in ("static", "health.shallow") or response.status_code >= 400:
            user = g.get("user")
            app.logger.info("request", extra={"fields": {
                "method": request.method,
                "path": request.path,
                "status": response.status_code,
                "ms": round((time.perf_counter() - g.get("started", time.perf_counter())) * 1000, 1),
                "user_id": user.id if user else None,
                "ip": request.remote_addr,
                "instance": app.config.get("INSTANCE_ID"),
            }})
        return response

    @app.context_processor
    def shared_values():
        return {"user": g.get("user"), "instance_id": app.config.get("INSTANCE_ID")}


def _register_errors(app):
    def respond(code, message):
        if request.path.startswith("/api/"):
            return jsonify(error=message), code
        return render_template("error.html", code=code, message=message), code

    @app.errorhandler(CSRFError)
    def csrf_error(error):
        app.logger.warning("csrf rejected: %s", error.description)
        return respond(400, "Your form has expired or your browser did not send its security "
                            "cookie. Reload the page and try again.")

    @app.errorhandler(HTTPException)
    def http_error(error):
        if error.code == 401 and not request.path.startswith("/api/"):
            target = request.full_path.rstrip("?") if request.method == "GET" else None
            return redirect(url_for("auth.login", next=target))
        return respond(error.code, error.description)

    @app.errorhandler(Exception)
    def unexpected(error):
        db.session.rollback()
        app.logger.exception("unhandled error")
        return respond(500, "Something went wrong on our side. Please try again.")
