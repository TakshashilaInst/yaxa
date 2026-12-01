"""The brief: each student's private policy brief on their own problem, built one framework step a week."""

from __future__ import annotations

import asyncio
from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from deeptutor.yaxa import brief, catalog, community, layers, schedule, store


@pytest.fixture(autouse=True)
def _tmp_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    catalog.get_catalog(fresh=True)
    community._RATE.clear()
    yield
    catalog.get_catalog(fresh=True)


def as_user(monkeypatch, uid: str, *, track: str = "TP", staff: bool = False):
    user = store.load_user(uid, display_name=uid.title())
    user.enrolments = [store.Enrolment(programme="GCPP", track=track, cohort="GCPP45")]
    store.save_user(user)
    monkeypatch.setattr(brief, "_me", lambda: (SimpleNamespace(id=uid, is_admin=staff), store.load_user(uid)))


def words(n: int, w: str = "word") -> str:
    return " ".join([w] * n)


def approve_step(fw="ct23", step=1):
    layers.save_layer(layers.Layer(framework=fw, step=step, status="approved",
                                   prompt="Describe the technology behind your problem: its supply chain, maturity and strategic weight.",
                                   self_check=["I named the inputs", "I placed it on the S curve", "I tested the strategic label"]))


class FakeModel:
    def __init__(self, reply: str):
        self.reply, self.calls, self.messages = reply, 0, None

    async def __call__(self, config, messages, max_tokens=0):
        self.calls += 1
        self.messages = messages
        return self.reply


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(brief, "resolve_for", lambda uid, light=False: object())
    fake = FakeModel(json.dumps({"critique": "You name the ministry but not why people accept it [W1].", "topic": "Drone rules for farms"}))
    monkeypatch.setattr(brief, "complete_text", fake)

    async def fake_retrieve(kb, query, top_k, corpus=""):
        return [{"title": "State", "file": "CP11.pdf", "text": "Legitimacy is accepted authority.", "kb": "GCPP"}]

    monkeypatch.setattr(brief.grounding, "retrieve", fake_retrieve)
    monkeypatch.setattr(brief, "_web_search", lambda q: [{"title": "MeitY drone rules", "url": "https://example.gov.in/drones", "snippet": "Rules of 2021."}])
    return fake


def test_brief_lists_all_eight_steps_with_approved_tasks_only(monkeypatch):
    as_user(monkeypatch, "ravi")  # TP: the CT23 framework
    approve_step()
    layers.save_layer(layers.Layer(framework="ct23", step=2, prompt=words(20), self_check=["a", "b", "c"]))  # draft
    out = asyncio.run(brief.get_brief())
    assert out["problem"] == {"title": "", "text": "", "updated_at": ""}
    assert out["framework"]["key"] == "ct23" and len(out["steps"]) == 8
    assert out["steps"][0]["title"] == "Understand the technology and its ecosystem"
    assert out["steps"][0]["available"] and out["steps"][0]["prompt"] and out["steps"][0]["text"] == ""
    assert not out["steps"][1]["available"] and out["steps"][1]["prompt"] == ""  # a draft is never shown


def test_app_and_dfa_follow_bardach(monkeypatch):
    as_user(monkeypatch, "meera", track="APP")
    out = asyncio.run(brief.get_brief())
    assert out["framework"]["key"] == "bardach" and out["steps"][0]["title"] == "Define the problem"


def _cohort_from(start: str):
    schedule.save_cohort(schedule.Cohort(code="GCPP45", programme="GCPP", start=start))


def test_steps_open_one_a_week_from_week_three(monkeypatch):
    as_user(monkeypatch, "ravi")
    _cohort_from("2027-01-03")
    approve_step(step=1)
    approve_step(step=2)
    monkeypatch.setattr(brief, "_today", lambda: date(2027, 1, 12))  # week 2: name the problem
    out = asyncio.run(brief.get_brief())
    assert out["plan"]["week"] == 2 and out["plan"]["current"] == 0
    assert not out["steps"][0]["open"] and out["steps"][0]["opens"] == "2027-01-17" and out["steps"][0]["prompt"] == ""
    with pytest.raises(HTTPException) as e:
        asyncio.run(brief.put_step(1, brief.StepBody(text="early")))
    assert e.value.status_code == 403
    monkeypatch.setattr(brief, "_today", lambda: date(2027, 1, 24))  # week 4: step 2, step 1 stays open
    out = asyncio.run(brief.get_brief())
    assert out["plan"]["current"] == 2 and [s["open"] for s in out["steps"][:3]] == [True, True, False]
    asyncio.run(brief.put_step(1, brief.StepBody(text="Still revising step one.")))


def test_problem_and_layer_saved_privately(monkeypatch):
    as_user(monkeypatch, "ravi")
    approve_step()
    asyncio.run(brief.put_problem(brief.ProblemBody(title="Drone rules for farms", text="Farmers can't fly sprayers legally.")))
    asyncio.run(brief.put_step(1, brief.StepBody(text="zebracrossing " * 50, ratings={"0": "yes", "2": "partly"})))
    out = asyncio.run(brief.get_brief())
    assert out["problem"]["title"] == "Drone rules for farms"
    assert out["steps"][0]["ratings"] == {"0": "yes", "2": "partly"}
    for f in community.root().rglob("*"):  # nothing outside the student's own brief file
        if f.is_file() and f.parent.name != "briefs":
            assert "zebracrossing" not in f.read_text(errors="ignore")
    as_user(monkeypatch, "asha")
    assert asyncio.run(brief.get_brief())["steps"][0]["text"] == ""  # another student sees only their own


def test_bad_ratings_rejected(monkeypatch):
    as_user(monkeypatch, "ravi")
    approve_step()
    with pytest.raises(HTTPException) as e:
        asyncio.run(brief.put_step(1, brief.StepBody(text="x", ratings={"0": "9/10"})))
    assert e.value.status_code == 400
    with pytest.raises(HTTPException):
        asyncio.run(brief.put_step(1, brief.StepBody(text="x", ratings={"7": "yes"})))


def test_step_must_be_approved(monkeypatch):
    as_user(monkeypatch, "ravi")
    with pytest.raises(HTTPException) as e:
        asyncio.run(brief.put_step(1, brief.StepBody(text="x")))
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        asyncio.run(brief.put_step(9, brief.StepBody(text="x")))
    assert e.value.status_code == 404


def test_critique_cites_web_and_never_rewrites(monkeypatch, model):
    as_user(monkeypatch, "ravi")
    approve_step()
    asyncio.run(brief.put_problem(brief.ProblemBody(title="Drone rules for farms", text="")))
    asyncio.run(brief.put_step(1, brief.StepBody(text=words(60))))
    out = asyncio.run(brief.critique(1))
    assert "[W1]" in out["critique"] and out["sources"][0]["url"] == "https://example.gov.in/drones"
    system = model.messages[0]["content"]
    assert "never rewrite" in system.lower()
    assert "MeitY drone rules" in model.messages[1]["content"]
    saved = asyncio.run(brief.get_brief())["steps"][0]["critiques"]
    assert len(saved) == 1


def test_critique_needs_some_writing(monkeypatch, model):
    as_user(monkeypatch, "ravi")
    approve_step()
    asyncio.run(brief.put_step(1, brief.StepBody(text="too short")))
    with pytest.raises(HTTPException) as e:
        asyncio.run(brief.critique(1))
    assert e.value.status_code == 400 and model.calls == 0


def test_critique_survives_search_failure(monkeypatch, model):
    as_user(monkeypatch, "ravi")
    approve_step()
    asyncio.run(brief.put_step(1, brief.StepBody(text=words(60))))

    def boom(q):
        raise RuntimeError("offline")

    monkeypatch.setattr(brief, "_web_search", boom)
    out = asyncio.run(brief.critique(1))
    assert not any(x["ref"].startswith("W") for x in out["sources"]) and out["critique"]


def test_keeps_last_three_critiques(monkeypatch, model):
    as_user(monkeypatch, "ravi")
    approve_step()
    asyncio.run(brief.put_step(1, brief.StepBody(text=words(60))))
    for _ in range(5):
        asyncio.run(brief.critique(1))
    assert len(asyncio.run(brief.get_brief())["steps"][0]["critiques"]) == brief.KEEP_CRITIQUES == 3


def test_export_is_markdown_of_own_work(monkeypatch):
    as_user(monkeypatch, "ravi")
    approve_step()
    asyncio.run(brief.put_problem(brief.ProblemBody(title="Drone rules for farms", text="Farmers can't fly.")))
    asyncio.run(brief.put_step(1, brief.StepBody(text="The DGCA holds authority.")))
    res = asyncio.run(brief.export())
    body = res.body.decode()
    assert body.startswith("# Drone rules for farms") and "The DGCA holds authority." in body
    assert "attachment" in res.headers["content-disposition"]


def test_unseen_topic_matches_track(monkeypatch, model):
    as_user(monkeypatch, "ravi", track="DFA")
    out = asyncio.run(brief.propose_unseen(brief.UnseenBody()))
    assert out["topic"] == "Drone rules for farms"
    assert "foreign policy" in model.messages[1]["content"].lower()
    asyncio.run(brief.put_unseen(brief.UnseenText(text="My take.")))
    with pytest.raises(HTTPException) as e:  # don't silently replace written work
        asyncio.run(brief.propose_unseen(brief.UnseenBody()))
    assert e.value.status_code == 409
    assert asyncio.run(brief.propose_unseen(brief.UnseenBody(replace=True)))["text"] == ""


def test_step_status_for_the_week_view(monkeypatch):
    as_user(monkeypatch, "ravi")
    _cohort_from("2027-01-03")
    monkeypatch.setattr(brief, "_today", lambda: date(2027, 1, 17))  # week 3: step 1
    user = store.load_user("ravi")
    assert brief.step_status(user) == {"framework": "ct23", "week": 3, "step": 1, "final": False, "name_problem": False,
                                       "title": "Understand the technology and its ecosystem", "available": False,
                                       "written": False, "problem_named": False}
    approve_step()
    asyncio.run(brief.put_step(1, brief.StepBody(text="Something.")))
    st = brief.step_status(user)
    assert st["available"] and st["written"]
    monkeypatch.setattr(brief, "_today", lambda: date(2027, 1, 12))  # week 2
    assert brief.step_status(user)["name_problem"] and brief.step_status(user)["step"] == 0


def test_step_texts_for_aggregation(monkeypatch):
    approve_step()
    for uid in ("a1", "a2"):
        as_user(monkeypatch, uid)
        asyncio.run(brief.put_step(1, brief.StepBody(text=f"text of {uid}")))
    assert brief.step_texts(["a1", "a2", "zz"], "ct23", 1) == ["text of a1", "text of a2"]
    assert brief.step_texts(["a1"], "bardach", 1) == []


def test_no_route_exposes_another_students_brief():
    paths = [r.path for r in brief.router.routes]
    assert paths and all(p.startswith("/brief") for p in paths)
    assert not any("{user" in p or "admin" in p or "cohort" in p for p in paths)


def test_unseen_critique_after_writing(monkeypatch, model):
    as_user(monkeypatch, "ravi")
    asyncio.run(brief.propose_unseen(brief.UnseenBody()))
    asyncio.run(brief.put_unseen(brief.UnseenText(text=words(50))))
    out = asyncio.run(brief.critique_unseen())
    assert out["critique"] and "Drone rules for farms" in model.messages[1]["content"]
    assert len(brief.load("ravi")["unseen"]["critiques"]) == 1


def test_critique_accepts_plain_text_reply(monkeypatch, model):
    as_user(monkeypatch, "ravi")
    approve_step()
    asyncio.run(brief.put_step(1, brief.StepBody(text=words(60))))
    model.reply = "Your paragraph names one institution [W1].\n\nWho actually enforces it?"
    out = asyncio.run(brief.critique(1))
    assert out["critique"] == "Your paragraph names one institution [W1].\n\nWho actually enforces it?"
    assert model.calls == 1
