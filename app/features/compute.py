"""Generic feature evaluator over the night's history."""
from __future__ import annotations

from datetime import datetime

from ..timeutil import within_window, whole_minutes_between
from ..session.models import HistoryEvent
from .registry import FEATURES, Feature, OUT_TYPES

MISSING = object()


def get_path(obj: dict, dotted: str):
    """Read a dotted path from a dict. MISSING when absent."""
    cur = obj
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return cur


def same_json(a, b) -> bool:
    """JSON equality: booleans are never numbers, ints/floats are numbers."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if type(a) is not type(b):
        return False
    return a == b


def compute_feature(feature: Feature, current_event: dict, current_ts: datetime,
                    history: list[HistoryEvent]):
    key_value = get_path(current_event, feature.key)
    if key_value is MISSING or key_value is None:
        return None                       # current event has no value at this key

    candidates: list[HistoryEvent] = []
    for h in history:
        if h.kind not in feature.kinds:
            continue
        if feature.window_min is not None and not within_window(
                h.ts, current_ts, feature.window_min):
            continue
        past_key = get_path(h.event, feature.key)
        if past_key is MISSING or past_key is None or not same_json(past_key, key_value):
            continue
        if feature.where is not None and not feature.where(h.event):
            continue
        candidates.append(h)

    if feature.include_current and current_event.get("type") in feature.kinds:
        if feature.where is None or feature.where(current_event):
            candidates.append(HistoryEvent(-1, current_event["type"], current_ts, current_event))

    if feature.agg == "count":
        return len(candidates)
    if feature.agg == "sum":
        total = 0
        for h in candidates:
            value = get_path(h.event, feature.field or "")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                total += value
        return total
    if feature.agg == "max":
        values = []
        for h in candidates:
            value = get_path(h.event, feature.field or "")
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values.append(value)
        return max(values) if values else None
    if feature.agg == "distinct":
        seen = []
        for h in candidates:
            value = get_path(h.event, feature.field or "")
            if value is MISSING or value is None:
                continue
            if not any(same_json(value, other) for other in seen):
                seen.append(value)
        return len(seen)
    if feature.agg == "mins_since":
        if not candidates:
            return None
        latest = max(candidates, key=lambda h: h.ts)
        return whole_minutes_between(latest.ts, current_ts)
    if feature.agg == "latest_value":
        if not candidates:
            return None
        latest = max(candidates, key=lambda h: h.ts)
        value = get_path(latest.event, feature.field or "")
        if value is MISSING or value is None:
            return None
        return value
    return None


def compute_named(name: str, current_event: dict, current_ts: datetime,
                  history: list[HistoryEvent]):
    feature = FEATURES.get(name)
    if feature is None:
        return None
    return compute_feature(feature, current_event, current_ts, history)


def is_money_out(kind: str) -> bool:
    return kind in OUT_TYPES
