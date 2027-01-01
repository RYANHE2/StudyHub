"""Who may see and change a file. Every file route goes through get_file()."""
from flask import abort, g
from sqlalchemy import or_

from .models import File, Membership, Share, db

LEVELS = {None: 0, "view": 1, "edit": 2, "owner": 3}


def visible_files(user):
    """Files the user owns or that are shared with one of their groups."""
    shared = (
        db.select(Share.file_id)
        .join(Membership, Membership.group_id == Share.group_id)
        .where(Membership.user_id == user.id)
    )
    return db.select(File).where(
        File.deleted_at.is_(None), or_(File.owner_id == user.id, File.id.in_(shared))
    )


def access_level(user, file):
    if file.owner_id == user.id:
        return "owner"
    granted = db.session.scalars(
        db.select(Share.permission)
        .join(Membership, Membership.group_id == Share.group_id)
        .where(Share.file_id == file.id, Membership.user_id == user.id)
    ).all()
    return "edit" if "edit" in granted else "view" if granted else None


def get_file(file_id, need="view", deleted=False):
    """Load a file or stop. Files the user cannot see look like missing ones."""
    file = db.session.get(File, file_id)
    level = access_level(g.user, file) if file else None
    if level is None or (file.deleted_at is not None) != deleted:
        abort(404, "This file does not exist or is not shared with you.")
    if LEVELS[level] < LEVELS[need]:
        abort(403, "You do not have permission to change this file.")
    return file
