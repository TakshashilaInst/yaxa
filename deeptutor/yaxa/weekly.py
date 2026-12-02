"""Weekly emails, sent by a systemd timer (``python -m deeptutor.yaxa.weekly sunday|friday``).

- Sunday: to each cohort's email group (or each track's group, when set), the sessions in the
  week ahead and what is live for each (Learn, Check, readings), and the week's brief step
  (week 2: name the problem; weeks 3-10: one framework step; then the final revision).
- Friday: to the cohort's faculty group, the week's numbers (who started Learn, explained back,
  wrote this week's brief step; class questions waiting) and a link to the Friday brief.

Only cohorts with ``weekly_email`` on, not closed, get mail; each address gets each kind at most
once a day. Plain text, no tracking. Staff can preview and send themselves a test first.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import logging
import sys
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import board, cases, checks, layers, mailer, store
from .access import _me, _privileged
from .announcements import SITE
from .catalog import get_catalog
from .schedule import Cohort, list_cohorts, load_cohort

log = logging.getLogger(__name__)
router = APIRouter()
IST = timezone(timedelta(hours=5, minutes=30))
KINDS = ("sunday", "friday")


def _today() -> date:
    return datetime.now(IST).date()


def _day(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%a %-d %b")


def _module_of(session: str):
    for m in get_catalog().modules.values():
        for u in m.units:
            if u.id == session:
                return m, u
    return None, None


def _week(c: Cohort, today: date) -> list[Any]:
    """Sessions from today through the next six days."""
    end = (today + timedelta(days=7)).isoformat()
    return [s for s in sorted(c.sessions, key=lambda s: (s.date, s.time)) if today.isoformat() <= s.date < end]


def _session_block(s) -> str:
    m, u = _module_of(s.code)
    if not m:
        return ""
    when = _day(s.date) + (f", {s.time}" if s.time else "") + (f", with {s.host}" if s.host else "")
    lines = [f"{s.code} · {u.title} ({when})"]
    if cases.approved_case(m.code, s.code):
        lines.append("  Learn (Sun–Tue): Start Learn on the session. Yaxa opens with a case; about 20 minutes.")
    chk = checks.load_set(m.code, s.code)
    if chk and chk.status == "approved":
        lines.append("  Check (before Saturday): take the session check.")
    lines.append(f"  Readings and Ask Yaxa: {SITE}/learn/module/{m.code}#{s.code}")
    return "\n".join(lines)


def _brief_block(c: Cohort, today: date, tracks: list[str] | None) -> str:
    """This week's brief work for these tracks (None: the whole cohort)."""
    p = layers.plan(c.start, today) if c.start else None
    if not p or p["week"] is None or p["week"] < layers.NAME_PROBLEM_WEEK:
        return ""
    link = f"{SITE}/learn/brief"
    if p["week"] == layers.NAME_PROBLEM_WEEK:
        return f"Your policy brief: this week, name the problem your brief will tackle. {link}"
    if p["final"]:
        return f"Your policy brief: revise the whole brief, and try one unseen topic. {link}"
    n = p["current"]
    keys = sorted({layers.framework_key_for(t) for t in tracks}) if tracks else list(layers.FRAMEWORKS)
    lines = []
    for key in keys:
        f = layers.framework(key)
        if f and layers.approved_layer(key, n):
            who = "" if tracks else f" ({', '.join(layers._tracks(key))})"
            lines.append(f"  Step {n}: {f.step(n).title}{who}")
    if not lines:
        return ""
    return "Your policy brief, any time this week (earlier steps stay open):\n" + "\n".join(lines) + f"\n  {link}"


def _sunday(c: Cohort, today: date) -> list[dict[str, str]]:
    week = _week(c, today)
    if not week:
        return []
    prog = get_catalog().programme(c.programme)
    targets: list[tuple[str, list[str] | None, list[str] | None]] = []
    if c.track_email_groups:
        targets = [(g, prog.module_codes(t) if prog else None, [t]) for t, g in c.track_email_groups.items() if g]
    elif c.email_group:
        targets = [(c.email_group, None, None)]
    digest = board.week_digest(c.code)
    out = []
    for to, modules, tracks in targets:
        blocks = [b for s in week if (modules is None or (_module_of(s.code)[0] and _module_of(s.code)[0].code in modules))
                  for b in [_session_block(s)] if b]
        if not blocks:
            continue
        step = _brief_block(c, today, tracks)
        if step:
            blocks.append(step)
        if digest["posts"]:
            titles = "\n".join(f"- {t['title']}" for t in digest["top"])
            blocks.append(f"On the cohort board this week:\n{titles}\n{SITE}/learn/board")
        sat = max(s.date for s in week)
        text = (f"Hello,\n\nYour week in Yaxa, ahead of the live session on {_day(sat)}.\n\n" + "\n\n".join(blocks)
                + f"\n\nOpen this week: {SITE}/learn\nNew to the weekly rhythm? {SITE}/learn/how-it-works\n\n— Takshashila\n")
        subject = f"[{c.code}] This week: " + ", ".join(s.code for s in week)
        out.append({"to": to, "subject": subject, "text": text})
    return out


def _friday(c: Cohort, today: date) -> list[dict[str, str]]:
    if not c.faculty_email_group:
        return []
    from . import sprint_brief  # late: sprint_brief imports cohort, which loads the model stack

    rows = sprint_brief.sprint_data(c.code, datetime.combine(today, datetime.min.time(), IST))
    week = _week(c, today)
    lines = []
    for r in rows:
        if r["date"] < today.isoformat():
            continue
        bits = [f"{r['enrolled']} enrolled"]
        if r["learn"]["case"]:
            bits.append(f"{r['learn']['started']} started Learn, {r['learn']['explained']} explained the idea back")
        lines.append(f"{r['session']} · {r['title']}: " + "; ".join(bits))
    for st in sprint_brief.step_data(c.code, datetime.combine(today, datetime.min.time(), IST)):
        live = "" if st["available"] else " (task not approved yet)"
        lines.append(f"Brief step {st['step']} ({st['title']}): {st['written']} of {st['enrolled']} wrote it{live}")
    if not lines and not week:
        return []
    if not lines:
        lines = [f"{s.code}: no Learn case is live yet." for s in week]
    digest = board.week_digest(c.code)
    asks = len(digest["unanswered_asks"])
    lines.append(f"Board: {digest['posts']} {'post' if digest['posts'] == 1 else 'posts'} this week; "
                 f"{asks} {'Ask' if asks == 1 else 'Asks'} with no reply after 48 hours"
                 f"\n  {SITE}/learn/board")
    text = ("Hello,\n\nAhead of Saturday's session, here is how the cohort's week went.\n\n" + "\n".join(lines)
            + f"\n\nThe Friday brief (common gaps, brief-step patterns, a debate question): {SITE}/learn/faculty"
            + f"\nClass questions waiting: {SITE}/learn/faculty/discussion"
            + f"\nPrepare the next sessions: {SITE}/learn/faculty/prepare\n\n— Yaxa\n")
    return [{"to": c.faculty_email_group, "subject": f"[{c.code}] Friday brief", "text": text}]


def compose(kind: str, c: Cohort, today: date | None = None) -> list[dict[str, str]]:
    today = today or _today()
    return _sunday(c, today) if kind == "sunday" else _friday(c, today)


# ------------------------------------------------------------------ sending
def _log_path():
    return store.yaxa_root() / "mail-log.json"


def run(kind: str, today: date | None = None, dry_run: bool = False) -> list[dict[str, str]]:
    """Send this kind's mail for every switched-on cohort; returns what was (or would be) sent."""
    today = today or _today()
    sent_log = store._read_json(_log_path()) or {}
    done = []
    for c in list_cohorts():
        if not c.weekly_email or c.closed:
            continue
        for m in compose(kind, c, today):
            key = f"{kind}:{c.code}:{m['to']}:{today.isoformat()}"
            if key in sent_log:
                continue
            if not dry_run:
                try:
                    mailer.send(m["to"], m["subject"], m["text"])
                except Exception:  # noqa: BLE001 - one bad group must not stop the others
                    log.exception("weekly %s mail to %s failed", kind, m["to"])
                    continue
                sent_log[key] = datetime.now(IST).isoformat()
            done.append(m)
    if not dry_run:
        store._write_json(_log_path(), sent_log)
    return done


# ------------------------------------------------------------------ staff: preview and test
class TestBody(BaseModel):
    kind: str
    to: str


def _staff():
    cu, user = _me()
    if not _privileged(cu, user):
        raise HTTPException(403, "Faculty and staff only")
    return cu, user


def _cohort(code: str) -> Cohort:
    try:
        c = load_cohort(code)
    except ValueError:
        c = None
    if not c:
        raise HTTPException(404, "No such cohort")
    return c


@router.get("/weekly/{cohort}/{kind}")
async def preview(cohort: str, kind: str) -> dict[str, Any]:
    _staff()
    if kind not in KINDS:
        raise HTTPException(400, "kind is sunday or friday")
    c = _cohort(cohort)
    return {"enabled": c.weekly_email, "configured": mailer.configured(), "mails": compose(kind, c)}


@router.post("/weekly/{cohort}/test")
async def send_test(cohort: str, body: TestBody) -> dict[str, Any]:
    _staff()
    if body.kind not in KINDS:
        raise HTTPException(400, "kind is sunday or friday")
    to = body.to.strip()
    if "@" not in to or " " in to:
        raise HTTPException(400, "Give one email address")
    if not mailer.configured():
        raise HTTPException(409, "Email is not set up on the server yet")
    mails = compose(body.kind, _cohort(cohort))
    if not mails:
        raise HTTPException(409, "Nothing to send this week for this cohort")
    for m in mails:
        mailer.send(to, f"[Test] {m['subject']} (would go to {m['to']})", m["text"])
    return {"sent": len(mails)}


if __name__ == "__main__":  # pragma: no cover - run by the systemd timer
    logging.basicConfig(level=logging.INFO)
    kind = sys.argv[1] if len(sys.argv) > 1 else ""
    if kind not in KINDS:
        sys.exit("usage: python -m deeptutor.yaxa.weekly sunday|friday [--dry-run]")
    for m in run(kind, dry_run="--dry-run" in sys.argv):
        print(f"{'would send' if '--dry-run' in sys.argv else 'sent'} {kind} to {m['to']}: {m['subject']}")
