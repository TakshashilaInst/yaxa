"""Demo gallery: admins and faculty may step into seeded demo students; students may not."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from deeptutor.services import auth
from deeptutor.yaxa import api, catalog, store


@pytest.fixture(autouse=True)
def _tmp_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    catalog.get_catalog(fresh=True)
    prof = store.load_user("prof", display_name="Prof")
    prof.role = "faculty"
    store.save_user(prof)
    store.save_user(store.load_user("stu", display_name="Stu"))
    pm = store.load_user("pm", display_name="PM")
    pm.role = "programme"
    store.save_user(pm)
    yield
    catalog.get_catalog(fresh=True)


def _request(parked: str = "") -> SimpleNamespace:
    return SimpleNamespace(cookies={api.DEMO_RETURN_COOKIE: parked} if parked else {})


def _as(monkeypatch, uid: str, admin: bool = False) -> None:
    monkeypatch.setattr(api, "get_current_user", lambda: SimpleNamespace(id=uid, is_admin=admin, username=uid))


def test_admin_may_use_gallery(monkeypatch):
    _as(monkeypatch, "boss", admin=True)
    assert api._demo_staff(_request()).id == "boss"


def test_faculty_may_use_gallery(monkeypatch):
    _as(monkeypatch, "prof")
    assert api._demo_staff(_request()).id == "prof"


def test_student_may_not_use_gallery(monkeypatch):
    _as(monkeypatch, "stu")
    with pytest.raises(HTTPException) as e:
        api._demo_staff(_request())
    assert e.value.status_code == 403


def test_faculty_parked_while_inside_a_demo_student(monkeypatch):
    # now signed in as a demo student; the faculty member's own session is parked in the cookie
    _as(monkeypatch, "demo1")
    monkeypatch.setattr(auth, "decode_token", lambda t: auth.TokenPayload(username="prof", role="user", user_id="prof") if t == "tok" else None)
    assert api._demo_staff(_request("tok")).user_id == "prof"


def test_student_parked_token_is_refused(monkeypatch):
    _as(monkeypatch, "demo1")
    monkeypatch.setattr(auth, "decode_token", lambda t: auth.TokenPayload(username="stu", role="user", user_id="stu"))
    with pytest.raises(HTTPException):
        api._demo_staff(_request("tok"))


def test_programme_team_may_use_gallery(monkeypatch):
    _as(monkeypatch, "pm")
    assert api._demo_staff(_request()).id == "pm"
