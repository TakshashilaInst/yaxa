"""Model usage across every account (admins only): calls, tokens and estimated cost by person, feature and day.

DeepTutor's metering already writes every model call to the caller's own ledger
(<data>/users/<id>/user/usage.sqlite3; admin calls go to <data>/user/usage.sqlite3).
Yaxa tags each call with the feature that made it (llm._labelled). This module
reads all the ledgers together. Only counts are stored, never prompts or answers.
"""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time
from typing import Any

from fastapi import APIRouter, HTTPException

from deeptutor.runtime.home import get_runtime_data_root

from . import store
from .access import _me

router = APIRouter()

# US$ per million tokens: (input, output, cache read). From Anthropic's price list, Nov 2026.
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
}
UNKNOWN = PRICES["claude-sonnet-5-5"]  # price an unlisted model like Sonnet, so the estimate errs high


def cost_usd(call: dict[str, Any]) -> float:
    price_in, price_out, price_cached = PRICES.get(str(call.get("model") or ""), UNKNOWN)
    prompt = call.get("prompt_tokens") or 0
    cached = call.get("cache_read_input_tokens") or 0
    written = call.get("cache_creation_input_tokens") or 0
    fresh = max(prompt - cached - written, 0)
    return (fresh * price_in + written * price_in * 1.25 + cached * price_cached
            + (call.get("completion_tokens") or 0) * price_out) / 1_000_000


def _ledgers() -> list[tuple[str, Path]]:
    """(owner id, ledger path) for every account that has made a model call."""
    data = get_runtime_data_root()
    found = [("admin", data / "user" / "usage.sqlite3")]
    found += [(p.parent.parent.name, p) for p in sorted((data / "users").glob("*/user/usage.sqlite3"))]
    return [(owner, path) for owner, path in found if path.is_file()]


def _rows(path: Path, since: float) -> list[tuple[float, str, dict[str, Any]]]:
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)) as conn:
            rows = conn.execute("SELECT started_at, source, usage_json FROM llm_calls WHERE started_at >= ?", (since,)).fetchall()
    except sqlite3.Error:
        return []
    return [(t, s or "", json.loads(u)) for t, s, u in rows]


def _feature(source: str) -> str:
    return source.removeprefix("yaxa:") or "other"


def _name(owner: str) -> str:
    if owner == "admin":
        return "Admin"
    return store.load_user(owner).display_name or owner


def summary(days: int = 30) -> dict[str, Any]:
    since = time.time() - days * 86400
    users: dict[str, dict[str, Any]] = {}
    features: dict[str, dict[str, Any]] = defaultdict(lambda: {"calls": 0, "cost_usd": 0.0})
    per_day: dict[str, dict[str, Any]] = defaultdict(lambda: {"calls": 0, "cost_usd": 0.0})
    total = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
    for owner, path in _ledgers():
        for started, source, call in _rows(path, since):
            cost = cost_usd(call)
            row = users.setdefault(owner, {"name": _name(owner), "calls": 0, "cost_usd": 0.0})
            day = time.strftime("%Y-%m-%d", time.gmtime(started + 5.5 * 3600))  # IST
            for bucket in (row, features[_feature(source)], per_day[day], total):
                bucket["calls"] += 1
                bucket["cost_usd"] += cost
            total["prompt_tokens"] += call.get("prompt_tokens") or 0
            total["completion_tokens"] += call.get("completion_tokens") or 0
    by_cost = lambda r: -r["cost_usd"]  # noqa: E731
    return {
        "days": days,
        **total,
        "by_user": sorted(users.values(), key=by_cost),
        "by_feature": sorted(({"feature": k, **v} for k, v in features.items()), key=by_cost),
        "by_day": [{"day": k, **v} for k, v in sorted(per_day.items())],
    }


@router.get("/usage")
async def get_usage(days: int = 30) -> dict[str, Any]:
    cu, _user = _me()
    if not cu.is_admin:
        raise HTTPException(403, "Only admins can see model usage")
    return summary(days=max(1, min(days, 366)))
