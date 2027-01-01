from flask import g, request

from .models import AuditLog, db


def record(action, detail="", file=None, user=None):
    """Add an audit row to the current transaction; the caller commits."""
    actor = user or g.get("user")
    db.session.add(AuditLog(
        user_id=actor.id if actor else None,
        action=action,
        file_id=file.id if file else None,
        detail=detail[:300],
        ip=request.remote_addr,
    ))
