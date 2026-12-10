"""Response builders and explanation text (Problem Statement section 8)."""
from __future__ import annotations

from datetime import datetime

from .features.builtins import compute_builtin
from .features.compute import MISSING, compute_named, get_path
from .rules.keywords import BUILTIN_FACTS, FEATURES
from .rules.schema import CompiledRuleset
from .session.models import Session


def ack() -> dict:
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def money_response(decision: str, reasons: list[str], matched: list[str],
                   actions: list[dict], balance_after: int,
                   facts: dict | None = None, explanation: str = "") -> dict:
    body = {
        "decision": decision,
        "reason_codes": reasons,
        "matched_rules": matched,
        "actions": actions,
        "balance_after": balance_after,
        "explanation": explanation,
    }
    if facts is not None:
        body["facts"] = facts
    return body


def build_fact_provider(session: Session, event: dict, kind: str, ts: datetime,
                        balance_before: int):
    """Return (get_fact, referenced_values). Values are cached per event."""
    cache: dict[str, object] = {}

    def compute(name: str):
        if name in cache:
            return cache[name]
        if name.startswith("event."):
            value = get_path(event, name[len("event."):])
            result = MISSING if value is MISSING or value is None else value
        elif name in FEATURES:
            result = compute_named(name, event, ts, session.history)
            if result is None:
                result = MISSING
        elif name in BUILTIN_FACTS:
            result = compute_builtin(name, event, kind, ts, session, balance_before)
            if result is None:
                result = MISSING
        else:
            result = MISSING
        cache[name] = result
        return result

    def get_fact(name: str):
        return compute(name) if isinstance(name, str) else MISSING

    def referenced_values(ruleset: CompiledRuleset | None) -> dict:
        if ruleset is None:
            return {}
        values: dict = {}
        for name in ruleset.referenced_facts():
            value = compute(name)
            values[name] = None if value is MISSING else value
        return values

    return get_fact, referenced_values


def _format_value(value) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    return str(value)


def explain(decision: str, reasons: list[str], rule_ids: list[str],
            facts: dict, system_code: str | None = None) -> str:
    fact_text = ", ".join(f"{k}={_format_value(v)}" for k, v in facts.items())
    if rule_ids:
        reason_text = " + ".join(r for r in reasons if r != "NONE") or "NONE"
        head = f"{decision} by {', '.join(rule_ids)} ({reason_text})"
    elif system_code:
        head = f"{decision} ({system_code})"
    else:
        reason_text = " + ".join(r for r in reasons if r != "NONE") or "NONE"
        head = f"{decision} ({reason_text})"
    return f"{head}; facts: {fact_text}." if fact_text else f"{head}; facts: none."
