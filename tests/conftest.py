import os

import boto3
import pytest
import requests
from moto.server import ThreadedMotoServer

os.environ.update(AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test", AWS_DEFAULT_REGION="us-east-1")

from app import auth, create_app  # noqa: E402
from app.models import db  # noqa: E402

BUCKET = "studyhub-test"


@pytest.fixture(scope="session")
def s3_url():
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0)
    server.start()
    host, port = server.get_host_and_port()
    url = f"http://{host}:{port}"
    s3 = boto3.client("s3", endpoint_url=url)
    s3.create_bucket(Bucket=BUCKET)
    s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
    yield url
    server.stop()


@pytest.fixture
def app(s3_url, monkeypatch):
    """Uses SQLite, or the empty MySQL database named in TEST_DATABASE_URL."""
    monkeypatch.setattr(auth.bcrypt, "gensalt", lambda rounds, real=auth.bcrypt.gensalt: real(4))
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test",
        "SQLALCHEMY_DATABASE_URI": os.environ.get("TEST_DATABASE_URL", "sqlite://"),
        "WTF_CSRF_ENABLED": False,
        "AWS_REGION": "us-east-1",
        "S3_BUCKET": BUCKET,
        "S3_ENDPOINT_URL": s3_url,
        "INSTANCE_ID": "i-test",
    })
    with app.app_context():
        db.create_all()
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()
        db.engine.dispose()


class Person:
    """A logged-in browser."""

    def __init__(self, app, name):
        self.name = name
        self.email = f"{name.lower()}@example.com"
        self.http = app.test_client()
        response = self.http.post("/register", data={
            "name": name, "email": self.email, "password": "password-1"})
        assert response.status_code == 302

    def start(self, name="notes.pdf", size=5, **extra):
        return self.http.post("/api/uploads", json={"name": name, "size": size, **extra})

    def send(self, started, content):
        return requests.post(started["url"], data=started["fields"], files={"file": content}, timeout=10)

    def complete(self, started):
        return self.http.post("/api/uploads/complete", json={"token": started["token"]})

    def upload(self, content=b"hello", **kwargs):
        started = self.start(size=len(content), **kwargs).json
        assert self.send(started, content).status_code < 300
        response = self.complete(started)
        assert response.status_code == 201, response.json
        return int(response.json["url"].rsplit("/", 1)[-1])

    def read(self, file_id, version=None):
        query = {"version": version} if version else {}
        response = self.http.get(f"/files/{file_id}/download", query_string=query)
        assert response.status_code == 302, response.status_code
        return requests.get(response.location, timeout=10)

    def create_group(self, name="Networks"):
        response = self.http.post("/groups", data={"name": name})
        return int(response.location.rsplit("/", 1)[-1])


@pytest.fixture
def person(app):
    return lambda name: Person(app, name)


@pytest.fixture
def join(app):
    from app.models import Group

    def join(who, group_id):
        with app.app_context():
            code = db.session.get(Group, group_id).join_code
        assert who.http.post("/groups/join", data={"code": code}).status_code == 302
    return join
