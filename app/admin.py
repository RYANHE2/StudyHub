from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy.orm import selectinload

from .audit import record
from .auth import admin_required
from .models import AuditLog, User, db

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.get("/users")
@admin_required
def users():
    page = db.paginate(db.select(User).order_by(User.id), per_page=50, max_per_page=50, error_out=False)
    return render_template("admin_users.html", page=page)


@bp.post("/users/<int:user_id>")
@admin_required
def update_user(user_id):
    user = db.session.get(User, user_id) or abort(404, "This user does not exist.")
    # Administrators cannot change themselves, so one always remains.
    if user.id == g.user.id:
        abort(400, "You cannot change your own account here.")
    action = request.form.get("action")
    if action == "enable":
        user.is_active = True
    elif action == "disable":
        user.is_active = False
    elif action == "make_admin":
        user.role = "admin"
    elif action == "make_student":
        user.role = "student"
    else:
        abort(400, "Unknown action.")
    record("admin_" + action, user.email)
    db.session.commit()
    flash(f"{user.name} was updated.")
    return redirect(url_for("admin.users"))


@bp.get("/audit")
@admin_required
def audit():
    statement = db.select(AuditLog).options(selectinload(AuditLog.user)).order_by(AuditLog.id.desc())
    page = db.paginate(statement, per_page=50, max_per_page=50, error_out=False)
    return render_template("admin_audit.html", page=page)
