"""Cohort board core: posts, votes, ranking, listing."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

from io import BytesIO

from fastapi import HTTPException
from PIL import Image
import pytest
from starlette.datastructures import UploadFile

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


# ------------------------------------------------------------------ comments, editing, moderation
def comment(pid, text="Good point", parent=None, cohort=None):
    return asyncio.run(board.add_comment(pid, board.NewComment(text=text, parent=parent), cohort))


def thread(pid, cohort=None):
    return asyncio.run(board.get_post(pid, cohort))["thread"]


def test_comment_and_reply(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]
    as_(monkeypatch, "ravi")
    top = comment(pid, "First")
    as_(monkeypatch, "prof", staff=True)
    other = comment(pid, "Second", cohort="GCPP45")
    reply = comment(pid, "Reply to first", parent=top["id"], cohort="GCPP45")
    as_(monkeypatch, "ravi")
    got = asyncio.run(board.get_post(pid))
    assert [c["text"] for c in got["thread"]] == ["First", "Reply to first", "Second"]
    assert got["thread"][1]["parent"] == top["id"] and got["comments"] == 3
    assert got["thread"][0]["mine"] and not got["thread"][2]["mine"]
    assert other["id"] != reply["id"] and listing()["posts"][0]["comments"] == 3


def test_reply_at_any_depth(monkeypatch):
    """Like Hacker News: any comment can be replied to; the thread comes back depth first, with each depth."""
    as_(monkeypatch, "asha")
    pid = post()["id"]
    a = comment(pid, "A")
    b = comment(pid, "B")
    a1 = comment(pid, "A1", parent=a["id"])
    comment(pid, "A1a", parent=a1["id"])
    comment(pid, "A2", parent=a["id"])
    comment(pid, "B1", parent=b["id"])
    t = thread(pid)
    assert [(c["text"], c["depth"]) for c in t] == [("A", 0), ("A1", 1), ("A1a", 2), ("A2", 1), ("B", 0), ("B1", 1)]
    with pytest.raises(HTTPException) as e:
        comment(pid, "Orphan", parent="nope")
    assert e.value.status_code == 404


def test_hiding_a_comment_hides_its_whole_branch(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]
    a = comment(pid, "A")
    a1 = comment(pid, "A1", parent=a["id"])
    comment(pid, "A1a", parent=a1["id"])
    comment(pid, "B")
    as_(monkeypatch, "prof", staff=True)
    asyncio.run(board.delete_comment(pid, a["id"], "GCPP45"))
    as_(monkeypatch, "asha")
    assert [c["text"] for c in thread(pid)] == ["B"]
    with pytest.raises(HTTPException):
        comment(pid, "Under a hidden one", parent=a1["id"])


def test_comment_rate_limit(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]
    for i in range(30):
        comment(pid, f"Comment {i}")
    with pytest.raises(HTTPException) as e:
        comment(pid, "Comment 31")
    assert e.value.status_code == 429


def test_edit_window(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]
    cid = comment(pid)["id"]
    got = asyncio.run(board.edit_post(pid, board.EditPost(title="Better title", body="More"), None))
    assert got["title"] == "Better title"
    asyncio.run(board.edit_comment(pid, cid, board.EditComment(text="Edited"), None))
    assert thread(pid)[0]["text"] == "Edited"
    as_(monkeypatch, "ravi")  # not the author
    with pytest.raises(HTTPException) as e:
        asyncio.run(board.edit_post(pid, board.EditPost(title="Mine now"), None))
    assert e.value.status_code == 403
    as_(monkeypatch, "asha")
    monkeypatch.setattr(community, "age_seconds", lambda iso: 901)
    with pytest.raises(HTTPException) as e:
        asyncio.run(board.edit_post(pid, board.EditPost(title="Too late"), None))
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        asyncio.run(board.edit_comment(pid, cid, board.EditComment(text="Too late"), None))
    assert e.value.status_code == 403


def test_author_delete_rules(monkeypatch):
    as_(monkeypatch, "asha")
    with_comment = post(title="Has a comment")["id"]
    bare = post(title="No comments")["id"]
    quick = post(title="Deleted quickly")["id"]
    comment(with_comment)
    asyncio.run(board.delete_post(quick, None))  # within the window, comments or not
    monkeypatch.setattr(community, "age_seconds", lambda iso: 901)
    with pytest.raises(HTTPException) as e:
        asyncio.run(board.delete_post(with_comment, None))
    assert e.value.status_code == 403
    asyncio.run(board.delete_post(bare, None))
    assert [p["title"] for p in listing()["posts"]] == ["Has a comment"]
    assert {p["id"] for p in board._load("GCPP45")} >= {bare, quick}  # data kept, just hidden


def test_staff_hide_and_pin(monkeypatch):
    as_(monkeypatch, "asha")
    ids = [post(title=f"Post {i}")["id"] for i in range(3)]
    as_(monkeypatch, "ravi")
    with pytest.raises(HTTPException) as e:
        asyncio.run(board.pin(ids[0], board.PinBody(pinned=True), None))
    assert e.value.status_code == 403
    as_(monkeypatch, "prof", staff=True)
    for pid in ids[:2]:
        asyncio.run(board.pin(pid, board.PinBody(pinned=True), "GCPP45"))
    with pytest.raises(HTTPException) as e:
        asyncio.run(board.pin(ids[2], board.PinBody(pinned=True), "GCPP45"))
    assert e.value.status_code == 409
    asyncio.run(board.pin(ids[0], board.PinBody(pinned=False), "GCPP45"))
    asyncio.run(board.pin(ids[2], board.PinBody(pinned=True), "GCPP45"))


def test_pinned_posts_sort_first(monkeypatch):
    as_(monkeypatch, "asha")
    old = post(title="Old and pinned")["id"]
    fresh = [post(title=f"Fresh {i}")["id"] for i in range(2)]
    backdate("GCPP45", old, 200)
    as_(monkeypatch, "prof", staff=True)
    asyncio.run(board.pin(old, board.PinBody(pinned=True), "GCPP45"))
    as_(monkeypatch, "ravi")
    for sort in ("top", "new"):
        got = listing(sort=sort)["posts"]
        assert got[0]["id"] == old and got[0]["pinned"]
    assert {p["id"] for p in listing()["posts"][1:]} == set(fresh)


def test_hidden_post_vanishes_everywhere(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]
    other = post(title="Stays")["id"]
    as_(monkeypatch, "ravi")
    cid = comment(pid)["id"]
    comment(other, "one")
    keep = comment(other, "two")["id"]
    comment(other, "reply under two", parent=keep)
    as_(monkeypatch, "prof", staff=True)
    asyncio.run(board.delete_comment(other, keep, "GCPP45"))
    asyncio.run(board.delete_post(pid, "GCPP45"))
    as_(monkeypatch, "ravi")
    got = listing()["posts"]
    assert [p["id"] for p in got] == [other] and got[0]["comments"] == 1
    assert [c["text"] for c in thread(other)] == ["one"]  # hidden comment and its reply are gone
    for call in (lambda: asyncio.run(board.get_post(pid, None)), lambda: vote(pid),
                 lambda: comment(pid)):
        with pytest.raises(HTTPException) as e:
            call()
        assert e.value.status_code == 404
    assert cid  # comment on the hidden post is kept in data but unreachable
    home = asyncio.run(board.home(None))
    assert [p["id"] for p in home["top"]] == [other] and home["pinned"] == []
    from deeptutor.yaxa import whats_new
    assert asyncio.run(whats_new.whats_new())["board_posts"] == 1  # only "Stays"; the hidden post adds nothing


def test_profile_line_follows_current_choice(monkeypatch):
    u = store.load_user("asha")
    u.profile = {"field": "Health policy", "current_role": "State health dept"}
    store.save_user(u)
    as_(monkeypatch, "asha")
    pid = post()["id"]
    comment(pid)
    got = asyncio.run(board.set_me(board.MeBody(board_profile=True)))
    assert got == {"board_profile": True, "board_asked": True, "line": "Health policy · State health dept"}
    as_(monkeypatch, "ravi")
    assert listing()["posts"][0]["profile_line"] == "Health policy · State health dept"
    assert thread(pid)[0]["profile_line"] == "Health policy · State health dept"
    as_(monkeypatch, "asha")
    assert asyncio.run(board.set_me(board.MeBody(board_profile=False)))["board_profile"] is False
    as_(monkeypatch, "ravi")
    assert listing()["posts"][0]["profile_line"] == ""
    assert thread(pid)[0]["profile_line"] == ""


def test_me_route_not_shadowed():
    paths = [r.path for r in board.router.routes]
    assert paths.index("/board/me") < paths.index("/board/{pid}")
    assert paths.index("/board/categories") < paths.index("/board/{pid}")


def test_staff_badge(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]
    as_(monkeypatch, "prof", staff=True)
    comment(pid, "Faculty note", cohort="GCPP45")
    as_(monkeypatch, "ravi")
    assert thread(pid)[0]["staff"] is True


def test_body_over_limit_rejected(monkeypatch):
    as_(monkeypatch, "asha")
    with pytest.raises(HTTPException) as e:
        post(body="x" * 3001)
    assert e.value.status_code == 400
    assert post(body="x" * 3000)["body"] == "x" * 3000


def test_vote_on_missing_post_404(monkeypatch):
    as_(monkeypatch, "ravi")
    with pytest.raises(HTTPException) as e:
        vote("nope")
    assert e.value.status_code == 404


def test_vote_tolerates_post_without_votes_key(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]

    def strip(rows):
        for p in rows:
            p.pop("votes")
        return rows

    community.update_json(board._path("GCPP45"), strip)
    as_(monkeypatch, "ravi")
    assert vote(pid) == {"votes": 1, "i_voted": True}


def test_listing_reads_each_author_once(monkeypatch):
    as_(monkeypatch, "asha")
    for i in range(3):
        post(title=f"Post {i}")
    as_(monkeypatch, "ravi")
    calls = []
    real = store.load_user
    monkeypatch.setattr(store, "load_user", lambda uid, *a, **k: (calls.append(uid), real(uid, *a, **k))[1])
    listing()
    assert calls.count("asha") == 1


# ------------------------------------------------------------------ images
def png_upload() -> UploadFile:
    buf = BytesIO()
    Image.new("RGB", (40, 30), "red").save(buf, "PNG")
    buf.seek(0)
    return UploadFile(file=buf, filename="p.png")


def upload_image(cohort=None):
    return asyncio.run(board.upload_image(png_upload(), cohort))


def test_board_image_roundtrip(monkeypatch):
    as_(monkeypatch, "asha")
    name = upload_image()["image"]
    assert name.endswith(".png")
    p = asyncio.run(board.create(board.NewPost(category="show", title="A chart", image=name), None))
    assert p["image"] == name
    as_(monkeypatch, "ravi")
    assert listing()["posts"][0]["image"] == name
    res = asyncio.run(board.image(name, None))
    assert Path(res.path).read_bytes()[:4] == b"\x89PNG"


def test_board_image_other_cohort_404(monkeypatch):
    as_(monkeypatch, "asha")
    name = upload_image()["image"]
    as_(monkeypatch, "neha")
    with pytest.raises(HTTPException) as e:
        asyncio.run(board.image(name, "GCPP45"))  # a learner's cohort argument is ignored
    assert e.value.status_code == 404


def test_post_with_unknown_image_rejected(monkeypatch):
    as_(monkeypatch, "asha")
    for bad in ("abcdef123456.png", "../../etc/passwd", "x"):
        with pytest.raises(HTTPException) as e:
            asyncio.run(board.create(board.NewPost(category="show", title="T", image=bad), None))
        assert e.value.status_code == 400


def test_board_image_name_must_be_strict(monkeypatch):
    as_(monkeypatch, "asha")
    with pytest.raises(HTTPException) as e:
        asyncio.run(board.image("..%2Fx.png", None))
    assert e.value.status_code == 404


def test_board_image_upload_rate_limited(monkeypatch):
    as_(monkeypatch, "asha")
    for _ in range(10):
        upload_image()
    with pytest.raises(HTTPException) as e:
        upload_image()
    assert e.value.status_code == 429


# ------------------------------------------------------------------ home summary
def test_home_top_four_and_age(monkeypatch):
    as_(monkeypatch, "asha")
    ids = []
    for i in range(6):
        community._RATE.clear()  # six posts is over the hourly limit; this test is about ranking
        ids.append(post(title=f"Post {i}")["id"])
    backdate("GCPP45", ids[0], 22 * 24)
    as_(monkeypatch, "prof", staff=True)
    asyncio.run(board.pin(ids[1], board.PinBody(pinned=True), "GCPP45"))
    as_(monkeypatch, "ravi")
    h = asyncio.run(board.home(None))
    assert h["cohort"] == "GCPP45"
    assert [p["id"] for p in h["pinned"]] == [ids[1]]
    assert len(h["top"]) == 4
    assert ids[0] not in [p["id"] for p in h["top"]] and ids[1] not in [p["id"] for p in h["top"]]


def test_home_session_line(monkeypatch):
    from datetime import date
    from deeptutor.yaxa import discussion
    monkeypatch.setattr(board, "_today", lambda: date(2027, 1, 6))  # a Wednesday
    c = schedule.load_cohort("GCPP45")
    c.sessions = [schedule.Session(code="CS12", date="2027-01-07"), schedule.Session(code="CS13", date="2027-01-20")]
    schedule.save_cohort(c)
    as_(monkeypatch, "asha")
    now = community.now_iso()
    base = {"author_id": "asha", "author": "Asha", "created_at": now, "hidden": False, "yaxa": {"text": "draft"}}
    rep = {"id": "r1", "author_id": "ravi", "author": "Ravi", "staff": False, "text": "x", "created_at": now}
    hidden_rep = dict(rep, id="r2", hidden=True)
    threads = [dict(base, id="t1", text="a", replies=[rep]), dict(base, id="t2", text="b", replies=[hidden_rep]),
               dict(base, id="t3", text="c", hidden=True, replies=[])]
    community.update_json(discussion._path("GCPP45", "CS12"), lambda _: threads)
    community.update_json(discussion._path("GCPP45", "CS13"), lambda _: [dict(base, id="t4", text="d", replies=[])])
    s = asyncio.run(board.home(None))["sessions"]
    assert s["questions"] == 2 and s["waiting"] == 1
    assert s["links"] == [{"module": "DFA-SSIR", "session": "CS12"}]


def test_home_no_sessions_this_week(monkeypatch):
    as_(monkeypatch, "asha")
    assert asyncio.run(board.home(None))["sessions"] == {"questions": 0, "waiting": 0, "links": []}


def test_home_without_cohort_is_empty(monkeypatch):
    empty = {"cohort": None, "pinned": [], "top": [], "open_asks": [], "sessions": {"questions": 0, "waiting": 0, "links": []}}
    as_(monkeypatch, "prof", staff=True)  # staff with no enrolment and no ?cohort=
    assert asyncio.run(board.home(None)) == empty
    as_(monkeypatch, "loner")  # learner with no cohort
    store.save_user(store.load_user("loner", display_name="Loner"))
    assert asyncio.run(board.home(None)) == empty


def _raw(cohort, rows):
    community.update_json(board._path(cohort), lambda _old: rows)


def _row(pid, hours, *, category="til", votes=(), author="asha", hidden=False, comments=()):
    when = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    return {"id": pid, "category": category, "title": f"T {pid}", "body": "", "author_id": author, "author": author.title(),
            "votes": list(votes), "created_at": when, "hidden": hidden, "comments": list(comments)}


def _cm(cid, author, hidden=False):
    return {"id": cid, "author_id": author, "hidden": hidden, "parent": None, "created_at": "2026-12-01T00:00:00+00:00"}


def test_week_digest_unanswered_asks():
    _raw("GCPP45", [
        _row("a1", 49, category="ask"),                                            # listed
        _row("a2", 49, category="ask", comments=[_cm("c1", "ravi")]),              # classmate replied
        _row("a3", 49, category="ask", comments=[_cm("c2", "asha")]),              # author only: listed
        _row("a4", 10, category="ask"),                                            # too new
        _row("a5", 49, category="ask", hidden=True),                               # hidden
        _row("a6", 49, category="ask", comments=[_cm("c3", "ravi", hidden=True)]), # hidden reply: listed
        _row("a7", 49, category="til"),                                            # not an ask
    ])
    d = board.week_digest("GCPP45")
    assert {a["id"] for a in d["unanswered_asks"]} == {"a1", "a3", "a6"}
    assert set(d["unanswered_asks"][0]) == {"id", "title", "author"}


def test_week_digest_top_three_counts_only():
    _raw("GCPP45", [
        _row("p1", 5, votes=["x", "y"]), _row("p2", 6, votes=["x"]), _row("p3", 7, votes=["x", "y", "z"]),
        _row("p4", 8), _row("old", 24 * 8, votes=["x"] * 9), _row("h", 3, votes=["x"] * 9, hidden=True),
    ])
    d = board.week_digest("GCPP45")
    assert d["posts"] == 4
    assert [t["title"] for t in d["top"]] == ["T p3", "T p1", "T p2"]
    assert d["top"][0]["votes"] == 3 and "x" not in json.dumps(d)


# ------------------------------------------------------------------ final-review fixes
def test_staff_can_moderate_closed_cohort(monkeypatch):
    as_(monkeypatch, "asha")
    ids = [post(title=f"Post {i}")["id"] for i in range(2)]
    as_(monkeypatch, "ravi")
    cid = comment(ids[0])["id"]
    schedule.save_cohort(Cohort(code="GCPP45", programme="GCPP", closed=True))
    as_(monkeypatch, "asha")
    with pytest.raises(HTTPException) as e:
        asyncio.run(board.delete_post(ids[1], None))  # learners stay blocked on a closed board
    assert e.value.status_code == 403
    as_(monkeypatch, "prof", staff=True)
    asyncio.run(board.pin(ids[0], board.PinBody(pinned=True), "GCPP45"))
    asyncio.run(board.delete_comment(ids[0], cid, "GCPP45"))
    asyncio.run(board.delete_post(ids[1], "GCPP45"))
    got = listing("GCPP45")["posts"]
    assert [p["id"] for p in got] == [ids[0]] and got[0]["pinned"] and got[0]["comments"] == 0
    with pytest.raises(HTTPException) as e:
        post(title="Staff still can't post", cohort="GCPP45")
    assert e.value.status_code == 403


def test_get_post_reports_closed(monkeypatch):
    as_(monkeypatch, "asha")
    pid = post()["id"]
    assert asyncio.run(board.get_post(pid))["closed"] is False
    schedule.save_cohort(Cohort(code="GCPP45", programme="GCPP", closed=True))
    assert asyncio.run(board.get_post(pid))["closed"] is True


def test_title_whitespace_collapsed(monkeypatch):
    as_(monkeypatch, "asha")
    p = post(title="  Fifteenth\n\nFC   grants\tare conditional ")
    assert p["title"] == "Fifteenth FC grants are conditional"
    got = asyncio.run(board.edit_post(p["id"], board.EditPost(title="New\r\n  title  here"), None))
    assert got["title"] == "New title here"
    assert board._load("GCPP45")[0]["title"] == "New title here"


def test_hidden_post_image_404_for_learners(monkeypatch):
    as_(monkeypatch, "asha")
    name = upload_image()["image"]
    pid = asyncio.run(board.create(board.NewPost(category="show", title="A chart", image=name), None))["id"]
    as_(monkeypatch, "prof", staff=True)
    asyncio.run(board.delete_post(pid, "GCPP45"))
    assert asyncio.run(board.image(name, "GCPP45")).path  # staff still see it
    for uid in ("asha", "ravi"):
        as_(monkeypatch, uid)
        with pytest.raises(HTTPException) as e:
            asyncio.run(board.image(name, None))
        assert e.value.status_code == 404


def test_category_copy_matches_spec():
    cats = {c["code"]: c for c in asyncio.run(board.list_categories())}
    assert cats["help"]["label"] == "Offer help" and "GST" in cats["help"]["hint"]
    assert cats["show"]["label"] == "Show & Tell"
    assert cats["til"]["label"] == "TIL" and cats["til"]["hint"] == "Something you learned this week"
    assert cats["ask"]["hint"].endswith(
        "For a question about a session's readings, ask on the session page, where Yaxa and faculty answer.")


def test_week_digest_top_carries_post_id():
    # the Prepare page links each top post to its page, so the id travels with the title (never voter ids)
    _raw("GCPP45", [_row("p1", 5, votes=["x"]), _row("p2", 6)])
    d = board.week_digest("GCPP45")
    assert [t["id"] for t in d["top"]] == ["p1", "p2"]
    assert set(d["top"][0]) == {"id", "title", "author", "category", "votes"}


def test_week_digest_unanswered_asks_capped_and_oldest_first(monkeypatch):
    monkeypatch.setattr(board, "ASK_WAIT_MAX", 2)
    _raw("GCPP45", [
        _row("new", 50, category="ask"), _row("mid", 100, category="ask"), _row("old", 300, category="ask"),
        _row("stale", 22 * 24, category="ask"),  # past 21 days: dropped
    ])
    assert [a["id"] for a in board.week_digest("GCPP45")["unanswered_asks"]] == ["old", "mid"]


def test_unattached_image_only_for_its_uploader(monkeypatch):
    as_(monkeypatch, "asha")
    name = upload_image()["image"]
    assert asyncio.run(board.image(name, None))  # her own preview
    as_(monkeypatch, "ravi")
    with pytest.raises(HTTPException) as e:
        asyncio.run(board.image(name, None))
    assert e.value.status_code == 404
    as_(monkeypatch, "asha")
    asyncio.run(board.create(board.NewPost(category="show", title="A chart", image=name), None))
    as_(monkeypatch, "ravi")
    assert asyncio.run(board.image(name, None))  # attached to a visible post: the cohort sees it


def test_edited_flag(monkeypatch):
    as_(monkeypatch, "asha")
    p = asyncio.run(board.create(board.NewPost(category="til", title="Typo hre"), None))
    assert listing()["posts"][0]["edited"] is False
    asyncio.run(board.edit_post(p["id"], board.EditPost(title="Typo here"), None))
    assert listing()["posts"][0]["edited"] is True


def test_home_open_asks(monkeypatch):
    """Unanswered Asks from classmates, newest first, at most 2, and not repeated in the top list."""
    as_(monkeypatch, "asha")
    mine = post(category="ask", title="My own Ask")["id"]
    as_(monkeypatch, "ravi")
    old = post(category="ask", title="Old Ask")["id"]
    answered = post(category="ask", title="Answered Ask")["id"]
    a2 = post(category="ask", title="Second Ask")["id"]
    a3 = post(category="ask", title="Third Ask")["id"]
    backdate("GCPP45", old, 22 * 24)  # too old for Home
    backdate("GCPP45", a2, 1)  # posts made in the same second would tie
    as_(monkeypatch, "asha")
    comment(answered, "Try the CAG report")
    h = asyncio.run(board.home(None))
    assert [p["id"] for p in h["open_asks"]] == [a3, a2]
    top = [p["id"] for p in h["top"]]
    assert a3 not in top and a2 not in top and mine in top and answered in top


def test_home_open_asks_empty_without_cohort(monkeypatch):
    as_(monkeypatch, "loner")
    assert asyncio.run(board.home(None))["open_asks"] == []
