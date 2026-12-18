"""Per-extraction token accounting and estimated cost.

Prices are configurable via env because vendors change them often:
NOVELBUDDY_PRICE_<MODEL>_IN / _OUT, in CNY per 1M tokens.
Example: glm-4-plus -> NOVELBUDDY_PRICE_GLM_4_PLUS_IN.
"""

from __future__ import annotations

import contextvars
import os
import re
from contextlib import contextmanager
from typing import Any, Iterator

_current: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "novelbuddy_usage", default=None
)


def record(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    *,
    kind: str = "chat",
) -> None:
    acc = _current.get()
    if acc is None:
        return
    model = model or "unknown"
    entry = acc.setdefault(
        model, {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0, "kinds": {}}
    )
    entry["prompt_tokens"] += max(0, int(prompt_tokens or 0))
    entry["completion_tokens"] += max(0, int(completion_tokens or 0))
    entry["calls"] += 1
    entry["kinds"][kind] = entry["kinds"].get(kind, 0) + 1


@contextmanager
def track() -> Iterator[dict[str, Any]]:
    acc: dict[str, Any] = {}
    token = _current.set(acc)
    try:
        yield acc
    finally:
        _current.reset(token)


def estimate_tokens(text: str) -> int:
    return max(1, len(text or ""))


def _price_key(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", model or "").strip("_").upper()


def price_for(model: str) -> tuple[float, float]:
    key = _price_key(model)
    try:
        pin = float(os.environ.get(f"NOVELBUDDY_PRICE_{key}_IN", "0") or 0)
        pout = float(os.environ.get(f"NOVELBUDDY_PRICE_{key}_OUT", "0") or 0)
    except ValueError:
        return 0.0, 0.0
    return pin, pout


def snapshot(acc: dict[str, Any]) -> dict[str, Any]:
    models: dict[str, Any] = {}
    totals = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}
    cost_total = 0.0
    priced = False
    for model, entry in acc.items():
        pin, pout = price_for(model)
        if pin or pout:
            priced = True
        model_cost = (
            entry["prompt_tokens"] / 1_000_000 * pin
            + entry["completion_tokens"] / 1_000_000 * pout
        )
        cost_total += model_cost
        models[model] = {
            **entry,
            "price_in": pin,
            "price_out": pout,
            "cost": round(model_cost, 4),
        }
        for key in totals:
            totals[key] += entry[key]
    return {
        "models": models,
        "totals": totals,
        "cost": {"currency": "CNY", "total": round(cost_total, 4), "priced": priced},
    }
