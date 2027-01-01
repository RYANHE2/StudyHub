import pytest

from app.models import AuditLog, File, db


def test_upload_and_download_keep_the_bytes(person):
    ana = person("Ana")
    file_id = ana.upload(b"\x00binary\xff", name="Résumé 1.pdf", tags="Week 3, networks")
    response = ana.read(file_id)
    assert response.content == b"\x00binary\xff"
    assert "attachment" in response.headers["Content-Disposition"]
    page = ana.http.get(f"/files/{file_id}").text
    assert "Résumé 1.pdf" in page and "week 3" in page


def test_versions_and_restore(person):
    ana = person("Ana")
    file_id = ana.upload(b"one")
    assert ana.upload(b"two", file_id=file_id) == file_id
    assert ana.read(file_id).content == b"two"
    assert ana.read(file_id, 1).content == b"one"
    ana.http.post(f"/files/{file_id}/versions/1/restore")
    assert ana.read(file_id).content == b"one"
    assert ana.read(file_id, 3).content == b"one"
    assert ana.read(file_id, 2).content == b"two"
    assert ana.http.get(f"/files/{file_id}/download?version=9").status_code == 404


def test_overlapping_uploads_each_keep_their_own_content(person):
    ana = person("Ana")
    file_id = ana.upload(b"base")
    first = ana.start(file_id=file_id).json
    second = ana.start(file_id=file_id).json
    ana.send(first, b"first")
    ana.send(second, b"second")
    assert ana.complete(first).status_code == 201
    assert ana.complete(second).status_code == 201
    assert ana.read(file_id, 2).content == b"first"
    assert ana.read(file_id, 3).content == b"second"


def test_completing_twice_creates_one_version(person):
    ana = person("Ana")
    started = ana.start().json
    ana.send(started, b"hello")
    one, two = ana.complete(started), ana.complete(started)
    assert (one.status_code, two.status_code) == (201, 200)
    assert one.json == two.json


def test_nothing_is_recorded_until_the_file_is_stored(app, person):
    ana = person("Ana")
    started = ana.start().json
    assert ana.complete(started).status_code == 409
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(File.id))) == 0


@pytest.mark.parametrize("body", [
    {"name": "run.exe", "size": 5},
    {"name": "page.html", "size": 5},
    {"name": "noextension", "size": 5},
    {"name": ".pdf", "size": 5},
    {"name": "a.pdf", "size": 0},
    {"name": "a.pdf", "size": 20 * 1024 * 1024 + 1},
    {"name": "a.pdf", "size": "5"},
    {"name": "a.pdf"},
    {"name": "a.pdf", "size": 5, "file_id": "1"},
    {"name": "a.pdf", "size": 5, "tags": "x" * 31},
    [],
])
def test_bad_upload_requests(person, body):
    response = person("Ana").http.post("/api/uploads", json=body)
    assert response.status_code == 400 and response.json["error"]


def test_upload_form_limits_size_and_type(person):
    import base64
    import json
    fields = person("Ana").start().json["fields"]
    conditions = json.loads(base64.b64decode(fields["policy"]))["conditions"]
    assert ["content-length-range", 1, 20 * 1024 * 1024] in conditions
    assert {"Content-Type": "application/pdf"} in conditions


def test_upload_token_is_bound_to_its_user(person):
    ana, ben = person("Ana"), person("Ben")
    started = ana.start().json
    ana.send(started, b"hello")
    assert ben.complete(started).status_code == 403
    assert ben.complete({"token": started["token"] + "x"}).status_code == 400


def test_new_version_must_keep_the_type(person):
    ana = person("Ana")
    file_id = ana.upload()
    assert ana.start("other.png", file_id=file_id).status_code == 400
    assert ana.http.post(f"/files/{file_id}/edit", data={"name": "notes.png"}).status_code == 400


def test_search_by_name_tag_and_owner(person, join):
    ana, ben = person("Ana"), person("Ben")
    ana.upload(name="routing.pdf", tags="networks")
    ana.upload(name="100%_done.pdf")
    shared = ben.upload(name="lab.pdf")
    group = ben.create_group()
    join(ana, group)
    ben.http.post(f"/files/{shared}/share", data={"group_id": group, "permission": "view"})

    def found(query):
        page = ana.http.get("/", query_string={"q": query}).text
        return {n for n in ("routing.pdf", "100%_done.pdf", "lab.pdf") if n in page}

    assert found("rout") == {"routing.pdf"}
    assert found("NETW") == {"routing.pdf"}
    assert found("ben") == {"lab.pdf"}
    assert found("%") == {"100%_done.pdf"}
    assert found("nothing") == set()


def test_edit_delete_and_undelete(person):
    ana = person("Ana")
    file_id = ana.upload(tags="a, b")
    ana.http.post(f"/files/{file_id}/edit", data={"name": "final.pdf", "tags": "b, c"})
    page = ana.http.get("/").text
    assert "final.pdf" in page and ">c<" in page and ">a<" not in page
    ana.http.post(f"/files/{file_id}/delete")
    assert f'href="/files/{file_id}"' not in ana.http.get("/").text
    assert ana.http.get(f"/files/{file_id}/download").status_code == 404
    assert "final.pdf" in ana.http.get("/bin").text
    ana.http.post(f"/files/{file_id}/undelete")
    assert ana.read(file_id).content == b"hello"


def test_audit_log_records_file_actions(app, person):
    ana = person("Ana")
    file_id = ana.upload()
    ana.read(file_id)
    ana.http.post(f"/files/{file_id}/delete")
    with app.app_context():
        actions = db.session.scalars(
            db.select(AuditLog.action).where(AuditLog.file_id == file_id).order_by(AuditLog.id)).all()
    assert actions == ["upload", "download", "delete"]


def test_paging(person):
    ana = person("Ana")
    for number in range(21):
        ana.upload(name=f"n{number:02}.pdf")
    assert "n20.pdf" in ana.http.get("/").text and "n00.pdf" not in ana.http.get("/").text
    assert "n00.pdf" in ana.http.get("/?page=2").text
