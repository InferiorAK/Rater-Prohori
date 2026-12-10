"""Exact rule evaluation (Rule Language section 1.3/1.4, ARCHITECTURE section 10)."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from ..features.compute import MISSING, same_json
from .schema import CompiledRuleset, Rule

OPERATORS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in",
             "contains_any", "is_missing"}


@dataclass
class EngineResult:
    decision: str
    reasons: list[str]
    matched_rules: list[str]
    freeze: bool = False
    matched_rule_objects: list[Rule] = field(default_factory=list)


def is_num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _nfc_lower(value: str) -> str:
    return unicodedata.normalize("NFC", value).lower()


def eval_condition(cond: dict, get_fact) -> bool:
    if not isinstance(cond, dict):
        return False
    if "fact" in cond:
        return eval_leaf(cond, get_fact)
    if "all" in cond:
        children = cond.get("all")
        if not isinstance(children, list):
            return False
        return all(eval_condition(c, get_fact) for c in children)
    if "any" in cond:
        children = cond.get("any")
        if not isinstance(children, list):
            return False
        return any(eval_condition(c, get_fact) for c in children)
    if "not" in cond:
        child = cond.get("not")
        return not eval_condition(child, get_fact)
    return False


def eval_leaf(cond: dict, get_fact) -> bool:
    fact = get_fact(cond.get("fact"))
    op = cond.get("op")
    value = cond.get("value")

    if op == "is_missing":
        return fact is MISSING or fact is None

    # Every other operator is false for a missing / null fact.
    if fact is MISSING or fact is None:
        return False

    if op == "eq":
        return same_json(fact, value)
    if op == "neq":
        # A value of a different JSON type is a type mismatch -> false, not true.
        if not same_json_type(fact, value):
            return False
        return not same_json(fact, value)
    if op in ("gt", "gte", "lt", "lte"):
        if not is_num(fact) or not isinstance(value, int) or isinstance(value, bool):
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        matched = any(same_json(fact, element) for element in value)
        return matched if op == "in" else not matched
    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, list):
            return False
        if not value:
            return False
        haystack = _nfc_lower(fact)
        for element in value:
            if not isinstance(element, str):
                continue
            if _nfc_lower(element) in haystack:
                return True
        return False
    return False


def same_json_type(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return True
    return type(a) is type(b)


def merge_outcomes(outcomes: list[Rule]) -> tuple[str, list[str], bool]:
    """Q1 (updated): most severe decision wins; only the winning decision's
    reasons are reported, in evaluation order, deduplicated."""
    if not outcomes:
        return "APPROVE", [], False
    severity = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
    decision = max((r.decision for r in outcomes), key=lambda d: severity.get(d, 0))
    reasons: list[str] = []
    for rule in outcomes:
        if rule.decision == decision and rule.reason not in reasons:
            reasons.append(rule.reason)
    freeze = any(r.decision == "DECLINE" and r.freeze for r in outcomes)
    return decision, reasons, freeze


def evaluate(ruleset: CompiledRuleset | None, get_fact) -> EngineResult:
    if ruleset is None:
        return EngineResult("APPROVE", ["NONE"], [])

    matched: list[Rule] = []
    for rule in ruleset.enabled_rules():
        if eval_condition(rule.when, get_fact):
            matched.append(rule)
            if rule.stop:
                break

    if not matched:
        return EngineResult(ruleset.default_decision,
                            [ruleset.default_reason], [])

    decision, reasons, freeze = merge_outcomes(matched)
    return EngineResult(decision, reasons, [r.id for r in matched], freeze, matched)
