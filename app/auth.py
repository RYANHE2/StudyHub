import re
from functools import wraps

import bcrypt
from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError

from .audit import record
from .models import User, db

bp = Blueprint("auth", __name__)

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# Checked when an email is unknown, so both failures take the same time.
DUMMY_HASH = bcrypt.hashpw(b"unused", bcrypt.gensalt(12))


def hash_password(password):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(12)).decode()


def validate_account(name, email, password):
    if not name or len(name) > 80:
        return "Enter a name of up to 80 characters."
    if len(email) > 254 or not EMAIL.fullmatch(email):
        return "Enter a valid email address."
    # bcrypt only accepts 72 bytes.
    if len(password) < 8 or len(password.encode()) > 72:
        return "Use a password between 8 and 72 characters long."
    return None


@bp.before_app_request
def load_user():
    g.user = None
    user_id = session.get("user_id")
    if user_id is not None:
        user = db.session.get(User, user_id)
        if user and user.is_active:
            g.user = user
        else:
            session.clear()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            abort(401, "Please log in.")
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not g.user.is_admin:
            abort(403, "Only administrators can open this page.")
        return view(*args, **kwargs)
    return wrapped


def _safe_next(target):
    """Only follow redirects to a path on this site."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("files.index")


def _start_session(user):
    session.clear()
    session["user_id"] = user.id
    session.permanent = True


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        return render_template("register.html")
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    error = validate_account(name, email, password)
    if error is None:
        user = User(name=name, email=email, password_hash=hash_password(password))
        db.session.add(user)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            error = "An account with this email already exists."
        else:
            record("register", user=user)
            db.session.commit()
            _start_session(user)
            return redirect(url_for("files.index"))
    flash(error, "error")
    return render_template("register.html", name=name, email=email), 400


@bp.route("/login", methods=["GET", "POST"])
def login():
    target = request.values.get("next", "")
    if request.method == "GET":
        return render_template("login.html", next=target)
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "").encode()
    user = db.session.scalar(db.select(User).filter_by(email=email))
    stored = user.password_hash.encode() if user else DUMMY_HASH
    matches = len(password) <= 72 and bcrypt.checkpw(password, stored)
    if user and matches and user.is_active:
        record("login", user=user)
        db.session.commit()
        _start_session(user)
        return redirect(_safe_next(target))
    record("login_failed", user=user)
    db.session.commit()
    flash("The email or password is incorrect, or the account is disabled.", "error")
    return render_template("login.html", email=email, next=target), 400


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
