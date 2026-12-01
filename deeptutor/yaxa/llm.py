"""Which model answers a student, and how Yaxa calls it.

Modes, chosen in content/config.yaml:
  shared   - everyone uses one admin profile (the demo), unless a student added their own key
  byok     - students use their own Claude/OpenAI key (keys.py); staff use the shared profile
  per_user - each student's ChatGPT/Codex sign-in (not built; raises a clear error)

All model access goes through ``resolve_for`` so switching modes later touches
one function.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable
from contextlib import contextmanager
from dataclasses import replace
import sys
from typing import Any

from deeptutor.multi_user.model_access import admin_catalog, is_owner_bound
from deeptutor.services.config.provider_runtime import resolve_llm_runtime_config
from deeptutor.services.llm import factory
from deeptutor.services.llm.metrics import TurnUsage, current_usage
from deeptutor.services.llm.config import (
    LLMConfig,
    reset_scoped_llm_config,
    set_scoped_llm_config,
)
from deeptutor.services.model_selection.runtime import llm_config_from_resolved

from .catalog import get_catalog


class ModelUnavailable(RuntimeError):
    """No model is configured for this user; the message is shown to them."""


def _find_shared_selection(catalog: dict[str, Any], wanted_profile: str, wanted_model: str):
    """Pick (profile_id, model entry id) for the shared model from the admin catalog."""
    profiles = catalog.get("services", {}).get("llm", {}).get("profiles", []) or []
    for profile in profiles:
        if is_owner_bound(profile):
            continue  # personal sign-ins (Codex etc.) are never shared
        if wanted_profile and profile.get("id") != wanted_profile:
            continue
        for model in profile.get("models", []) or []:
            if wanted_model in (model.get("id"), model.get("model")):
                return str(profile["id"]), str(model["id"])
    return None


def _staff_ids() -> set[str]:
    from .cohort import _staff_ids as staff  # noqa: PLC0415 - cohort imports llm

    return staff()


def _shared_config() -> LLMConfig:
    settings = get_catalog().settings
    wanted = settings.shared_model or {}
    catalog = admin_catalog()
    picked = _find_shared_selection(
        catalog, wanted.get("profile_id", ""), wanted.get("model", "")
    )
    if not picked:
        raise ModelUnavailable(
            "Yaxa's model isn't set up yet. An admin needs to add the "
            f"'{wanted.get('model', '?')}' model under Settings → Models."
        )
    profile_id, model_id = picked
    resolved = resolve_llm_runtime_config(
        catalog, llm_selection={"profile_id": profile_id, "model_id": model_id}
    )
    return llm_config_from_resolved(resolved)


def resolve_for(user_id: str, light: bool = False) -> LLMConfig:
    """shared: everyone on the shared model, except students who added their own key.
    byok: students must use their own key; faculty and admins stay on the shared model.
    With own keys switched off (settings.own_keys), everyone is on the shared model whatever the mode.

    light=True is for simple, mechanical jobs: on the shared key it swaps in settings.light_model (Haiku).
    Anything subjective, or that speaks for Takshashila, must call without it and stay on the shared model."""
    settings = get_catalog().settings
    if settings.model_mode not in ("shared", "byok"):
        raise ModelUnavailable(
            "Per-student ChatGPT sign-in is not switched on yet. Ask Takshashila to enable it."
        )
    if settings.own_keys:
        own = _own_key(user_id, settings.model_mode)
        if own:
            return own  # the student's own key and model, light or not: it's their bill
    config = _shared_config()
    return replace(config, model=settings.light_model) if light and settings.light_model else config


def _own_key(user_id: str, mode: str) -> LLMConfig | None:
    """The student's own key, None for the shared model, or an error in byok mode when they have none."""
    from . import keys  # noqa: PLC0415 - keys imports llm's helpers late too

    if mode == "byok" and user_id in _staff_ids():
        return None
    own = keys.config_for(user_id)
    if own or mode != "byok":
        return own
    raise ModelUnavailable(
        "Add your own AI key (Claude or OpenAI) on the Your AI key page (Home → Your AI key). "
        "Yaxa uses it for your questions; Takshashila doesn't pay for students' AI use."
    )


@contextmanager
def _scoped(config: LLMConfig):
    token = set_scoped_llm_config(config)
    try:
        yield
    finally:
        reset_scoped_llm_config(token)


def _caller() -> str:
    """'yaxa:<module>' of whoever called complete_text/stream_text: the feature label in the usage log."""
    name = sys._getframe(2).f_globals.get("__name__", "")
    return "yaxa:" + name.rsplit(".", 1)[-1]


@contextmanager
def _labelled(source: str):
    """Every model call is written to the caller's usage ledger by DeepTutor's metering; this tags it with the feature."""
    token = current_usage.set(TurnUsage(source=source))
    try:
        yield
    finally:
        try:
            current_usage.reset(token)
        except ValueError:  # a streamed reply can finish in another context; the label simply lapses
            pass


def stream_text(
    config: LLMConfig, messages: list[dict[str, Any]], max_tokens: int = 1800
) -> AsyncIterator[str]:
    """Stream answer text, dropping any <think> reasoning blocks."""
    return _stream(config, messages, max_tokens, _caller())


async def _stream(config: LLMConfig, messages: list[dict[str, Any]], max_tokens: int, source: str) -> AsyncIterator[str]:
    with _scoped(config), _labelled(source):
        in_think = False
        async for chunk in factory.stream(prompt="", messages=messages, max_tokens=max_tokens):
            if chunk == "<think>":
                in_think = True
                continue
            if chunk == "</think>":
                in_think = False
                continue
            if not in_think:
                yield chunk


def complete_text(
    config: LLMConfig, messages: list[dict[str, Any]], max_tokens: int = 1500
) -> Awaitable[str]:
    return _complete(config, messages, max_tokens, _caller())


async def _complete(config: LLMConfig, messages: list[dict[str, Any]], max_tokens: int, source: str) -> str:
    with _scoped(config), _labelled(source):
        return await factory.complete(prompt="", messages=messages, max_tokens=max_tokens)
