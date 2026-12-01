"""Cost controls for a cohort on Takshashila's key: no own keys, a daily cap, Haiku for simple jobs,
and every model call logged with who made it and which feature."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from deeptutor.services.llm import metrics
from deeptutor.services.llm.config import LLMConfig
from deeptutor.services.llm.usage_ledger import record_call
from deeptutor.yaxa import catalog, keys, llm, store, usage

SECRET_KEY = "sk-ant-test-0000000000000000000000000000wxyz"
SHARED = LLMConfig(model="claude-sonnet-5-5", api_key="k", base_url="", binding="anthropic", provider_name="anthropic")


@pytest.fixture(autouse=True)
def _tmp_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DEEPTUTOR_HOME", str(tmp_path))
    monkeypatch.delenv("YAXA_KEY_SECRET", raising=False)
    catalog.get_catalog(fresh=True)
    monkeypatch.setattr(llm, "_staff_ids", lambda: set())
    monkeypatch.setattr(llm, "_shared_config", lambda: SHARED)
    yield
    catalog.get_catalog(fresh=True)


def as_user(monkeypatch, uid: str):
    store.save_user(store.load_user(uid, display_name=uid.title()))
    monkeypatch.setattr(keys, "_me", lambda: (SimpleNamespace(id=uid, is_admin=False), store.load_user(uid)))


# ------------------------------------------------------------------ own keys are off for this cohort
def test_students_cannot_add_their_own_key(monkeypatch):
    as_user(monkeypatch, "ravi")
    with pytest.raises(HTTPException) as e:
        asyncio.run(keys.put_key(keys.KeyBody(provider="anthropic", key=SECRET_KEY)))
    assert e.value.status_code == 403


def test_key_page_says_own_keys_are_off(monkeypatch):
    as_user(monkeypatch, "ravi")
    assert asyncio.run(keys.get_key())["enabled"] is False


def test_a_key_saved_earlier_is_ignored(monkeypatch):
    as_user(monkeypatch, "ravi")
    monkeypatch.setattr(catalog.get_catalog().settings, "own_keys", True)

    async def ok(config, messages, max_tokens=0):
        return "OK"

    monkeypatch.setattr(keys, "complete_text", ok)
    asyncio.run(keys.put_key(keys.KeyBody(provider="anthropic", key=SECRET_KEY)))
    monkeypatch.setattr(catalog.get_catalog().settings, "own_keys", False)
    assert llm.resolve_for("ravi") is SHARED


# ------------------------------------------------------------------ daily cap
def test_daily_question_cap_is_100():
    assert catalog.get_catalog(fresh=True).settings.daily_turn_limit == 100


# ------------------------------------------------------------------ Haiku for simple jobs
def test_simple_jobs_use_haiku_and_the_rest_sonnet():
    assert llm.resolve_for("ravi", light=True).model == "claude-haiku-5-5"
    assert llm.resolve_for("ravi").model == "claude-sonnet-5-5"
    assert SHARED.model == "claude-sonnet-5-5"  # the shared config itself is untouched


# ------------------------------------------------------------------ every call is labelled and summed
def test_each_call_is_labelled_with_the_feature_that_made_it(monkeypatch):
    seen = []

    async def fake_complete(prompt="", messages=None, max_tokens=0):
        seen.append(metrics.current_usage.get().source)
        return "ok"

    monkeypatch.setattr(llm.factory, "complete", fake_complete)
    asyncio.run(llm.complete_text(SHARED, [{"role": "user", "content": "hi"}]))
    assert seen == ["yaxa:test_usage"]


def _ledger(root: Path, model: str, prompt: int, completion: int, source: str, call_id: str) -> None:
    record_call(root / "usage.sqlite3",
                {"call_id": call_id, "model": model, "prompt_tokens": prompt, "completion_tokens": completion,
                 "total_tokens": prompt + completion, "estimated": False, "status": "completed"},
                started_at=__import__("time").time(), source=source)


def test_usage_adds_up_every_users_calls_with_cost(tmp_path: Path):
    data = tmp_path / "data"
    store.save_user(store.load_user("u_asha", display_name="Asha"))
    _ledger(data / "users" / "u_asha" / "user", "claude-sonnet-5-5", 1_000_000, 0, "yaxa:panel", "a1")
    _ledger(data / "users" / "u_asha" / "user", "claude-haiku-5-5", 0, 1_000_000, "yaxa:api", "a2")
    _ledger(data / "user", "claude-sonnet-5-5", 0, 100_000, "", "b1")

    out = usage.summary(days=30)

    assert out["calls"] == 3
    assert out["cost_usd"] == pytest.approx(2.0 + 0.5 + 1.0)
    asha = next(r for r in out["by_user"] if r["name"] == "Asha")
    assert asha["calls"] == 2 and asha["cost_usd"] == pytest.approx(2.5)
    features = {r["feature"]: r["calls"] for r in out["by_feature"]}
    assert features == {"panel": 1, "api": 1, "other": 1}


def test_usage_is_admin_only(monkeypatch):
    monkeypatch.setattr(usage, "_me", lambda: (SimpleNamespace(id="ravi", is_admin=False), store.load_user("ravi")))
    with pytest.raises(HTTPException) as e:
        asyncio.run(usage.get_usage())
    assert e.value.status_code == 403
