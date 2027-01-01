from flask import Blueprint, current_app, jsonify

from .models import db

bp = Blueprint("health", __name__, url_prefix="/health")


@bp.get("")
def shallow():
    """For the load balancer. It ignores S3 and the database on purpose, so that
    a short database outage does not make the group replace every instance."""
    return jsonify(status="ok", instance=current_app.config["INSTANCE_ID"])


@bp.get("/deep")
def deep():
    """For monitoring and tests: can this instance reach the database and S3?"""
    result = {"instance": current_app.config["INSTANCE_ID"]}
    healthy = True
    try:
        db.session.execute(db.text("SELECT 1"))
        result["database"] = "ok"
        if db.engine.dialect.name == "mysql":
            row = db.session.execute(db.text("SHOW STATUS LIKE 'Ssl_cipher'")).first()
            result["database_tls_cipher"] = row[1] if row else ""
    except Exception:
        current_app.logger.exception("deep health check: database failed")
        result["database"] = "error"
        healthy = False
    try:
        current_app.extensions["storage"].check()
        result["storage"] = "ok"
    except Exception:
        current_app.logger.exception("deep health check: storage failed")
        result["storage"] = "error"
        healthy = False
    return jsonify(status="ok" if healthy else "error", **result), 200 if healthy else 503
