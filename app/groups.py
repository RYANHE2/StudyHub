import secrets

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from .audit import record
from .auth import login_required
from .models import File, Group, Membership, Share, db

bp = Blueprint("groups", __name__, url_prefix="/groups")


def get_group(group_id, owner=False):
    member = db.session.get(Membership, (group_id, g.user.id))
    if member is None:
        abort(404, "This group does not exist or you are not a member.")
    if owner and member.group.owner_id != g.user.id:
        abort(403, "Only the group owner can do this.")
    return member.group


@bp.get("")
@login_required
def index():
    groups = db.session.scalars(
        db.select(Group).join(Membership).where(Membership.user_id == g.user.id).order_by(Group.name)
    ).all()
    return render_template("groups.html", groups=groups)


@bp.post("")
@login_required
def create():
    name = request.form.get("name", "").strip()
    if not name or len(name) > 80:
        abort(400, "Enter a group name of up to 80 characters.")
    group = Group(name=name, owner_id=g.user.id, join_code=secrets.token_hex(5),
                  members=[Membership(user_id=g.user.id)])
    db.session.add(group)
    record("group_create", name)
    db.session.commit()
    return redirect(url_for("groups.detail", group_id=group.id))


@bp.post("/join")
@login_required
def join():
    code = request.form.get("code", "").strip().lower()
    group = db.session.scalar(db.select(Group).filter_by(join_code=code))
    if group is None:
        flash("No group uses this join code.", "error")
        return redirect(url_for("groups.index"))
    group_id, name = group.id, group.name
    if db.session.get(Membership, (group_id, g.user.id)) is None:
        db.session.add(Membership(group_id=group_id, user_id=g.user.id))
        record("group_join", name)
        try:
            db.session.commit()
        except IntegrityError:  # a double click: already joined
            db.session.rollback()
    return redirect(url_for("groups.detail", group_id=group_id))


@bp.get("/<int:group_id>")
@login_required
def detail(group_id):
    group = get_group(group_id)
    shares = db.session.scalars(
        db.select(Share).join(File).where(Share.group_id == group.id, File.deleted_at.is_(None))
        .order_by(File.name)
    ).all()
    return render_template("group.html", group=group, shares=shares)


@bp.post("/<int:group_id>/remove/<int:user_id>")
@login_required
def remove(group_id, user_id):
    """Leave a group, or remove a member as its owner."""
    group = get_group(group_id, owner=user_id != g.user.id)
    if user_id == group.owner_id:
        abort(400, "The owner cannot leave. Delete the group instead.")
    member = db.session.get(Membership, (group.id, user_id))
    if member is None:
        abort(404, "This person is not in the group.")
    # Their files leave with them.
    for share in list(group.shares):
        if share.file.owner_id == user_id:
            db.session.delete(share)
    record("group_remove", f"{member.user.name} from {group.name}")
    db.session.delete(member)
    db.session.commit()
    if user_id == g.user.id:
        return redirect(url_for("groups.index"))
    return redirect(url_for("groups.detail", group_id=group.id))


@bp.post("/<int:group_id>/delete")
@login_required
def delete(group_id):
    group = get_group(group_id, owner=True)
    record("group_delete", group.name)
    db.session.delete(group)
    db.session.commit()
    flash("Group deleted. Its files still belong to the people who uploaded them.")
    return redirect(url_for("groups.index"))
