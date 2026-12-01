"""Cohort board core: posts, votes, ranking, listing."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from deeptutor.yaxa import board, catalog, community, schedule, store
from deeptutor.yaxa.schedule import Cohort


@pytest.fixture(autouse=True)
def _tmp_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    catalog.get_catalog(fresh=True)
    community._RATE.clear()
    schedule.save_cohort(Cohort(code="GCPP45", programme="GCPP"))
    schedule.save_cohort(Cohort(code="GCPP46", programme="GCPP"))
    for uid, cohort, track in (("asha", "GCPP45", "DFA"), ("ravi", "GCPP45", "TP"), ("neha", "GCPP46", "DFA")):
        u = store.load_user(uid, display_name=uid.title())
        u.enrolments = [store.Enrolment(programme="GCPP", track=track, cohort=cohort)]
        store.save_user(u)
    store.save_user(store.load_user("prof", display_name="Prof"))
    yield
    catalog.get_catalog(fresh=True)


def as_(monkeypatch, uid, staff=False):
    monkeypatch.setattr(community, "_me", lambda: (SimpleNamespace(id=uid, is_admin=staff), store.load_user(uid)))


def post(category="til", title="Fifteenth FC grants are conditional", body="", cohort=None):
    return asyncio.run(board.create(board.NewPost(category=category, title=title, body=body), cohort))


def listing(cohort=None, **kw):
    return asyncio.run(board.board(cohort=cohort, **{"sort": "top", "category": "", "track": "", **kw}))


def vote(pid, cohort=None):
    return asyncio.run(board.vote(pid, cohort))


def backdate(cohort, pid, hours):
    when = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")

    def fn(rows):
        for p in rows:
            if p["id"] == pid:
                p["created_at"] = when
        return rows

    community.update_json(board._path(cohort), fn)


def test_categories_from_yaml():
    cats = asyncio.run(board.list_categories())
    assert [c["code"] for c in cats] == ["ask", "show", "til", "resource", "field", "help", "meetup"]
    assert all(c["label"] and c["hint"] for c in cats)
    assert cats[0]["hint"].endswith("where Yaxa and faculty answer.")


def test_post_and_list(monkeypatch):
    as_(monkeypatch, "asha")
    post()
    as_(monkeypatch, "ravi")
    got = listing()
    assert got["cohort"] == "GCPP45" and not got["closed"]
    p = got["posts"][0]
    assert p["track"] == "DFA" and "votes" in p and p["author"] == "Asha"
    assert "votes" not in str(p["i_voted"])
    assert not p["mine"] and p["comments"] == 0 and p["profile_line"] == ""


def test_unknown_category_rejected(monkeypatch):
    as_(monkeypatch, "asha")
    with pytest.raises(HTTPException) as e:
        post(category="gossip")
    assert e.value.status_code == 400


def test_title_limits(monkeypatch):
    as_(monkeypatch, "asha")
    for title in ("", "x" * 121):
        with pytest.raises(HTTPException) as e:
            post(title=title)
        assert e.value.status_code == 400
    assert post(title="x" * 120)["title"] == "x" * 120


def test_vote_toggles_and_own_post_refused(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]
    as_(monkeypatch, "ravi")
    assert vote(pid) == {"votes": 1, "i_voted": True}
    assert vote(pid) == {"votes": 0, "i_voted": False}
    as_(monkeypatch, "asha")
    with pytest.raises(HTTPException) as e:
        vote(pid)
    assert e.value.status_code == 400


def test_voter_ids_never_returned(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]
    as_(monkeypatch, "ravi")
    vote(pid)
    as_(monkeypatch, "asha")
    got = listing()
    assert got["posts"][0]["votes"] == 1
    assert "ravi" not in json.dumps(got)


def test_top_ranks_votes_over_age(monkeypatch):
    as_(monkeypatch, "asha")
    old = post(title="Older, three votes")["id"]
    fresh = post(title="Newer, no votes")["id"]
    for uid in ("ravi", "prof"):
        as_(monkeypatch, uid, staff=uid == "prof")
        vote(old, "GCPP45")
    as_(monkeypatch, "neha")
    # neha is in another cohort: her vote must not land on GCPP45's post
    with pytest.raises(HTTPException):
        vote(old, "GCPP45")
    # a third voter in GCPP45
    u = store.load_user("neha")
    u.enrolments = [store.Enrolment(programme="GCPP", track="DFA", cohort="GCPP45")]
    store.save_user(u)
    vote(old)
    backdate("GCPP45", old, 5)
    backdate("GCPP45", fresh, 1)
    as_(monkeypatch, "ravi")
    assert [p["id"] for p in listing(sort="top")["posts"]] == [old, fresh]
    assert [p["id"] for p in listing(sort="new")["posts"]] == [fresh, old]


def test_rank_formula():
    now = datetime.now(timezone.utc).timestamp()
    iso = lambda h: datetime.fromtimestamp(now - h * 3600, timezone.utc).isoformat()  # noqa: E731
    a = {"created_at": iso(5), "votes": ["a", "b", "c"]}
    b = {"created_at": iso(1), "votes": []}
    assert board._rank(a, now, 1.2) == pytest.approx(4 / 7 ** 1.2)
    assert board._rank(a, now, 1.2) > board._rank(b, now, 1.2)


def test_filters(monkeypatch):
    as_(monkeypatch, "asha")
    post(category="til", title="A til")
    post(category="ask", title="An ask")
    as_(monkeypatch, "ravi")
    post(category="show", title="Ravi shows")
    assert [p["title"] for p in listing(category="til")["posts"]] == ["A til"]
    assert [p["title"] for p in listing(track="TP")["posts"]] == ["Ravi shows"]


def test_learner_cannot_reach_another_cohort(monkeypatch):
    as_(monkeypatch, "asha")
    post(title="GCPP45 only")
    as_(monkeypatch, "neha")
    assert listing(cohort="GCPP45")["posts"] == []
    post(title="Neha's post", cohort="GCPP45")
    assert [p["title"] for p in listing()["posts"]] == ["Neha's post"]
    assert [p["title"] for p in board._load("GCPP46")] == ["Neha's post"]
    assert [p["title"] for p in board._load("GCPP45")] == ["GCPP45 only"]


def test_closed_cohort_is_read_only(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]
    schedule.save_cohort(Cohort(code="GCPP45", programme="GCPP", closed=True))
    with pytest.raises(HTTPException) as e:
        post(title="Too late")
    assert e.value.status_code == 403
    as_(monkeypatch, "ravi")
    with pytest.raises(HTTPException) as e:
        vote(pid)
    assert e.value.status_code == 403
    assert listing()["closed"] and len(listing()["posts"]) == 1


def test_post_rate_limit(monkeypatch):
    as_(monkeypatch, "asha")
    for i in range(5):
        post(title=f"Post {i}")
    with pytest.raises(HTTPException) as e:
        post(title="Post 6")
    assert e.value.status_code == 429


def test_profile_line_only_when_opted_in(monkeypatch):
    u = store.load_user("asha")
    u.profile = {"field": "Public finance", "current_role": "Analyst"}
    store.save_user(u)
    as_(monkeypatch, "asha")
    post()
    as_(monkeypatch, "ravi")
    assert listing()["posts"][0]["profile_line"] == ""
    u = store.load_user("asha")
    u.board_profile = True
    store.save_user(u)
    assert listing()["posts"][0]["profile_line"] == "Public finance · Analyst"
