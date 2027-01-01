from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import MetaData

db = SQLAlchemy(metadata=MetaData(naming_convention={
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s",
    "pk": "pk_%(table_name)s",
}))


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(254), nullable=False, unique=True)
    name = db.Column(db.String(80), nullable=False, index=True)
    password_hash = db.Column(db.String(60), nullable=False)
    role = db.Column(db.String(10), nullable=False, default="student")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    @property
    def is_admin(self):
        return self.role == "admin"


class Group(db.Model):
    __tablename__ = "study_groups"  # GROUPS is a reserved word in MySQL 8
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    join_code = db.Column(db.String(16), nullable=False, unique=True)
    owner_id = db.Column(db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    owner = db.relationship("User")
    members = db.relationship("Membership", cascade="all, delete-orphan", back_populates="group")
    shares = db.relationship("Share", cascade="all, delete-orphan", back_populates="group")


class Membership(db.Model):
    __tablename__ = "group_members"
    group_id = db.Column(db.ForeignKey("study_groups.id"), primary_key=True)
    user_id = db.Column(db.ForeignKey("users.id"), primary_key=True, index=True)
    joined_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    group = db.relationship("Group", back_populates="members")
    user = db.relationship("User")


class File(db.Model):
    __tablename__ = "files"
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.ForeignKey("users.id"), nullable=False, index=True)
    name = db.Column(db.String(255), nullable=False, index=True)
    mime_type = db.Column(db.String(100), nullable=False)
    s3_key = db.Column(db.String(100), nullable=False, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    deleted_at = db.Column(db.DateTime)
    owner = db.relationship("User")
    versions = db.relationship("FileVersion", back_populates="file",
                               order_by="FileVersion.version_no.desc()")
    tags = db.relationship("FileTag", cascade="all, delete-orphan", order_by="FileTag.tag")
    shares = db.relationship("Share", cascade="all, delete-orphan", back_populates="file")


class FileVersion(db.Model):
    __tablename__ = "file_versions"
    __table_args__ = (db.UniqueConstraint("file_id", "version_no"),)
    id = db.Column(db.Integer, primary_key=True)
    file_id = db.Column(db.ForeignKey("files.id"), nullable=False)
    version_no = db.Column(db.Integer, nullable=False)
    s3_version_id = db.Column(db.String(1024), nullable=False)
    upload_id = db.Column(db.String(32), nullable=False, unique=True)
    etag = db.Column(db.String(64), nullable=False)
    size_bytes = db.Column(db.Integer, nullable=False)
    uploaded_by = db.Column(db.ForeignKey("users.id"), nullable=False)
    uploaded_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    file = db.relationship("File", back_populates="versions")
    uploader = db.relationship("User")


class FileTag(db.Model):
    __tablename__ = "file_tags"
    file_id = db.Column(db.ForeignKey("files.id"), primary_key=True)
    tag = db.Column(db.String(30), primary_key=True, index=True)


class Share(db.Model):
    __tablename__ = "shares"
    file_id = db.Column(db.ForeignKey("files.id"), primary_key=True)
    group_id = db.Column(db.ForeignKey("study_groups.id"), primary_key=True, index=True)
    permission = db.Column(db.String(4), nullable=False)  # "view" or "edit"
    file = db.relationship("File", back_populates="shares")
    group = db.relationship("Group", back_populates="shares")


class AuditLog(db.Model):
    __tablename__ = "audit_log"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.ForeignKey("users.id"), index=True)
    action = db.Column(db.String(30), nullable=False)
    # Not a foreign key: log rows outlive whatever they describe.
    file_id = db.Column(db.Integer, index=True)
    detail = db.Column(db.String(300), nullable=False, default="")
    ip = db.Column(db.String(45))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    user = db.relationship("User")
