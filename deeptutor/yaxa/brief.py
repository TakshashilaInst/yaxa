"""The brief: each student's own policy brief, built one framework step a week through the course.

The student names a problem of their own in week 2 (any topic in their track; it can change). From week 3 to
week 10 one step of their track's framework opens each Sunday (layers.py: Bardach for APP and DFA, CT23 for TP);
each approved step asks them to do that step for their problem, and to rate themselves on a short self-check.
Earlier steps stay open for revision; nothing is locked or graded. On request Yaxa questions their reasoning, with cited web results and course passages; it never
rewrites their text. In the final week they also take one unseen topic.

Privacy: a brief lives in one file per student and is returned only to that student. No route here, or
anywhere else, gives faculty a student's brief. The Friday brief (sprint_brief.py) reads texts only to
produce anonymised patterns across at least three students.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import grounding, layers, prompting, store
from .access import _me, _short, parse_json_reply
from .catalog import get_catalog
from .llm import ModelUnavailable, complete_text, resolve_for

logger = logging.getLogger(__name__)

MAX_TITLE = 120
MAX_PROBLEM = 4000
MAX_LAYER = 12000
MIN_CRITIQUE_WORDS = 40
KEEP_CRITIQUES = 3
WEB_RESULTS = 5
PASSAGES = 4
RATINGS = ("no", "partly", "yes")
TRACK_DOMAINS = {"TP": "technology policy", "APP": "Indian domestic public policy", "DFA": "foreign policy and strategic affairs"}

router = APIRouter(prefix="/brief")
IST = timezone(timedelta(hours=5, minutes=30))


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today() -> date:
    return datetime.now(IST).date()


# ------------------------------------------------------------------ storage (private, one file per student)
def _path(user_id: str):
    return store.yaxa_root() / "briefs" / f"{store._safe(user_id)}.json"


def load(user_id: str) -> dict[str, Any]:
    data = store._read_json(_path(user_id)) or {}
    data.setdefault("problem", {"title": "", "text": "", "updated_at": ""})
    data.setdefault("steps", {})  # "<framework>/<n>" -> text, ratings, critiques
    data.setdefault("unseen", {"topic": "", "text": "", "proposed_at": "", "updated_at": ""})
    return data


def _save(user_id: str, data: dict[str, Any]) -> None:
    store._write_json(_path(user_id), data)


def _student(user) -> tuple[str, str]:
    """This student's framework key and their cohort's start date ("" without a cohort)."""
    from .schedule import learner_cohort  # noqa: PLC0415 - schedule imports module_page, which imports us

    c = learner_cohort(user)
    track = next((e.track for e in user.enrolments if c and e.cohort == c.code and e.track), None) \
        or next((e.track for e in user.enrolments if e.track), None)
    return layers.framework_key_for(track), (c.start if c else "")


def step_status(user) -> dict[str, Any]:
    """For the week view: this week's step for this student, and whether its task is live and they wrote it."""
    fw, start = _student(user)
    p = layers.plan(start, _today())
    n, f = p["current"], layers.framework(fw)
    s = f.step(n) if f and n else None
    data = load(user.user_id)
    row = data["steps"].get(f"{fw}/{n}", {}) if s else {}
    return {"framework": fw, "week": p["week"], "step": n, "final": p["final"],
            "name_problem": p["week"] == layers.NAME_PROBLEM_WEEK, "title": s.title if s else "",
            "available": bool(s and layers.approved_layer(fw, n)), "written": bool((row.get("text") or "").strip()),
            "problem_named": bool(data["problem"]["title"])}


def step_texts(user_ids: list[str], fw: str, n: int) -> list[str]:
    """The written texts of these students for one step, for anonymised aggregation only (sprint_brief.py)."""
    out = []
    for uid in user_ids:
        text = (load(uid)["steps"].get(f"{fw}/{n}", {}).get("text") or "").strip()
        if text:
            out.append(text)
    return out


# ------------------------------------------------------------------ reading and writing
def _open_step(n: int):
    cu, user = _me()
    fw, start = _student(user)
    f = layers.framework(fw)
    s = f.step(n) if f else None
    if not s:
        raise HTTPException(404, "No such step")
    task = layers.approved_layer(fw, n)
    if not task:
        raise HTTPException(404, "This step doesn't have a task yet")
    if n > layers.plan(start, _today())["open_upto"]:
        opens = layers.step_opens(start, n)
        raise HTTPException(403, f"Step {n} opens on {opens.strftime('%a %-d %b') if opens else 'its Sunday'}")
    return cu, user, f, s, task


@router.get("")
async def get_brief() -> dict[str, Any]:
    cu, user = _me()
    fw, start = _student(user)
    f = layers.framework(fw)
    p = layers.plan(start, _today())
    data = load(cu.id)
    steps = []
    for s in f.steps if f else []:
        is_open = s.n <= p["open_upto"]
        task = layers.approved_layer(fw, s.n) if is_open else None
        mine = data["steps"].get(f"{fw}/{s.n}", {})
        opens = layers.step_opens(start, s.n)
        steps.append({"step": s.n, "title": s.title, "key_question": s.key_question, "open": is_open,
                      "opens": opens.isoformat() if opens else "", "available": bool(task),
                      "prompt": task.prompt if task else "", "self_check": task.self_check if task else [],
                      "text": mine.get("text", ""), "ratings": mine.get("ratings", {}),
                      "critiques": mine.get("critiques", []), "updated_at": mine.get("updated_at", "")})
    return {"problem": data["problem"], "plan": p, "steps": steps, "unseen": data["unseen"],
            "framework": {"key": fw, "title": f.title if f else "", "source": f.source if f else ""}}


class ProblemBody(BaseModel):
    title: str
    text: str = ""


@router.put("/problem")
async def put_problem(body: ProblemBody) -> dict[str, Any]:
    cu, _user = _me()
    title, text = body.title.strip(), body.text.strip()
    if not title:
        raise HTTPException(400, "Give your problem a name")
    if len(title) > MAX_TITLE or len(text) > MAX_PROBLEM:
        raise HTTPException(413, "That's too long: a name and a short paragraph are enough")
    data = load(cu.id)
    data["problem"] = {"title": title, "text": text, "updated_at": now()}
    _save(cu.id, data)
    return data["problem"]


class StepBody(BaseModel):
    text: str = ""
    ratings: dict[str, str] = Field(default_factory=dict)  # self-check index -> no | partly | yes


@router.put("/steps/{n}")
async def put_step(n: int, body: StepBody) -> dict[str, Any]:
    cu, _user, f, _s, task = _open_step(n)
    if len(body.text) > MAX_LAYER:
        raise HTTPException(413, "That's too long for one step")
    for k, v in body.ratings.items():
        if v not in RATINGS or not k.isdigit() or int(k) >= len(task.self_check):
            raise HTTPException(400, "Rate each statement no, partly or yes")
    data = load(cu.id)
    row = data["steps"].setdefault(f"{f.key}/{n}", {})
    row.update({"text": body.text.strip(), "ratings": dict(body.ratings), "updated_at": now()})
    _save(cu.id, data)
    return row


# ------------------------------------------------------------------ critique on request
CRITIQUE_PROMPT = """\
You are Yaxa, questioning a working professional's reasoning in their own policy brief for a Takshashila course.
They are doing one step of a policy-analysis framework on a problem they chose. Your job is to make their thinking sharper.
- Never rewrite their text and never draft sentences for their brief. Do not offer improved versions.
- Do say plainly when something is wrong, and why ("that's a symptom, not a market failure, because...").
- Ask 2-4 pointed questions that expose gaps: missing actors, untested assumptions, evidence they need, what
  this step would make them notice.
- Use the web results [W1]... and course passages [C1]... for facts, and cite them inline. Never invent sources.
  If a result is irrelevant, ignore it.
- Under 250 words, second person, plain text, no markdown headings. Reply with the critique only.
Takshashila's usage: "State" means the political institution in Max Weber's sense, never an Indian
sub-national state."""


def _web_search(query: str) -> list[dict[str, str]]:
    """Web results for a critique. DuckDuckGo needs no key, so this works whichever model the student uses."""
    from deeptutor.services.search import web_search

    r = web_search(query, provider="duckduckgo")
    return [{"title": str(x.get("title") or ""), "url": str(x.get("url") or ""), "snippet": str(x.get("snippet") or "")}
            for x in (r.get("search_results") or [])[:WEB_RESULTS] if x.get("url")]


async def _critique(cu, user, *, context: str, kb: str, corpus: str, task: str, problem: str, text: str) -> dict[str, Any]:
    if len(text.split()) < MIN_CRITIQUE_WORDS:
        raise HTTPException(400, f"Write at least {MIN_CRITIQUE_WORDS} words first: Yaxa questions your reasoning, it doesn't start it")
    try:
        config = resolve_for(cu.id)
    except ModelUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    if not store.count_turn(user, get_catalog().settings.daily_turn_limit):
        raise HTTPException(429, "You've reached today's question limit. It resets tomorrow.")
    query = f"{problem or ' '.join(text.split()[:12])} India"
    try:
        web = await asyncio.to_thread(_web_search, query)
    except Exception:  # noqa: BLE001 - critique still works from the course passages
        logger.warning("yaxa brief: web search failed", exc_info=True)
        web = []
    passages = []
    if kb:
        try:
            passages = await grounding.retrieve(kb, f"{task} {problem}", PASSAGES, corpus=corpus)
        except Exception:  # noqa: BLE001
            logger.warning("yaxa brief: retrieval failed", exc_info=True)
    web_block = "\n".join(f"[W{i}] {w['title']} ({w['url']}): {w['snippet']}" for i, w in enumerate(web, 1)) or "(none)"
    course_block = "\n\n".join(f"[C{i}] {prompting.passage_label(p)}\n{p.get('text', '')}" for i, p in enumerate(passages, 1)) or "(none)"
    context = (context + f"\n\nThe task: {task}\n\nTheir problem: {problem or '(not named yet)'}"
               f"\n\nWeb results:\n{web_block}\n\nCourse passages:\n{course_block}\n\nTheir text:\n{text}")
    for _attempt in range(2):
        try:
            reply = await complete_text(config, [{"role": "system", "content": CRITIQUE_PROMPT},
                                                 {"role": "user", "content": context}], max_tokens=1600)
        except Exception as exc:
            logger.exception("yaxa brief: critique failed")
            raise HTTPException(502, f"Yaxa couldn't reach its model: {type(exc).__name__}") from exc
        data = parse_json_reply(reply) if reply.lstrip().startswith(("{", "```")) else None
        text_out = data.get("critique") if isinstance(data, dict) else reply  # plain text; older prompts asked for JSON
        if isinstance(text_out, str) and text_out.strip():
            sources = [{"ref": f"W{i}", "title": w["title"], "url": w["url"]} for i, w in enumerate(web, 1)]
            sources += [{"ref": f"C{i}", "title": prompting.passage_label(p), "url": ""} for i, p in enumerate(passages, 1)]
            return {"critique": text_out.strip(), "sources": sources, "at": now()}
        logger.warning("yaxa brief: unusable critique: %s", _short(reply, 300))
    raise HTTPException(502, "Yaxa couldn't write a critique just now. Try again.")


@router.post("/steps/{n}/critique")
async def critique(n: int) -> dict[str, Any]:
    cu, user, f, s, task = _open_step(n)
    data = load(cu.id)
    row = data["steps"].get(f"{f.key}/{n}", {})
    out = await _critique(cu, user, context=layers.step_block(f, s), kb=f.kb, corpus=f.title, task=task.prompt,
                          problem=data["problem"]["title"], text=(row.get("text") or "").strip())
    data = load(cu.id)  # re-read: the model call took a while
    row = data["steps"].setdefault(f"{f.key}/{n}", {})
    row["critiques"] = (row.get("critiques") or [])[-(KEEP_CRITIQUES - 1):] + [out]
    _save(cu.id, data)
    return out


# ------------------------------------------------------------------ the final week's unseen topic
UNSEEN_PROMPT = """\
Propose one fresh, real policy problem for a working professional at the end of a Takshashila public policy
course to analyse unaided with everything they learned (the policy system, State and government, types of
intervention, markets and market failures, complexity, and a step-by-step policy-analysis framework). It must be in the domain given,
current, concrete, and Indian or with clear Indian stakes. One line, under 20 words, no explanation.

Reply with JSON only, no other text:
{"topic": "<text>"}"""


class UnseenBody(BaseModel):
    replace: bool = False


class UnseenText(BaseModel):
    text: str


@router.post("/unseen")
async def propose_unseen(body: UnseenBody) -> dict[str, Any]:
    cu, user = _me()
    data = load(cu.id)
    if (data["unseen"].get("text") or "").strip() and not body.replace:
        raise HTTPException(409, "You've already written on your unseen topic")
    try:
        config = resolve_for(cu.id, light=True)  # one-line topic suggestion: simple
    except ModelUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    track = next((e.track for e in user.enrolments if e.track), None)
    domain = TRACK_DOMAINS.get(track or "", "public policy")
    avoid = data["problem"]["title"]
    try:
        reply = await complete_text(config, [{"role": "system", "content": UNSEEN_PROMPT},
                                             {"role": "user", "content": f"Domain: {domain}. Not this one: {avoid or '-'}"}],
                                    max_tokens=200)
    except Exception as exc:
        raise HTTPException(502, f"Yaxa couldn't reach its model: {type(exc).__name__}") from exc
    topic = str((parse_json_reply(reply) or {}).get("topic") or "").strip()
    if not topic:
        raise HTTPException(502, "Yaxa couldn't propose a topic just now. Try again.")
    data = load(cu.id)
    data["unseen"] = {"topic": topic[:200], "text": "", "proposed_at": now(), "updated_at": ""}
    _save(cu.id, data)
    return data["unseen"]


@router.put("/unseen")
async def put_unseen(body: UnseenText) -> dict[str, Any]:
    cu, _user = _me()
    data = load(cu.id)
    if not data["unseen"].get("topic"):
        raise HTTPException(404, "Ask Yaxa for an unseen topic first")
    if len(body.text) > MAX_LAYER:
        raise HTTPException(413, "That's too long")
    data["unseen"].update({"text": body.text.strip(), "updated_at": now()})
    _save(cu.id, data)
    return data["unseen"]


@router.post("/unseen/critique")
async def critique_unseen() -> dict[str, Any]:
    cu, user = _me()
    u = load(cu.id)["unseen"]
    if not u.get("topic"):
        raise HTTPException(404, "Ask Yaxa for an unseen topic first")
    out = await _critique(cu, user, context="The final week: an unseen topic.", kb="", corpus="",
                          task="Analyse an unseen topic with the whole framework, unaided.",
                          problem=u["topic"], text=(u.get("text") or "").strip())
    data = load(cu.id)
    data["unseen"]["critiques"] = (data["unseen"].get("critiques") or [])[-(KEEP_CRITIQUES - 1):] + [out]
    _save(cu.id, data)
    return out


# ------------------------------------------------------------------ ownership: download it
@router.get("/export")
async def export() -> Response:
    b = await get_brief()
    title = b["problem"]["title"] or "My policy brief"
    parts = [f"# {title}", ""]
    if b["problem"]["text"]:
        parts += [b["problem"]["text"], ""]
    for r in b["steps"]:
        if not r["text"]:
            continue
        parts += [f"## Step {r['step']} · {r['title']}", "", f"*{r['prompt'] or r['key_question']}*", "", r["text"], ""]
        rated = [f"- {q}: {r['ratings'][str(i)]}" for i, q in enumerate(r["self_check"]) if str(i) in r["ratings"]]
        if rated:
            parts += ["Self-check:", *rated, ""]
    u = b["unseen"]
    if u.get("topic") and u.get("text"):
        parts += [f"## Unseen topic: {u['topic']}", "", u["text"], ""]
    return Response("\n".join(parts), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="my-policy-brief.md"'})
