"""Semantic checks on a compiled condition tree."""
from __future__ import annotations

from .engine import OPERATORS
from .keywords import EVENT_FIELDS, KNOWN_FACTS

VALID_DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
VALID_REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
                 "CARD_TESTING", "DORMANT_REACTIVATION", "NONE"}
MAX_DEPTH = 6


def lint_condition(cond, depth: int = 0) -> list[str]:
    errors: list[str] = []
    if depth > MAX_DEPTH:
        return ["condition nesting too deep"]
    if not isinstance(cond, dict):
        return ["condition must be an object"]
    if "fact" in cond:
        fact = cond.get("fact")
        op = cond.get("op")
        if not isinstance(fact, str):
            errors.append("fact must be a string")
        elif not fact.startswith("event.") and fact not in KNOWN_FACTS \
                and not fact.startswith("f.unknown"):
            # Unknown facts are legal (they read as missing); only flag malformed names.
            if not fact.startswith(("f.", "account.", "txn.", "counterparty.", "event.")):
                errors.append(f"unknown fact {fact!r}")
        if fact in EVENT_FIELDS and op == "is_missing":
            pass
        if op not in OPERATORS:
            errors.append(f"unknown operator {op!r}")
        value = cond.get("value")
        if op in ("in", "not_in", "contains_any") and not isinstance(value, list):
            errors.append(f"{op} needs a list value")
        if op in ("gt", "gte", "lt", "lte"):
            if isinstance(value, bool) or not isinstance(value, int):
                errors.append(f"{op} needs an integer value")
        if op == "contains_any" and isinstance(value, list):
            if any(not isinstance(v, str) for v in value):
                errors.append("contains_any values must be strings")
        return errors
    if "all" in cond:
        children = cond.get("all")
        if not isinstance(children, list):
            return ["all must be a list"]
        for child in children:
            errors.extend(lint_condition(child, depth + 1))
        return errors
    if "any" in cond:
        children = cond.get("any")
        if not isinstance(children, list):
            return ["any must be a list"]
        for child in children:
            errors.extend(lint_condition(child, depth + 1))
        return errors
    if "not" in cond:
        return lint_condition(cond.get("not"), depth + 1)
    return ["condition has no fact/all/any/not"]


def lint_compiled(rule: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(rule, dict):
        return ["compiled rule must be an object"]
    errors.extend(lint_condition(rule.get("when")))
    then = rule.get("then")
    if not isinstance(then, dict):
        errors.append("missing then")
    else:
        if then.get("decision") not in VALID_DECISIONS:
            errors.append("bad decision")
        if then.get("reason") not in VALID_REASONS:
            errors.append("bad reason")
        if not isinstance(then.get("freeze", False), bool):
            errors.append("freeze must be boolean")
    if not isinstance(rule.get("stop", False), bool):
        errors.append("stop must be boolean")
    return errors
