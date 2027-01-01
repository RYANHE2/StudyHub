from app import create_app
from app.models import User, db


def make_admin(app, who):
    result = app.test_cli_runner().invoke(args=["create-admin", who.email, "--password", "password-1"])
    assert result.exit_code == 0, result.output


def test_login_required(app):
    http = app.test_client()
    response = http.get("/groups")
    assert response.status_code == 302 and "/login?next=/groups" in response.location
    assert http.post("/api/uploads", json={}).status_code == 401


def test_login_logout_and_safe_redirects(app, person):
    person("Ana")
    http = app.test_client()
    details = {"email": "ANA@example.com", "password": "password-1"}
    assert http.post("/login", data={**details, "password": "wrong"}).status_code == 400
    assert http.post("/login", data={**details, "email": "no@example.com"}).status_code == 400
    assert http.post("/login", data={**details, "password": "x" * 100}).status_code == 400
    assert http.post("/login", data={**details, "next": "/groups"}).location == "/groups"
    http.post("/logout")
    assert http.get("/").status_code == 302
    for bad in ("//evil.example", "https://evil.example", "/\\evil.example"):
        assert http.post("/login", data={**details, "next": bad}).location == "/"


def test_registration_rules(app, person):
    person("Ana")
    good = {"name": "B", "email": "b@example.com", "password": "password-1"}
    for change in ({"name": ""}, {"email": "nope"}, {"password": "short"},
                   {"password": "é" * 40}, {"email": "Ana@example.com"}):
        assert app.test_client().post("/register", data={**good, **change}).status_code == 400, change


def test_passwords_are_hashed(app, person):
    person("Ana")
    with app.app_context():
        assert db.session.scalar(db.select(User)).password_hash.startswith("$2b$")


def test_admin_pages(app, person):
    ana, ben = person("Ana"), person("Ben")
    assert ana.http.get("/admin/users").status_code == 403
    make_admin(app, ana)
    assert "ben@example.com" in ana.http.get("/admin/users").text
    assert "register" in ana.http.get("/admin/audit").text
    with app.app_context():
        ids = {u.name: u.id for u in db.session.scalars(db.select(User))}
    assert ana.http.post(f"/admin/users/{ids['Ana']}", data={"action": "disable"}).status_code == 400
    ana.http.post(f"/admin/users/{ids['Ben']}", data={"action": "disable"})
    assert ben.http.get("/").status_code == 302  # an open session ends at once


def test_admins_cannot_read_private_files(app, person):
    ana, ben = person("Ana"), person("Ben")
    file_id = ben.upload()
    make_admin(app, ana)
    assert ana.http.get(f"/files/{file_id}").status_code == 404


def test_csrf_is_enforced(app, s3_url):
    config = {k: app.config[k] for k in ("SECRET_KEY", "AWS_REGION", "S3_BUCKET", "S3_ENDPOINT_URL", "INSTANCE_ID")}
    protected = create_app({**config, "SQLALCHEMY_DATABASE_URI": "sqlite://"})
    http = protected.test_client()
    assert http.post("/login", data={"email": "a", "password": "b"}).status_code == 400
    assert "security cookie" in http.post("/api/uploads", json={}).json["error"]


def test_health(app, monkeypatch):
    http = app.test_client()
    assert http.get("/health").json == {"status": "ok", "instance": "i-test"}
    assert http.get("/health/deep").json["status"] == "ok"
    monkeypatch.setattr(app.extensions["storage"], "bucket", "missing-bucket")
    broken = http.get("/health/deep")
    assert broken.status_code == 503 and broken.json["storage"] == "error" and broken.json["database"] == "ok"
    assert http.get("/health").status_code == 200


def test_errors_are_hidden_from_users_and_logged(app, person, monkeypatch):
    ana = person("Ana")
    monkeypatch.setattr(app.extensions["storage"], "upload_form", None)
    response = ana.start()
    assert response.status_code == 500 and "NoneType" not in response.text


def test_config_from_parameter_store(s3_url, monkeypatch):
    import boto3

    from app.config import load_config
    for name in ("DATABASE_URL", "SECRET_KEY", "S3_BUCKET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ENDPOINT_URL", s3_url)
    ssm = boto3.client("ssm", region_name="us-east-1")
    for name, value in {"SECRET_KEY": "s", "DB_HOST": "db", "DB_USER": "app", "DB_PASSWORD": "p@ss/w:rd",
                        "S3_BUCKET": "b", "COOKIE_SECURE": "false"}.items():
        ssm.put_parameter(Name=f"/studyhub/{name}", Value=value, Type="SecureString")
    monkeypatch.setenv("SSM_PREFIX", "/studyhub")
    monkeypatch.setenv("DB_USER", "migrator")
    config = load_config()
    url = config["SQLALCHEMY_DATABASE_URI"]
    assert (url.username, url.password, url.host, url.database) == ("migrator", "p@ss/w:rd", "db", "studyhub")
    assert config["SESSION_COOKIE_SECURE"] is False
