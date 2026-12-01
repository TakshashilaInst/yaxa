"""Cohort board: a Hacker News-style board for each cohort.

Posts sit in categories, can be upvoted once per person (never your own), and rank by
``(votes + 1) / (age_hours + 2) ** gravity``. Every track in a cohort sees every post; a learner
always gets their own cohort. Voter ids are never returned. Ranking is computed when the board is
read. The author's profile line follows their current choice, so it is computed on read too.
A closed cohort's board is read-only. Stored in ``<data>/yaxa/board/<COHORT>.json``. No model
calls; board text is never logged or indexed.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import community, store
from .catalog import _read_yaml, get_catalog

router = APIRouter()

MAX_TITLE = 120
MAX_BODY = 3000
POSTS_PER_HOUR = 5


class NewPost(BaseModel):
    category: str
    title: str
    body: str = ""


def categories() -> list[dict]:
    raw = _read_yaml("board.yaml") or {}
    return [{"code": c["code"], "label": c["label"], "hint": c.get("hint", "")} for c in raw.get("categories", [])]


def _path(code: str):
    return community.root("board", f"{code}.json")


def _load(cohort: str) -> list[dict]:
    data = store._read_json(_path(cohort))
    return data if isinstance(data, list) else []


def _hours_old(iso: str, now: float) -> float:
    try:
        return max(0.0, (now - datetime.fromisoformat(iso).timestamp()) / 3600)
    except ValueError:
        return float("inf")


def _rank(post: dict, now: float, gravity: float) -> float:
    return (len(post.get("votes", [])) + 1) / (_hours_old(post["created_at"], now) + 2) ** gravity


def _line(user: store.YaxaUser) -> str:
    return " · ".join(p for p in (user.profile.get("field", ""), user.profile.get("current_role", "")) if p)


def _profile_line(p: dict) -> str:
    # computed on read, so an author who turns the line off loses it from old posts too
    user = store.load_user(p["author_id"])
    return _line(user) if user.board_profile else ""


def _post_view(p: dict, v: community.Viewer) -> dict:
    return {
        "id": p["id"], "category": p["category"], "title": p["title"], "body": p.get("body", ""),
        "image": p.get("image") or "", "author": p["author"], "track": p.get("track"),
        "staff": bool(p.get("staff")), "profile_line": _profile_line(p), "created_at": p["created_at"],
        "votes": len(p.get("votes", [])), "i_voted": v.uid in p.get("votes", []),
        "mine": p["author_id"] == v.uid, "pinned": bool(p.get("pinned")),
        "comments": sum(1 for c in p.get("comments", []) if not c.get("hidden")),
    }


def _open(cohort: str | None, *, write: bool = False) -> community.Viewer:
    # learners always get their own cohort; staff get the one they name
    v = community.viewer(cohort)
    c = v.require_cohort()
    if write and c.closed:
        raise HTTPException(403, f"{c.code} is closed; its board is read-only")
    return v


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
    now = datetime.now(timezone.utc).timestamp()
    gravity = get_catalog().settings.board_gravity
    if sort == "new":
        rows.sort(key=lambda p: p["created_at"], reverse=True)
    else:
        rows.sort(key=lambda p: _rank(p, now, gravity), reverse=True)
    rows.sort(key=lambda p: not p.get("pinned"))  # stable: pinned first, order kept within each group
    return {"cohort": code, "closed": bool(v.cohort and v.cohort.closed),
            "posts": [_post_view(p, v) for p in rows],
            "me": {"board_profile": v.user.board_profile, "board_asked": v.user.board_asked,
                   "line": _line(v.user)}}


@router.post("/board")
async def create(body: NewPost, cohort: str | None = None) -> dict:
    v = _open(cohort, write=True)
    if body.category not in {c["code"] for c in categories()}:
        raise HTTPException(400, "Pick a category for your post")
    title = community.clean_text(body.title, MAX_TITLE, "title")
    text = community.clean_text(body.body, MAX_BODY) if body.body.strip() else ""
    if not community.rate_ok(v.uid, "board-post", POSTS_PER_HOUR):
        raise HTTPException(429, "You've posted a lot this hour. Try again a little later.")
    post = {"id": community.new_id(), "category": body.category, "title": title, "body": text, "image": "",
            "author_id": v.uid, "author": v.name, "track": v.track, "staff": v.staff,
            "created_at": community.now_iso(), "edited_at": None, "votes": [], "pinned": False,
            "hidden": False, "comments": []}
    community.update_json(_path(v.require_cohort().code), lambda rows: (rows or []) + [post])
    return _post_view(post, v)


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
                if v.uid in p["votes"]:
                    p["votes"].remove(v.uid)
                else:
                    p["votes"].append(v.uid)
                out.update(votes=len(p["votes"]), i_voted=v.uid in p["votes"])
        return rows

    community.update_json(_path(v.require_cohort().code), apply)
    if not out:
        raise HTTPException(404, "No such post")
    return out
