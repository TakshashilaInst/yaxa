"""The brief's eight steps: what each week asks the student to add to their own policy brief.

Each student builds one brief, through the course, on a problem of their own choosing. The brief follows a
framework, not the session sequence: Bardach's eightfold path for the APP and DFA tracks, and Takshashila's
framework for governing emerging technologies (CT23) for TP. Weeks are counted from the cohort's start, each
starting on a Sunday. Week 2: name the problem. Weeks 3-10: one step a week, never two at once; a step opens on
the Sunday of its week and earlier steps stay open. After that: revise the whole brief and take an unseen topic.

Yaxa drafts each step's task and a 3-5 statement self-check from the framework's guidance; faculty edit and
approve once per framework (programme-level, not per cohort). Students see approved steps only. The briefs
themselves live in brief.py and are private to each student.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import community, store
from .access import _me, _privileged, _short, parse_json_reply
from .catalog import _read_yaml, get_catalog
from .llm import ModelUnavailable, complete_text, resolve_for

logger = logging.getLogger(__name__)

MIN_PROMPT_WORDS = 8
MAX_PROMPT_WORDS = 160
MIN_CHECKS = 3
MAX_CHECKS = 5
N_STEPS = 8
STEPS_FROM_WEEK = 3  # step 1 in cohort week 3, step 8 in week 10
NAME_PROBLEM_WEEK = 2

FRAMEWORKS = ("bardach", "ct23")
TRACK_FRAMEWORK = {"APP": "bardach", "DFA": "bardach", "TP": "ct23"}

admin_router = APIRouter(prefix="/layers/admin")


# ------------------------------------------------------------------ the frameworks
class Step(BaseModel):
    n: int
    title: str
    key_question: str
    guidance: str


class Framework(BaseModel):
    key: str
    title: str
    source: str = ""
    kb: str = ""
    steps: list[Step]

    def step(self, n: int) -> Step | None:
        return next((s for s in self.steps if s.n == n), None)


def framework(key: str) -> Framework | None:
    if key not in FRAMEWORKS:
        return None
    data = _read_yaml(f"frameworks/{key}.yaml")
    return Framework(**data) if data else None


def framework_key_for(track: str | None) -> str:
    return TRACK_FRAMEWORK.get(track or "", "bardach")


def _tracks(key: str) -> list[str]:
    return sorted(t for t, f in TRACK_FRAMEWORK.items() if f == key)


# ------------------------------------------------------------------ cohort weeks
def _sunday(d: date) -> date:
    return d - timedelta(days=(d.weekday() + 1) % 7)


def cohort_week(start: str, today: date) -> int | None:
    """1 for the week (Sunday to Saturday) holding the cohort's start date; 0 or less before it; None if no start."""
    try:
        first = _sunday(date.fromisoformat(start))
    except (TypeError, ValueError):
        return None
    return (_sunday(today) - first).days // 7 + 1


def plan(start: str, today: date) -> dict[str, Any]:
    """Where a cohort is in the brief: the week, this week's step (0 if none), the highest open step, final week.

    Without a start date (staff, demo accounts) every step is open."""
    week = cohort_week(start, today)
    if week is None:
        return {"week": None, "current": 0, "open_upto": N_STEPS, "final": True}
    step = week - STEPS_FROM_WEEK + 1
    if step > N_STEPS:
        return {"week": week, "current": 0, "open_upto": N_STEPS, "final": True}
    return {"week": week, "current": max(step, 0), "open_upto": max(step, 0), "final": False}


def step_opens(start: str, n: int) -> date | None:
    """The Sunday step n opens for a cohort starting on `start`."""
    try:
        first = _sunday(date.fromisoformat(start))
    except (TypeError, ValueError):
        return None
    return first + timedelta(weeks=STEPS_FROM_WEEK - 1 + n - 1)


# ------------------------------------------------------------------ step tasks (faculty-approved)
class Layer(BaseModel):
    framework: str
    step: int
    status: Literal["draft", "approved"] = "draft"
    version: int = 1
    prompt: str = ""  # the step task, addressed to the student
    self_check: list[str] = Field(default_factory=list)  # statements the student rates themselves on
    approved_by: str = ""
    approved_at: str = ""


def validate(layer: Layer) -> list[str]:
    problems = []
    n = len(layer.prompt.split())
    if n < MIN_PROMPT_WORDS:
        problems.append(f"The step task is too short ({n} words; at least {MIN_PROMPT_WORDS})")
    if n > MAX_PROMPT_WORDS:
        problems.append(f"The step task is too long ({n} words; at most {MAX_PROMPT_WORDS})")
    checks = [c for c in layer.self_check if c.strip()]
    if not MIN_CHECKS <= len(checks) <= MAX_CHECKS:
        problems.append(f"Give {MIN_CHECKS}-{MAX_CHECKS} self-check statements (now {len(checks)})")
    return problems


def _path(fw: str, step: int):
    return community.root("brief-steps", store._safe(fw)) / f"{int(step)}.json"


def load_layer(fw: str, step: int) -> Layer | None:
    data = store._read_json(_path(fw, step))
    return Layer(**data) if data else None


def save_layer(layer: Layer) -> None:
    store._write_json(_path(layer.framework, layer.step), layer.model_dump())


def approved_layer(fw: str, step: int) -> Layer | None:
    layer = load_layer(fw, step)
    return layer if layer and layer.status == "approved" else None


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ------------------------------------------------------------------ faculty: draft, edit, approve
DRAFT_PROMPT = """\
Takshashila's public policy course for working professionals asks each student to build one policy brief, through
the course, on a problem of their own choosing (any topic in their track). The brief follows a framework, one step
a week. Write the task for the step given.
- "prompt": the step task, 25-90 words, addressed to the student ("your problem"). It asks them to do this step
  for their own problem, building on the steps before. It must work for any problem in the track. Never ask for a
  grade or word count.
- "self_check": 3-5 short first-person statements the student rates themselves on after writing
  ("I included non-intervention as an option"). They check use of the step, not style.
Takshashila's usage: "State" means the political institution in Max Weber's sense, never an Indian sub-national
state. Plain text, no markdown.

Reply with JSON only, no other text:
{"prompt": "<text>", "self_check": ["<statement>", ...]}"""


class EditBody(BaseModel):
    prompt: str
    self_check: list[str]


def _require_staff():
    cu, user = _me()
    if not _privileged(cu, user):
        raise HTTPException(403, "Brief steps are edited by faculty")
    return cu, user


def _need(fw: str, step: int) -> tuple[Framework, Step]:
    f = framework(fw)
    s = f.step(step) if f else None
    if not f or not s:
        raise HTTPException(404, "No such brief step")
    return f, s


def step_block(f: Framework, s: Step) -> str:
    """The step as the model sees it, for drafting the task and questioning a student's reasoning."""
    return (f"Framework: {f.title} ({f.source}).\nStep {s.n} of {N_STEPS}: {s.title}.\n"
            f"Key question: {s.key_question}\nGuidance:\n{s.guidance.strip()}")


def _staff_name(cu, user) -> str:
    name = (user.display_name or cu.id or "").strip()
    return name.split("@")[0] if "@" in name else name


def _parse(data: dict | None, fw: str, step: int) -> Layer | None:
    if not isinstance(data, dict):
        return None
    layer = Layer(framework=fw, step=step, prompt=str(data.get("prompt") or "").strip(),
                  self_check=[str(c).strip() for c in data.get("self_check") or [] if str(c).strip()])
    return None if validate(layer) else layer


async def _draft(cu, user, fw: str, step: int) -> Layer:
    f, s = _need(fw, step)
    try:
        config = resolve_for(cu.id)
    except ModelUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    if not store.count_turn(user, get_catalog().settings.daily_turn_limit):
        raise HTTPException(429, "You've reached today's limit. It resets tomorrow.")
    earlier = "; ".join(f"{x.n}. {x.title}" for x in f.steps if x.n < step) or "none"
    context = step_block(f, s) + f"\n\nSteps the student has already done: {earlier}."
    for _attempt in range(2):
        try:
            reply = await complete_text(config, [{"role": "system", "content": DRAFT_PROMPT},
                                                 {"role": "user", "content": context}], max_tokens=1200)
        except Exception as exc:
            logger.exception("yaxa layers: drafting failed")
            raise HTTPException(502, f"Yaxa couldn't reach its model: {type(exc).__name__}") from exc
        layer = _parse(parse_json_reply(reply), fw, step)
        if layer:
            return layer
        logger.warning("yaxa layers: unusable draft: %s", _short(reply, 300))
    raise HTTPException(502, "Yaxa's draft didn't follow the rules twice. Try again.")


def _out(f: Framework, s: Step, layer: Layer | None) -> dict[str, Any]:
    base = layer.model_dump() if layer else {"framework": f.key, "step": s.n, "status": "none", "version": 0,
                                             "prompt": "", "self_check": []}
    return base | {"framework_title": f.title, "title": s.title, "key_question": s.key_question, "guidance": s.guidance}


@admin_router.get("")
async def admin_list() -> list[dict[str, Any]]:
    _require_staff()
    out = []
    for key in FRAMEWORKS:
        f = framework(key)
        if not f:
            continue
        steps = []
        for s in f.steps:
            layer = load_layer(key, s.n)
            steps.append({"step": s.n, "title": s.title, "status": layer.status if layer else "none"})
        out.append({"key": key, "title": f.title, "source": f.source, "tracks": _tracks(key), "steps": steps})
    return out


@admin_router.get("/{fw}/{step}")
async def admin_get(fw: str, step: int) -> dict[str, Any]:
    _require_staff()
    f, s = _need(fw, step)
    return _out(f, s, load_layer(fw, step))


@admin_router.post("/{fw}/{step}/draft")
async def admin_draft(fw: str, step: int) -> dict[str, Any]:
    cu, user = _require_staff()
    f, s = _need(fw, step)
    old = load_layer(fw, step)
    layer = await _draft(cu, user, fw, step)
    layer.version = (old.version + 1) if old else 1
    save_layer(layer)  # a fresh draft is never live
    return _out(f, s, layer)


@admin_router.put("/{fw}/{step}")
async def admin_save(fw: str, step: int, body: EditBody) -> dict[str, Any]:
    _require_staff()
    f, s = _need(fw, step)
    old = load_layer(fw, step) or Layer(framework=fw, step=step, version=0)
    layer = old.model_copy(update={"prompt": body.prompt.strip(), "version": old.version + 1,
                                   "self_check": [c.strip() for c in body.self_check if c.strip()]})
    problems = validate(layer)
    if problems:
        raise HTTPException(400, {"problems": problems})
    save_layer(layer)  # edits keep an approved step approved
    return _out(f, s, layer)


@admin_router.post("/{fw}/{step}/approve")
async def admin_approve(fw: str, step: int) -> dict[str, Any]:
    cu, user = _require_staff()
    f, s = _need(fw, step)
    layer = load_layer(fw, step)
    if not layer:
        raise HTTPException(404, "Draft the step first")
    problems = validate(layer)
    if problems:
        raise HTTPException(400, {"problems": problems})
    layer.status, layer.approved_by, layer.approved_at = "approved", _staff_name(cu, user), now()
    save_layer(layer)
    return _out(f, s, layer)


@admin_router.post("/{fw}/{step}/unpublish")
async def admin_unpublish(fw: str, step: int) -> dict[str, Any]:
    _require_staff()
    f, s = _need(fw, step)
    layer = load_layer(fw, step)
    if not layer:
        raise HTTPException(404, "No task for this step")
    layer.status = "draft"
    save_layer(layer)
    return _out(f, s, layer)
