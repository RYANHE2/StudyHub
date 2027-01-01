import pytest

from app.models import User, db


@pytest.fixture
def shared(person, join):
    """Ana's file, shared with a group that Ben is in and Cat is not."""
    ana, ben, cat = person("Ana"), person("Ben"), person("Cat")
    file_id, group = ana.upload(), ana.create_group()
    join(ben, group)

    def share(permission):
        return ana.http.post(f"/files/{file_id}/share", data={"group_id": group, "permission": permission})
    share("view")
    return ana, ben, cat, file_id, group, share


CHANGES = ["edit", "versions/1/restore", "share", "delete", "undelete"]


def test_strangers_cannot_reach_a_file(shared):
    _, _, cat, file_id, _, _ = shared
    assert cat.http.get(f"/files/{file_id}").status_code == 404
    assert cat.http.get(f"/files/{file_id}/download").status_code == 404
    assert cat.start(file_id=file_id).status_code == 404
    for change in CHANGES:
        assert cat.http.post(f"/files/{file_id}/{change}").status_code == 404, change
    assert "notes.pdf" not in cat.http.get("/").text


def test_viewers_can_only_read(shared):
    _, ben, _, file_id, group, _ = shared
    assert ben.read(file_id).content == b"hello"
    assert ben.start(file_id=file_id).status_code == 403
    for change in ["edit", "versions/1/restore", "share", "delete", f"unshare/{group}"]:
        assert ben.http.post(f"/files/{file_id}/{change}").status_code == 403, change


def test_editors_can_add_versions_but_not_delete_or_share(shared):
    ana, ben, _, file_id, group, share = shared
    share("edit")
    ben.upload(b"from ben", file_id=file_id)
    assert ana.read(file_id).content == b"from ben"
    for change in ["share", "delete", f"unshare/{group}"]:
        assert ben.http.post(f"/files/{file_id}/{change}").status_code == 403, change


def test_access_removed_during_an_upload(shared):
    ana, ben, _, file_id, _, share = shared
    share("edit")
    started = ben.start(file_id=file_id).json
    ben.send(started, b"late")
    share("view")
    assert ben.complete(started).status_code == 403
    assert ana.read(file_id).content == b"hello"


def test_unshare_and_removal_end_access(shared, app):
    ana, ben, _, file_id, group, share = shared
    ana.http.post(f"/files/{file_id}/unshare/{group}")
    assert ben.http.get(f"/files/{file_id}").status_code == 404
    share("view")
    assert ben.http.get(f"/files/{file_id}").status_code == 200
    with app.app_context():
        ben_id = db.session.scalar(db.select(User.id).filter_by(name="Ben"))
    ana.http.post(f"/groups/{group}/remove/{ben_id}")
    assert ben.http.get(f"/files/{file_id}").status_code == 404
    assert ben.http.get(f"/groups/{group}").status_code == 404


def test_leaving_a_group_takes_your_files_with_you(shared, app):
    ana, ben, _, _, group, _ = shared
    theirs = ben.upload(name="ben.pdf")
    ben.http.post(f"/files/{theirs}/share", data={"group_id": group, "permission": "view"})
    assert ana.http.get(f"/files/{theirs}").status_code == 200
    with app.app_context():
        ben_id = db.session.scalar(db.select(User.id).filter_by(name="Ben"))
    ben.http.post(f"/groups/{group}/remove/{ben_id}")
    assert ana.http.get(f"/files/{theirs}").status_code == 404


def test_group_rules(shared, app):
    ana, ben, cat, file_id, group, _ = shared
    assert cat.http.get(f"/groups/{group}").status_code == 404
    assert ben.http.post(f"/groups/{group}/delete").status_code == 403
    with app.app_context():
        ana_id = db.session.scalar(db.select(User.id).filter_by(name="Ana"))
    assert ana.http.post(f"/groups/{group}/remove/{ana_id}").status_code == 400
    other = cat.create_group("Other")
    response = ana.http.post(f"/files/{file_id}/share", data={"group_id": other, "permission": "view"})
    assert response.status_code == 400
    ana.http.post(f"/groups/{group}/delete")
    assert ben.http.get(f"/files/{file_id}").status_code == 404
    assert ana.http.get(f"/files/{file_id}").status_code == 200


def test_members_do_not_see_other_groups_a_file_is_shared_with(shared):
    ana, ben, _, file_id, _, _ = shared
    secret = ana.create_group("Secret circle")
    ana.http.post(f"/files/{file_id}/share", data={"group_id": secret, "permission": "view"})
    assert "Secret circle" not in ben.http.get(f"/files/{file_id}").text
