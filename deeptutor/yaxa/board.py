"""Cohort board: a Hacker News-style board for each cohort.

Posts sit in categories, can be upvoted once per person (never your own), and rank by
``(votes + 1) / (age_hours + 2) ** gravity``. Every track in a cohort sees every post; a learner
always gets their own cohort. Voter ids are never returned. Ranking is computed when the board is
read. The author's profile line follows their current choice, so it is computed on read too.
A closed cohort's board is read-only. Stored in ``<data>/yaxa/board/<COHORT>.json``. No model
calls; board text is never logged or indexed.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
import re
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import community, discussion, layers, store
from .access import _allowed_modules
from .catalog import _read_yaml, get_catalog

router = APIRouter()

IST = timezone(timedelta(hours=5, minutes=30))
HOME_TOP = 4
HOME_MAX_AGE_DAYS = 21
HOME_OPEN_ASKS = 2  # classmates' Asks with no reply yet, shown on Home so someone answers them
MAX_TITLE = 120
MAX_BODY = 3000
MAX_COMMENT = 2000
POSTS_PER_HOUR = 5
COMMENTS_PER_HOUR = 30
EDIT_WINDOW = 900  # seconds an author may edit or delete their own post or comment
MAX_PINS = 2
IMAGES_PER_HOUR = 10
ASK_WAIT_DAYS = 21  # unanswered Asks older than this drop off the faculty list, as posts drop off Home
ASK_WAIT_MAX = 10
_IMAGE_NAME = re.compile(r"^[A-Za-z0-9_-]{6,64}\.(jpg|png|webp)$")


class NewPost(BaseModel):
    category: str
    title: str
    body: str = ""
    image: str = ""


class EditPost(BaseModel):
    title: str
    body: str = ""


class NewComment(BaseModel):
    text: str
    parent: str | None = None


class EditComment(BaseModel):
    text: str


class PinBody(BaseModel):
    pinned: bool


class MeBody(BaseModel):
    board_profile: bool


def categories() -> list[dict]:
    raw = _read_yaml("board.yaml") or {}
    return [{"code": c["code"], "label": c["label"], "hint": c.get("hint", "")} for c in raw.get("categories", [])]


def _path(code: str):
    return community.root("board", f"{code}.json")


def _uploader_tag(uid: str) -> str:
    return hashlib.sha256(uid.encode()).hexdigest()[:10]


def _image_path(cohort: str, name: str):
    return community.root("board-files", cohort) / name


def _load(cohort: str) -> list[dict]:
    data = store._read_json(_path(cohort))
    return data if isinstance(data, list) else []


def _one_line(title: str) -> str:
    # a title is one line: newlines, tabs and runs of spaces become single spaces
    return " ".join((title or "").split())


def _hours_old(iso: str, now: float) -> float:
    try:
        return max(0.0, (now - datetime.fromisoformat(iso).timestamp()) / 3600)
    except ValueError:
        return float("inf")


def _rank(post: dict, now: float, gravity: float) -> float:
    return (len(post.get("votes", [])) + 1) / (_hours_old(post["created_at"], now) + 2) ** gravity


def _line(user: store.YaxaUser) -> str:
    return " · ".join(p for p in (user.profile.get("field", ""), user.profile.get("current_role", "")) if p)


def _profile_line(author_id: str, cache: dict | None = None) -> str:
    # computed on read, so an author who turns the line off loses it from old posts too;
    # ``cache`` makes a listing read each author's file once
    if cache is not None and author_id in cache:
        return cache[author_id]
    user = store.load_user(author_id)
    line = _line(user) if user.board_profile else ""
    if cache is not None:
        cache[author_id] = line
    return line


def _visible_comments(p: dict) -> list[dict]:
    """Comments that count and show: not hidden, and not anywhere under a hidden comment."""
    hidden: set[str] = set()
    out = []
    for c in sorted(p.get("comments", []), key=lambda c: c["created_at"]):  # a parent is always older than its replies
        if c.get("hidden") or c.get("parent") in hidden:
            hidden.add(c["id"])
        else:
            out.append(c)
    return out


def week_digest(cohort: str, now: float | None = None) -> dict:
    """Faculty and email lines: this week's post count, top 3 by votes, and Asks nobody has answered.

    Hidden posts and hidden comments never count. Only vote counts leave here, never voter ids.
    """
    now = time.time() if now is None else now
    rows = [p for p in _load(cohort) if not p.get("hidden")]
    week = [p for p in rows if _hours_old(p["created_at"], now) <= 7 * 24]
    week.sort(key=lambda p: p["created_at"], reverse=True)  # newer first, so the stable sort keeps it on ties
    week.sort(key=lambda p: len(p.get("votes", [])), reverse=True)
    top = [{"id": p["id"], "title": p["title"], "author": p["author"], "category": p["category"],
            "votes": len(p.get("votes", []))} for p in week[:3]]
    waiting = [
        p for p in rows
        if p["category"] == "ask" and 48 < _hours_old(p["created_at"], now) <= ASK_WAIT_DAYS * 24
        and not any(c["author_id"] != p["author_id"] for c in _visible_comments(p))
    ]
    waiting.sort(key=lambda p: p["created_at"])  # longest waiting first
    unanswered = [{"id": p["id"], "title": p["title"], "author": p["author"]} for p in waiting[:ASK_WAIT_MAX]]
    return {"posts": len(week), "top": top, "unanswered_asks": unanswered}


def _post_view(p: dict, v: community.Viewer, cache: dict | None = None) -> dict:
    return {
        "id": p["id"], "category": p["category"], "title": p["title"], "body": p.get("body", ""),
        "image": p.get("image") or "", "author": p["author"], "track": p.get("track"),
        "staff": bool(p.get("staff")), "profile_line": _profile_line(p["author_id"], cache),
        "created_at": p["created_at"], "edited": bool(p.get("edited_at")),
        "votes": len(p.get("votes", [])), "i_voted": v.uid in p.get("votes", []),
        "mine": p["author_id"] == v.uid, "pinned": bool(p.get("pinned")),
        "comments": len(_visible_comments(p)),
    }


def _open(cohort: str | None, *, write: bool = False, moderate: bool = False) -> community.Viewer:
    # learners always get their own cohort; staff get the one they name.
    # ``moderate`` marks hide and pin: staff may still do those on a closed cohort's board
    v = community.viewer(cohort)
    c = v.require_cohort()
    if write and c.closed and not (moderate and v.staff):
        raise HTTPException(403, f"{c.code} is closed; its board is read-only")
    return v


def _me_view(user: store.YaxaUser) -> dict:
    # `line` previews what would show, so the opt-in form can display it before the choice is made
    return {"board_profile": user.board_profile, "board_asked": user.board_asked, "line": _line(user)}


@router.get("/board/categories")
async def list_categories() -> list[dict]:
    return categories()


@router.get("/board")
async def board(sort: Literal["top", "new"] = "top", category: str = "", track: str = "",
                cohort: str | None = None) -> dict:
    v = _open(cohort)
    code = v.require_cohort().code
    rows = [p for p in _load(code) if not p.get("hidden")]
    if category:
        rows = [p for p in rows if p["category"] == category]
    if track:
        rows = [p for p in rows if p.get("track") == track]
    cache: dict = {}
    now = datetime.now(timezone.utc).timestamp()
    gravity = get_catalog().settings.board_gravity
    if sort == "new":
        rows.sort(key=lambda p: p["created_at"], reverse=True)
    else:
        rows.sort(key=lambda p: _rank(p, now, gravity), reverse=True)
    rows.sort(key=lambda p: not p.get("pinned"))  # stable: pinned first, order kept within each group
    return {"cohort": code, "closed": bool(v.cohort and v.cohort.closed),
            "posts": [_post_view(p, v, cache) for p in rows],
            "me": _me_view(v.user)}


def _today() -> date:
    return datetime.now(IST).date()


def _week_sessions(v: community.Viewer) -> list[tuple[str, str]]:
    """(module, session) for the cohort's sessions this Sunday to Saturday week, in the viewer's modules."""
    c = v.require_cohort()
    start = layers._sunday(_today())
    first, last = start.isoformat(), (start + timedelta(days=7)).isoformat()
    cat = get_catalog()
    out: list[tuple[str, str]] = []
    for s in sorted(c.sessions, key=lambda s: (s.date, s.time)):
        if not first <= s.date < last:
            continue
        for code in _allowed_modules(cat, v.cu, v.user):
            m = cat.modules.get(code)
            if m and any(u.id == s.code for u in m.units):
                out.append((code, s.code))
                break
    return out


@router.get("/board/home")
async def home(cohort: str | None = None) -> dict:
    v = community.viewer(cohort)
    if not v.cohort:  # staff with no enrolment, or a learner not yet in a cohort: nothing to show, not an error
        return {"cohort": None, "pinned": [], "top": [], "open_asks": [],
                "sessions": {"questions": 0, "waiting": 0, "links": []}}
    code = v.require_cohort().code
    rows = [p for p in _load(code) if not p.get("hidden")]
    now = datetime.now(timezone.utc).timestamp()
    gravity = get_catalog().settings.board_gravity
    cache: dict = {}
    pinned = sorted((p for p in rows if p.get("pinned")), key=lambda p: _rank(p, now, gravity), reverse=True)
    recent = [p for p in rows if not p.get("pinned") and _hours_old(p["created_at"], now) <= HOME_MAX_AGE_DAYS * 24]
    # unanswered Asks from classmates get their own "waiting for an answer" lines, so they leave the top list
    asks = sorted((p for p in recent if p["category"] == "ask" and p["author_id"] != v.uid and not _visible_comments(p)),
                  key=lambda p: p["created_at"], reverse=True)[:HOME_OPEN_ASKS]
    asked = {p["id"] for p in asks}
    recent = [p for p in recent if p["id"] not in asked]
    recent.sort(key=lambda p: _rank(p, now, gravity), reverse=True)
    week = _week_sessions(v)
    summary = discussion.week_summary(v, [s for _, s in week])
    return {"cohort": code,
            "pinned": [_post_view(p, v, cache) for p in pinned],
            "top": [_post_view(p, v, cache) for p in recent[:HOME_TOP]],
            "open_asks": [_post_view(p, v, cache) for p in asks],
            "sessions": {"questions": summary["questions"], "waiting": summary["waiting"],
                         "links": [{"module": m, "session": s} for m, s in week if summary["by_session"].get(s)]}}


@router.put("/board/me")
async def set_me(body: MeBody) -> dict:
    v = community.viewer(None)
    v.user.board_profile = body.board_profile
    v.user.board_asked = True
    store.save_user(v.user)
    return _me_view(v.user)


@router.post("/board")
async def create(body: NewPost, cohort: str | None = None) -> dict:
    v = _open(cohort, write=True)
    if body.category not in {c["code"] for c in categories()}:
        raise HTTPException(400, "Pick a category for your post")
    title = community.clean_text(_one_line(body.title), MAX_TITLE, "title")
    text = community.clean_text(body.body, MAX_BODY) if body.body.strip() else ""
    code = v.require_cohort().code
    if body.image and not (_IMAGE_NAME.match(body.image) and _image_path(code, body.image).is_file()):
        raise HTTPException(400, "That image isn't available. Upload it again.")
    if not community.rate_ok(v.uid, "board-post", POSTS_PER_HOUR):
        raise HTTPException(429, "You've posted a lot this hour. Try again a little later.")
    post = {"id": community.new_id(), "category": body.category, "title": title, "body": text, "image": body.image,
            "author_id": v.uid, "author": v.name, "track": v.track, "staff": v.staff,
            "created_at": community.now_iso(), "edited_at": None, "votes": [], "pinned": False,
            "hidden": False, "comments": []}
    community.update_json(_path(v.require_cohort().code), lambda rows: (rows or []) + [post])
    return _post_view(post, v, {})


@router.post("/board/image")
async def upload_image(file: UploadFile, cohort: str | None = None) -> dict:
    """Store one image for a post in this cohort's board; the post itself is created separately."""
    v = _open(cohort, write=True)
    data = await file.read(community.MAX_IMAGE_BYTES + 1)
    if len(data) > community.MAX_IMAGE_BYTES:
        raise HTTPException(413, "That image is over 5 MB. Try a smaller one or a screenshot.")
    if not community.rate_ok(v.uid, "board-image", IMAGES_PER_HOUR):
        raise HTTPException(429, "You've shared a lot of images this hour. Try again a little later.")
    encoded, ext = community.encode_image(data)
    name = f"{_uploader_tag(v.uid)}-{community.new_id()}.{ext}"
    path = _image_path(v.require_cohort().code, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded)
    return {"image": name}


@router.get("/board/image/{name}")
async def image(name: str, cohort: str | None = None) -> FileResponse:
    if not _IMAGE_NAME.match(name):
        raise HTTPException(404, "No such image")
    v = _open(cohort)
    code = v.require_cohort().code
    path = _image_path(code, name)
    if not path.is_file():
        raise HTTPException(404, "No such image")
    if not v.staff:
        # an image only shows with a visible post; one whose posts are all hidden is gone for learners.
        # An image not yet attached to any post is readable only by whoever uploaded it (the form's preview).
        posts = [p for p in _load(code) if p.get("image") == name]
        if posts and all(p.get("hidden") for p in posts):
            raise HTTPException(404, "No such image")
        if not posts and not name.startswith(f"{_uploader_tag(v.uid)}-"):
            raise HTTPException(404, "No such image")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@router.post("/board/{pid}/vote")
async def vote(pid: str, cohort: str | None = None) -> dict:
    v = _open(cohort, write=True)
    out: dict = {}

    def apply(rows):
        rows = rows or []
        for p in rows:
            if p["id"] == pid and not p.get("hidden"):
                if p["author_id"] == v.uid:
                    raise HTTPException(400, "You can't vote on your own post")
                votes = p.setdefault("votes", [])
                if v.uid in votes:
                    votes.remove(v.uid)
                else:
                    votes.append(v.uid)
                out.update(votes=len(votes), i_voted=v.uid in votes)
        return rows

    community.update_json(_path(v.require_cohort().code), apply)
    if not out:
        raise HTTPException(404, "No such post")
    return out


# ------------------------------------------------------------------ thread, editing, moderation
def _within_window(iso: str) -> bool:
    return community.age_seconds(iso) <= EDIT_WINDOW


def _find(rows: list[dict], pid: str) -> dict:
    for p in rows:
        if p["id"] == pid and not p.get("hidden"):
            return p
    raise HTTPException(404, "No such post")


def _find_comment(p: dict, cid: str) -> dict:
    for c in p.get("comments", []):
        if c["id"] == cid and not c.get("hidden"):
            return c
    raise HTTPException(404, "No such comment")


@router.get("/board/{pid}")
async def get_post(pid: str, cohort: str | None = None) -> dict:
    v = _open(cohort)
    p = _find(_load(v.require_cohort().code), pid)
    cache: dict = {}
    vis = _visible_comments(p)  # oldest first
    children: dict[str | None, list[dict]] = {}
    for c in vis:
        children.setdefault(c.get("parent"), []).append(c)
    thread: list[dict] = []
    # depth first, like Hacker News: each comment, then its replies (oldest first), then the next comment
    stack = [(c, 0) for c in reversed(children.get(None, []))]
    while stack:
        c, depth = stack.pop()
        thread.append({
            "id": c["id"], "parent": c.get("parent"), "depth": depth, "author": c["author"], "track": c.get("track"),
            "staff": bool(c.get("staff")), "profile_line": _profile_line(c["author_id"], cache),
            "text": c["text"], "created_at": c["created_at"], "edited": bool(c.get("edited_at")), "mine": c["author_id"] == v.uid})
        stack += [(r, depth + 1) for r in reversed(children.get(c["id"], []))]
    return {**_post_view(p, v, cache), "closed": bool(v.cohort and v.cohort.closed), "thread": thread}


@router.post("/board/{pid}/comments")
async def add_comment(pid: str, body: NewComment, cohort: str | None = None) -> dict:
    v = _open(cohort, write=True)
    text = community.clean_text(body.text, MAX_COMMENT, "comment")
    if not community.rate_ok(v.uid, "board-comment", COMMENTS_PER_HOUR):
        raise HTTPException(429, "You've commented a lot this hour. Try again a little later.")
    out: dict = {}

    def apply(rows):
        rows = rows or []
        p = _find(rows, pid)
        # any comment can be replied to, at any depth, unless it (or one above it) was hidden
        if body.parent is not None and body.parent not in {c["id"] for c in _visible_comments(p)}:
            raise HTTPException(404, "No such comment")
        c = {"id": community.new_id(), "parent": body.parent, "author_id": v.uid, "author": v.name,
             "track": v.track, "staff": v.staff, "text": text, "created_at": community.now_iso(),
             "edited_at": None, "hidden": False}
        p.setdefault("comments", []).append(c)
        out.update(id=c["id"], parent=c["parent"], author=c["author"], track=c["track"], staff=c["staff"],
                   text=c["text"], created_at=c["created_at"], mine=True)
        return rows

    community.update_json(_path(v.require_cohort().code), apply)
    out["profile_line"] = _profile_line(v.uid)
    return out


@router.patch("/board/{pid}")
async def edit_post(pid: str, body: EditPost, cohort: str | None = None) -> dict:
    v = _open(cohort, write=True)
    title = community.clean_text(_one_line(body.title), MAX_TITLE, "title")
    text = community.clean_text(body.body, MAX_BODY) if body.body.strip() else ""
    out: dict = {}

    def apply(rows):
        rows = rows or []
        p = _find(rows, pid)
        if p["author_id"] != v.uid:
            raise HTTPException(403, "Only the author can edit this post")
        if not _within_window(p["created_at"]):
            raise HTTPException(403, "Posts can be edited for 15 minutes after posting")
        p.update(title=title, body=text, edited_at=community.now_iso())
        out.update(_post_view(p, v, {}))
        return rows

    community.update_json(_path(v.require_cohort().code), apply)
    return out


@router.delete("/board/{pid}")
async def delete_post(pid: str, cohort: str | None = None) -> dict:
    v = _open(cohort, write=True, moderate=True)

    def apply(rows):
        rows = rows or []
        p = _find(rows, pid)
        if not v.staff:
            if p["author_id"] != v.uid:
                raise HTTPException(403, "Only the author can delete this post")
            if not _within_window(p["created_at"]) and _visible_comments(p):
                raise HTTPException(403, "This post has comments, so only staff can remove it now")
        p["hidden"] = True  # keep the data, never show it
        return rows

    community.update_json(_path(v.require_cohort().code), apply)
    return {"ok": True}


@router.patch("/board/{pid}/comments/{cid}")
async def edit_comment(pid: str, cid: str, body: EditComment, cohort: str | None = None) -> dict:
    v = _open(cohort, write=True)
    text = community.clean_text(body.text, MAX_COMMENT, "comment")

    def apply(rows):
        rows = rows or []
        c = _find_comment(_find(rows, pid), cid)
        if c["author_id"] != v.uid:
            raise HTTPException(403, "Only the author can edit this comment")
        if not _within_window(c["created_at"]):
            raise HTTPException(403, "Comments can be edited for 15 minutes after posting")
        c.update(text=text, edited_at=community.now_iso())
        return rows

    community.update_json(_path(v.require_cohort().code), apply)
    return {"id": cid, "text": text}


@router.delete("/board/{pid}/comments/{cid}")
async def delete_comment(pid: str, cid: str, cohort: str | None = None) -> dict:
    v = _open(cohort, write=True, moderate=True)

    def apply(rows):
        rows = rows or []
        c = _find_comment(_find(rows, pid), cid)
        if not v.staff:
            if c["author_id"] != v.uid:
                raise HTTPException(403, "Only the author can delete this comment")
            if not _within_window(c["created_at"]):
                raise HTTPException(403, "Comments can be deleted for 15 minutes after posting")
        c["hidden"] = True
        return rows

    community.update_json(_path(v.require_cohort().code), apply)
    return {"ok": True}


@router.post("/board/{pid}/pin")
async def pin(pid: str, body: PinBody, cohort: str | None = None) -> dict:
    v = _open(cohort, write=True, moderate=True)
    if not v.staff:
        raise HTTPException(403, "Only staff can pin posts")

    def apply(rows):
        rows = rows or []
        p = _find(rows, pid)
        if body.pinned and not p.get("pinned"):
            if sum(1 for r in rows if r.get("pinned") and not r.get("hidden")) >= MAX_PINS:
                raise HTTPException(409, f"Only {MAX_PINS} posts can be pinned. Unpin one first.")
        p["pinned"] = body.pinned
        return rows

    community.update_json(_path(v.require_cohort().code), apply)
    return {"pinned": body.pinned}
