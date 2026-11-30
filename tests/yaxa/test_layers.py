"""Brief steps: eight programme-level steps (Bardach, or CT23 for TP), one per cohort week from week 3.

Yaxa drafts each step's task and self-check from the framework's guidance; faculty approve once per framework.
"""

from __future__ import annotations

import asyncio
from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from deeptutor.yaxa import catalog, community, layers, store


@pytest.fixture(autouse=True)
def _tmp_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    catalog.get_catalog(fresh=True)
    community._RATE.clear()
    yield
    catalog.get_catalog(fresh=True)


def as_user(monkeypatch, uid: str, *, staff: bool = False):
    user = store.load_user(uid, display_name=uid.title())
    user.enrolments = [store.Enrolment(programme="GCPP", track="TP")]
    store.save_user(user)
    monkeypatch.setattr(layers, "_me", lambda: (SimpleNamespace(id=uid, is_admin=staff), store.load_user(uid)))


def _layer(**kw) -> layers.Layer:
    base = dict(framework="bardach", step=1, prompt="State your problem precisely, as a welfare loss, not as the absence of a policy you like.",
                self_check=["I named who is worse off", "I compared against an alternative", "I said who can act"])
    base.update(kw)
    return layers.Layer(**base)


class FakeModel:
    def __init__(self, reply: str):
        self.reply, self.calls, self.messages = reply, 0, None

    async def __call__(self, config, messages, max_tokens=0):
        self.calls += 1
        self.messages = messages
        return self.reply


DRAFT = json.dumps({"prompt": "State your problem precisely, as a welfare loss, not as the absence of a policy you like.",
                    "self_check": ["I named who is worse off", "I compared against an alternative", "I said who can act"]})


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(layers, "resolve_for", lambda uid: object())
    fake = FakeModel(DRAFT)
    monkeypatch.setattr(layers, "complete_text", fake)
    return fake


def test_two_frameworks_of_eight_steps():
    b, c = layers.framework("bardach"), layers.framework("ct23")
    assert [s.n for s in b.steps] == list(range(1, 9)) == [s.n for s in c.steps]
    assert b.steps[0].title == "Define the problem" and b.steps[7].title == "Tell your story"
    assert c.steps[2].title == "Confront the moral dilemmas" and c.steps[7].title == "Tell the story"
    assert all(s.guidance and s.key_question for f in (b, c) for s in f.steps)


def test_track_picks_framework():
    assert layers.framework_key_for("TP") == "ct23"
    assert layers.framework_key_for("APP") == layers.framework_key_for("DFA") == layers.framework_key_for(None) == "bardach"


def test_weeks_count_from_the_sunday_of_the_start():
    start = "2027-01-09"  # a Saturday: week 1 began Sunday 3 Jan
    assert layers.cohort_week(start, date(2027, 1, 3)) == 1
    assert layers.cohort_week(start, date(2027, 1, 9)) == 1
    assert layers.cohort_week(start, date(2027, 1, 10)) == 2
    assert layers.cohort_week(start, date(2027, 1, 1)) == 0  # before the start
    assert layers.cohort_week("", date(2027, 1, 10)) is None


def test_plan_one_step_a_week_from_week_three():
    start = "2027-01-03"
    p = lambda d: layers.plan(start, d)  # noqa: E731
    assert p(date(2027, 1, 5)) == {"week": 1, "current": 0, "open_upto": 0, "final": False}
    assert p(date(2027, 1, 12)) == {"week": 2, "current": 0, "open_upto": 0, "final": False}
    assert p(date(2027, 1, 17)) == {"week": 3, "current": 1, "open_upto": 1, "final": False}
    assert p(date(2027, 3, 13)) == {"week": 10, "current": 8, "open_upto": 8, "final": False}
    assert p(date(2027, 3, 14)) == {"week": 11, "current": 0, "open_upto": 8, "final": True}
    assert layers.plan("", date(2027, 1, 5)) == {"week": None, "current": 0, "open_upto": 8, "final": True}


def test_step_opens_on_its_sunday():
    assert layers.step_opens("2027-01-09", 1) == date(2027, 1, 17)
    assert layers.step_opens("2027-01-09", 8) == date(2027, 3, 7)
    assert layers.step_opens("", 1) is None


def test_validate():
    assert layers.validate(_layer()) == []
    assert layers.validate(_layer(prompt="short"))
    assert layers.validate(_layer(self_check=["one", "two"]))
    assert layers.validate(_layer(self_check=[f"q{i}" for i in range(6)]))


def test_draft_uses_framework_guidance_and_saves_draft(monkeypatch, model):
    as_user(monkeypatch, "boss", staff=True)
    out = asyncio.run(layers.admin_draft("ct23", 3))
    assert out["status"] == "draft" and len(out["self_check"]) == 3 and out["framework"] == "ct23" and out["step"] == 3
    assert "moral dilemmas" in model.messages[1]["content"].lower()
    assert layers.approved_layer("ct23", 3) is None


def test_approve_then_visible(monkeypatch):
    as_user(monkeypatch, "boss", staff=True)
    layers.save_layer(_layer())
    out = asyncio.run(layers.admin_approve("bardach", 1))
    assert out["status"] == "approved" and out["approved_by"] == "Boss"
    assert layers.approved_layer("bardach", 1).prompt.startswith("State")
    assert layers.approved_layer("ct23", 1) is None  # each framework approves its own
    asyncio.run(layers.admin_unpublish("bardach", 1))
    assert layers.approved_layer("bardach", 1) is None


def test_edit_invalid_is_400(monkeypatch):
    as_user(monkeypatch, "boss", staff=True)
    layers.save_layer(_layer())
    with pytest.raises(HTTPException) as e:
        asyncio.run(layers.admin_save("bardach", 1, layers.EditBody(prompt="x", self_check=["a", "b", "c"])))
    assert e.value.status_code == 400


def test_unknown_framework_or_step_is_404(monkeypatch):
    as_user(monkeypatch, "boss", staff=True)
    for fw, n in (("nope", 1), ("bardach", 9), ("bardach", 0)):
        with pytest.raises(HTTPException) as e:
            asyncio.run(layers.admin_get(fw, n))
        assert e.value.status_code == 404


def test_student_cannot_draft(monkeypatch, model):
    as_user(monkeypatch, "ravi")
    with pytest.raises(HTTPException) as e:
        asyncio.run(layers.admin_draft("bardach", 1))
    assert e.value.status_code == 403 and model.calls == 0


def test_admin_list(monkeypatch):
    as_user(monkeypatch, "boss", staff=True)
    layers.save_layer(_layer(status="approved"))
    out = asyncio.run(layers.admin_list())
    assert [f["key"] for f in out] == ["bardach", "ct23"]
    assert out[0]["tracks"] == ["APP", "DFA"] and out[1]["tracks"] == ["TP"]
    assert [s["status"] for s in out[0]["steps"]][:2] == ["approved", "none"]
    assert out[1]["steps"][0]["title"] == "Understand the technology and its ecosystem"
