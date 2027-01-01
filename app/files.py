import re
import uuid

from flask import (Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template,
                   request, url_for)
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from .audit import record
from .auth import login_required
from .models import (File, FileTag, FileVersion, Group, Membership, Share, User, db, utcnow)
from .permissions import access_level, get_file, visible_files

bp = Blueprint("files", __name__)

MAX_BYTES = 20 * 1024 * 1024
PAGE_SIZE = 20
COMPLETE_SECONDS = 3600  # a slow upload may outlast the 5-minute link it started with
TYPES = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "txt": "text/plain",
    "md": "text/markdown",
    "csv": "text/csv",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}


def storage():
    return current_app.extensions["storage"]


def clean_name(raw):
    """Return (name, mime type), or stop if the name or type is not allowed."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(raw or "")).replace("\\", "/").rsplit("/", 1)[-1].strip()
    stem, dot, extension = name.rpartition(".")
    if not stem or not dot or extension.lower() not in TYPES:
        abort(400, "This file type is not allowed. Use: " + ", ".join(TYPES) + ".")
    if len(name) > 255:
        abort(400, "The file name is too long.")
    return name, TYPES[extension.lower()]


def parse_tags(raw):
    tags = sorted({t.strip().lower() for t in str(raw or "").split(",") if t.strip()})
    if len(tags) > 10 or any(len(t) > 30 for t in tags):
        abort(400, "Use at most 10 tags of up to 30 characters each.")
    return tags


# --- Browsing -----------------------------------------------------------------

@bp.get("/")
@login_required
def index():
    query = request.args.get("q", "").strip()[:100]
    statement = visible_files(g.user)
    if query:
        statement = statement.join(User, User.id == File.owner_id).where(or_(
            File.name.contains(query, autoescape=True),
            User.name.contains(query, autoescape=True),
            File.id.in_(db.select(FileTag.file_id).where(
                FileTag.tag.startswith(query.lower(), autoescape=True))),
        ))
    statement = statement.options(
        selectinload(File.owner), selectinload(File.tags), selectinload(File.versions),
    ).order_by(File.updated_at.desc(), File.id.desc())
    page = db.paginate(statement, per_page=PAGE_SIZE, max_per_page=PAGE_SIZE, error_out=False)
    return render_template("files.html", page=page, q=query, extensions=list(TYPES))


@bp.get("/files/<int:file_id>")
@login_required
def detail(file_id):
    file = get_file(file_id)
    my_groups = db.session.scalars(
        db.select(Group).join(Membership).where(Membership.user_id == g.user.id).order_by(Group.name)
    ).all()
    # Someone else's view must not reveal groups they do not belong to.
    mine = {group.id for group in my_groups}
    level = access_level(g.user, file)
    shares = [s for s in file.shares if level == "owner" or s.group_id in mine]
    return render_template("file.html", file=file, level=level, shares=shares,
                           my_groups=my_groups, extensions=list(TYPES))


@bp.get("/files/<int:file_id>/download")
@login_required
def download(file_id):
    file = get_file(file_id)
    number = request.args.get("version", type=int)
    version = file.versions[0] if number is None else next(
        (v for v in file.versions if v.version_no == number), None)
    if version is None:
        abort(404, "This version does not exist.")
    record("download", f"{file.name} v{version.version_no}", file)
    db.session.commit()
    return redirect(storage().download_url(file.s3_key, version.s3_version_id, file.name))


# --- Uploading: the browser asks for a link, sends the file to S3, then confirms --

def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="upload")


@bp.post("/api/uploads")
@login_required
def start_upload():
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, "Send a JSON object.")
    name, mime_type = clean_name(data.get("name"))
    size = data.get("size")
    if not isinstance(size, int) or not 0 < size <= MAX_BYTES:
        abort(400, "Files must be between 1 byte and 20 MB.")
    file_id = data.get("file_id")
    if file_id is None:
        key = f"uploads/{uuid.uuid4().hex}"
    else:
        file = get_file(_as_id(file_id), need="edit")
        if file.mime_type != mime_type:
            abort(400, "A new version must have the same file type as the original.")
        key, file_id, name = file.s3_key, file.id, file.name
    upload_id = uuid.uuid4().hex
    token = _serializer().dumps({
        "user": g.user.id, "file": file_id, "key": key, "upload": upload_id,
        "name": name, "mime": mime_type, "tags": parse_tags(data.get("tags")),
    })
    form = storage().upload_form(key, mime_type, upload_id, MAX_BYTES)
    return jsonify(url=form["url"], fields=form["fields"], token=token)


def _as_id(value):
    if not isinstance(value, int) or isinstance(value, bool):
        abort(400, "The file id must be a number.")
    return value


@bp.post("/api/uploads/complete")
@login_required
def complete_upload():
    data = request.get_json()
    try:
        upload = _serializer().loads(str(data["token"]), max_age=COMPLETE_SECONDS)
    except (BadSignature, KeyError, TypeError):
        abort(400, "This upload has expired. Please try again.")
    if upload["user"] != g.user.id:
        abort(403, "This upload belongs to another account.")

    # Access is checked again, because it may have been removed since the start.
    file = get_file(upload["file"], need="edit") if upload["file"] else None
    done = db.session.scalar(db.select(FileVersion).filter_by(upload_id=upload["upload"]))
    if done:  # a repeated request after a network error
        return jsonify(url=url_for("files.detail", file_id=done.file_id))

    stored = storage().find_upload(upload["key"], upload["upload"])
    if stored is None:
        abort(409, "The file has not reached storage. Please try again.")
    if not 0 < stored["ContentLength"] <= MAX_BYTES or stored["ContentType"] != upload["mime"]:
        abort(400, "The stored file does not match the one you described.")

    if file is None:
        file = File(owner_id=g.user.id, name=upload["name"], mime_type=upload["mime"],
                    s3_key=upload["key"], tags=[FileTag(tag=t) for t in upload["tags"]])
        db.session.add(file)
    try:
        db.session.flush()
        version = _add_version(file, stored, upload["upload"])
        record("upload", f"{file.name} v{version.version_no}", file)
        db.session.commit()
    except IntegrityError:
        # The same confirmation arrived twice at once and the other one won.
        db.session.rollback()
        done = db.session.scalar(db.select(FileVersion).filter_by(upload_id=upload["upload"]))
        if done is None:
            raise
        return jsonify(url=url_for("files.detail", file_id=done.file_id))
    return jsonify(url=url_for("files.detail", file_id=file.id)), 201


def _add_version(file, stored, upload_id):
    # Lock the file row so that two uploads cannot take the same number.
    db.session.execute(db.select(File.id).where(File.id == file.id).with_for_update())
    latest = db.session.scalar(
        db.select(FileVersion.version_no).where(FileVersion.file_id == file.id)
        .order_by(FileVersion.version_no.desc()).limit(1).with_for_update()
    )
    version = FileVersion(
        file_id=file.id, version_no=(latest or 0) + 1, s3_version_id=stored["VersionId"],
        upload_id=upload_id, etag=stored["ETag"].strip('"'),
        size_bytes=stored["ContentLength"], uploaded_by=g.user.id,
    )
    db.session.add(version)
    file.updated_at = utcnow()
    db.session.flush()
    return version


# --- Changing -----------------------------------------------------------------

def _back(file):
    return redirect(url_for("files.detail", file_id=file.id))


@bp.post("/files/<int:file_id>/versions/<int:number>/restore")
@login_required
def restore_version(file_id, number):
    file = get_file(file_id, need="edit")
    old = next((v for v in file.versions if v.version_no == number), None)
    if old is None:
        abort(404, "This version does not exist.")
    upload_id = uuid.uuid4().hex
    stored = storage().copy_version(file.s3_key, old.s3_version_id, file.mime_type, upload_id)
    version = _add_version(file, stored, upload_id)
    record("restore_version", f"{file.name} v{number} as v{version.version_no}", file)
    db.session.commit()
    flash(f"Version {number} is now the current version.")
    return _back(file)


@bp.post("/files/<int:file_id>/edit")
@login_required
def edit(file_id):
    file = get_file(file_id, need="edit")
    name, mime_type = clean_name(request.form.get("name"))
    if mime_type != file.mime_type:
        abort(400, "Keep the same file extension when renaming.")
    wanted = parse_tags(request.form.get("tags"))
    current = {t.tag: t for t in file.tags}
    file.tags = [current.get(t) or FileTag(tag=t) for t in wanted]
    file.name = name
    file.updated_at = utcnow()
    record("edit", name, file)
    db.session.commit()
    flash("Changes saved.")
    return _back(file)


@bp.post("/files/<int:file_id>/share")
@login_required
def share(file_id):
    file = get_file(file_id, need="owner")
    permission = request.form.get("permission")
    if permission not in ("view", "edit"):
        abort(400, "Choose view or edit access.")
    member = db.session.get(Membership, (request.form.get("group_id", 0, type=int), g.user.id))
    if member is None:
        abort(400, "You can only share with a group you belong to.")
    existing = db.session.get(Share, (file.id, member.group_id))
    if existing:
        existing.permission = permission
    else:
        db.session.add(Share(file_id=file.id, group_id=member.group_id, permission=permission))
    record("share", f"{file.name} with {member.group.name} ({permission})", file)
    db.session.commit()
    flash(f"Shared with {member.group.name}.")
    return _back(file)


@bp.post("/files/<int:file_id>/unshare/<int:group_id>")
@login_required
def unshare(file_id, group_id):
    file = get_file(file_id, need="owner")
    existing = db.session.get(Share, (file.id, group_id))
    if existing:
        record("unshare", f"{file.name} from {existing.group.name}", file)
        db.session.delete(existing)
        db.session.commit()
    return _back(file)


@bp.post("/files/<int:file_id>/delete")
@login_required
def delete(file_id):
    file = get_file(file_id, need="owner")
    file.deleted_at = utcnow()
    record("delete", file.name, file)
    db.session.commit()
    flash(f"{file.name} was moved to the bin.")
    return redirect(url_for("files.index"))


@bp.get("/bin")
@login_required
def deleted():
    files = db.session.scalars(
        db.select(File).where(File.owner_id == g.user.id, File.deleted_at.is_not(None))
        .order_by(File.deleted_at.desc())
    ).all()
    return render_template("bin.html", files=files)


@bp.post("/files/<int:file_id>/undelete")
@login_required
def undelete(file_id):
    file = get_file(file_id, need="owner", deleted=True)
    file.deleted_at = None
    record("undelete", file.name, file)
    db.session.commit()
    flash(f"{file.name} was restored.")
    return _back(file)
