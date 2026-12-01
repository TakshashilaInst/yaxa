"""Friday brief additions: what the week's Learn sessions and this week's brief step say about the cohort.

For each session in the window, faculty see how many students explained the idea back, the common gaps in
their explanations, and a suggested debate framing for Saturday. Separately, for this week's brief step (one per
framework the cohort uses: Bardach, CT23), how many wrote it and the common weaknesses across what they wrote.
The brief follows its own weekly steps, so session patterns never see brief texts. Everything is anonymised:
- no names or ids reach the model or the page;
- brief texts are used only when at least MIN_WRITERS students wrote the step;
- any pattern that copies five words in a row from a brief, or names a student's problem, is dropped.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import hashlib
import json
import logging
import re
from typing import Any

from fastapi import APIRouter, HTTPException

from . import brief, cases, community, layers, store
from .access import _me, _privileged, parse_json_reply
from .catalog import get_catalog
from .cohort import _staff_ids
from .llm import ModelUnavailable, complete_text, resolve_for
from .schedule import IST, load_cohort

logger = logging.getLogger(__name__)

DAYS_BACK = 7  # sessions just held, whose Learn week has ended
DAYS_AHEAD = 7  # sessions coming up, whose Learn week is under way
MIN_WRITERS = 3  # fewer than this: counts only, so no one's work can be singled out
MAX_TEXT = 1500  # characters of each step text sent to the model
QUOTE_RUN = 5  # this many words in a row copied from a brief means a quotation

router = APIRouter(prefix="/sprint")


def _module_of(session: str):
    return next((m for m in get_catalog().modules.values() if any(u.id == session for u in m.units)), None)


def _members(cohort: str) -> list[str]:
    staff = _staff_ids()
    return [u.user_id for u in store.list_users()
            if u.user_id not in staff and any(e.cohort == cohort for e in u.enrolments)]


def sprint_data(cohort: str, now: datetime | None = None) -> list[dict[str, Any]]:
    """Counts per session (no text), for sessions from DAYS_BACK ago to DAYS_AHEAD ahead."""
    c = load_cohort(cohort)
    if not c:
        return []
    today = (now or datetime.now(IST)).astimezone(IST).date()
    members = _members(cohort)
    out = []
    for sess in sorted(c.sessions, key=lambda x: (x.date, x.time)):
        try:
            d = date.fromisoformat(sess.date)
        except ValueError:
            continue
        if not today - timedelta(days=DAYS_BACK) <= d <= today + timedelta(days=DAYS_AHEAD):
            continue
        mod = _module_of(sess.code)
        if not mod:
            continue
        case = cases.approved_case(mod.code, sess.code)
        if not case:
            continue
        rows = [cases.learn_progress(uid).get(f"{mod.code}/{sess.code}", {}) for uid in members]
        started = [r for r in rows if r.get("status") in ("in_progress", "tried", "explained")]
        out.append({"module": mod.code, "session": sess.code, "title": next(u.title for u in mod.units if u.id == sess.code),
                    "date": sess.date, "enrolled": len(members),
                    "learn": {"case": bool(case), "started": len(started),
                              "explained": sum(1 for r in started if r.get("status") == "explained")}})
    return out


def _by_framework(cohort: str) -> dict[str, list[str]]:
    """The cohort's students grouped by their track's brief framework."""
    staff = _staff_ids()
    out: dict[str, list[str]] = {}
    for u in store.list_users():
        e = next((e for e in u.enrolments if e.cohort == cohort), None)
        if e and u.user_id not in staff:
            out.setdefault(layers.framework_key_for(e.track), []).append(u.user_id)
    return out


def step_data(cohort: str, now: datetime | None = None) -> list[dict[str, Any]]:
    """This week's brief step, one row per framework the cohort's students use (counts only, no text)."""
    c = load_cohort(cohort)
    if not c:
        return []
    today = (now or datetime.now(IST)).astimezone(IST).date()
    n = layers.plan(c.start, today)["current"] if c.start else 0
    if not n:
        return []
    out = []
    for fw, members in sorted(_by_framework(cohort).items()):
        f = layers.framework(fw)
        if not f:
            continue
        out.append({"framework": fw, "framework_title": f.title, "step": n, "title": f.step(n).title,
                    "available": layers.approved_layer(fw, n) is not None, "enrolled": len(members),
                    "written": len(brief.step_texts(members, fw, n))})
    return out


# ------------------------------------------------------------------ patterns, via the model
PATTERN_PROMPT = """\
You prepare part of a Friday brief for faculty of a Takshashila public policy course, ahead of Saturday's live
session. You get, for one session: the session's idea and what students' explain-back attempts were still missing
(each line one student's attempt).
- "gaps": up to 3 common gaps in understanding the idea, each a short phrase with how common it is ("about half
  ...", "several ..."). Empty if there are no attempts.
- "debate": one question that would make a good Saturday debate, built on these gaps, under 30 words.
Takshashila's usage: "State" means the political institution in Max Weber's sense. Plain text, no markdown.

Reply with JSON only, no other text:
{"gaps": ["..."], "debate": "..."}"""

STEP_PROMPT = """\
You prepare part of a Friday brief for faculty of a Takshashila public policy course. Each student is writing a
policy brief on a problem of their own, one framework step a week. You get this week's step and the anonymous
texts students wrote for it.
- "weaknesses": up to 3 common weaknesses across the texts in doing this step ("most listed only two
  alternatives and left out non-intervention"), each with how common it is. Patterns across students only.
  Never quote, never paraphrase one student's text, never mention anyone's specific problem or topic.
Takshashila's usage: "State" means the political institution in Max Weber's sense. Plain text, no markdown.

Reply with JSON only, no other text:
{"weaknesses": ["..."]}"""


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def _runs(text: str, n: int = QUOTE_RUN) -> set[tuple[str, ...]]:
    w = _words(text)
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}


def _safe_items(items: list[str], texts: list[str], titles: list[str]) -> list[str]:
    """Drop anything that quotes a brief or names a student's problem."""
    quoted = set().union(*(_runs(t) for t in texts)) if texts else set()
    titles = [t.lower() for t in titles if len(t) >= 4]
    keep = []
    for item in items:
        if _runs(item) & quoted or any(t in item.lower() for t in titles):
            continue
        keep.append(item)
    return keep


def _cache_path(cohort: str, key: str):
    return community.root("sprint", store._safe(cohort)) / f"{store._safe(key)}.json"


async def _ask(cu, system: str, user_text: str) -> dict[str, Any]:
    try:
        config = resolve_for(cu.id)
    except ModelUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    reply = await complete_text(config, [{"role": "system", "content": system},
                                         {"role": "user", "content": user_text}], max_tokens=1200)
    return parse_json_reply(reply) or {}


def _as_list(data: dict, k: str) -> list[str]:
    return [str(x).strip() for x in data.get(k) or [] if str(x).strip()][:3]


async def patterns(cu, cohort: str, sess: dict[str, Any], refresh: bool) -> dict[str, Any]:
    """A session's explain-back gaps and a debate question. Brief texts are never used here."""
    module, session = sess["module"], sess["session"]
    missing = []
    for uid in _members(cohort):
        attempts = cases.learn_progress(uid).get(f"{module}/{session}", {}).get("attempts") or []
        if attempts:
            missing.append([str(m) for m in attempts[-1].get("missing") or []])
    if not missing:
        return {"gaps": [], "debate": "", "note": "No explain-back attempts yet."}
    fingerprint = hashlib.sha256(json.dumps(missing).encode()).hexdigest()
    path = _cache_path(cohort, f"{module}__{session}")
    cached = store._read_json(path)
    if cached and cached.get("fingerprint") == fingerprint and not refresh:
        return cached["result"]
    case = cases.approved_case(module, session)
    parts = [f"Session {session}: {sess['title']}"]
    if case:
        parts.append("The idea, as faculty described it for the case:\n" + "\n".join(f"- {g}" for g in case.grasp))
    parts.append("Explain-back attempts, still missing:\n" + "\n".join(
        f"- {'; '.join(m) if m else '(nothing missing)'}" for m in missing))
    data = await _ask(cu, PATTERN_PROMPT, "\n\n".join(parts))
    result = {"gaps": _as_list(data, "gaps"), "debate": str(data.get("debate") or "").strip(), "note": ""}
    community.update_json(path, lambda _old: {"fingerprint": fingerprint, "result": result})
    return result


async def step_patterns(cu, cohort: str, row: dict[str, Any], refresh: bool) -> dict[str, Any]:
    """Common weaknesses in this week's brief step, only once MIN_WRITERS students wrote it."""
    fw, n = row["framework"], row["step"]
    members = _by_framework(cohort).get(fw, [])
    texts = brief.step_texts(members, fw, n)
    if len(texts) < MIN_WRITERS:
        note = (f"Fewer than {MIN_WRITERS} students wrote this step, so their briefs aren't summarised."
                if texts else "No one has written this step yet.")
        return {"weaknesses": [], "note": note}
    titles = [brief.load(uid)["problem"]["title"] for uid in members]
    fingerprint = hashlib.sha256(json.dumps(texts).encode()).hexdigest()
    path = _cache_path(cohort, f"step__{fw}__{n}")
    cached = store._read_json(path)
    if cached and cached.get("fingerprint") == fingerprint and not refresh:
        return cached["result"]
    f = layers.framework(fw)
    task = layers.approved_layer(fw, n)
    head = layers.step_block(f, f.step(n)) + (f"\nThe task: {task.prompt}" if task else "")
    data = await _ask(cu, STEP_PROMPT, head + "\n\nTexts:\n\n" + "\n\n---\n\n".join(t[:MAX_TEXT] for t in texts))
    result = {"weaknesses": _safe_items(_as_list(data, "weaknesses"), texts, titles), "note": ""}
    community.update_json(path, lambda _old: {"fingerprint": fingerprint, "result": result})
    return result


@router.get("/brief")
async def sprint(cohort: str, refresh: bool = False) -> dict[str, Any]:
    cu, user = _me()
    if not _privileged(cu, user):
        raise HTTPException(403, "The cohort brief is for faculty")
    if not load_cohort(cohort):
        raise HTTPException(404, "No such cohort")
    sessions = sprint_data(cohort)
    for sess in sessions:
        try:
            sess |= await patterns(cu, cohort, sess, refresh)
            sess["error"] = None
        except Exception as exc:  # noqa: BLE001 - the counts are still worth showing
            logger.warning("yaxa sprint: patterns failed", exc_info=True)
            sess |= {"gaps": [], "debate": "", "note": "", "error": f"Couldn't summarise: {type(exc).__name__}"}
    steps = step_data(cohort)
    for row in steps:
        try:
            row |= await step_patterns(cu, cohort, row, refresh)
            row["error"] = None
        except Exception as exc:  # noqa: BLE001
            logger.warning("yaxa sprint: step patterns failed", exc_info=True)
            row |= {"weaknesses": [], "note": "", "error": f"Couldn't summarise: {type(exc).__name__}"}
    from . import board  # late: board imports catalog and layers, as this module does

    return {"cohort": cohort, "sessions": sessions, "steps": steps, "board": board.week_digest(cohort)}
