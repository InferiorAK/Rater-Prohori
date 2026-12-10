"""English -> CompiledRuleset: deterministic parser, then optional LLM, then 422."""
from __future__ import annotations

import asyncio
import hashlib
import logging

from .. import config
from . import llm
from .fallback_parser import DECISION_RE, _extract_condition, _parse_outcome, parse_condition
from .lint import lint_compiled
from .schema import CompiledRuleset, Rule

log = logging.getLogger("nightwatch.compiler")

_CACHE: dict[str, dict | None] = {}

# A rule that can never match: its fact is not in the keyword table, so it is
# missing, and `eq` is false on a missing fact. Used only for a bad translation.
_NEVER_MATCH = {"fact": "f.unknown_uncompiled", "op": "eq", "value": 0}


def _cache_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_rule_text(text: str) -> dict | None:
    """Deterministic translation of one rule text into {when, then, stop}."""
    if not isinstance(text, str) or not text.strip():
        return None
    outcome = _parse_outcome(text)
    if outcome is None:
        return None
    match = DECISION_RE.search(text)
    if match is None:
        return None
    condition_text = _extract_condition(text, match.start())
    if not condition_text:
        return None
    when = parse_condition(condition_text)
    if when is None:
        return None
    compiled = {
        "when": when,
        "then": {
            "decision": outcome["decision"],
            "reason": outcome["reason"],
            "freeze": outcome["freeze"],
        },
        "stop": outcome["stop"],
    }
    if lint_compiled(compiled):
        return None
    return compiled


async def compile_text(text: str) -> dict | None:
    key = _cache_key(text)
    if key in _CACHE:
        return _CACHE[key]

    compiled = parse_rule_text(text)
    if compiled is not None:
        _CACHE[key] = compiled
        return compiled

    if llm.available() and config.LLM_API_KEY:
        try:
            result = await asyncio.wait_for(llm.compile_with_llm(text),
                                            timeout=config.LLM_TIMEOUT_S)
        except Exception:
            result = None
        errors = lint_compiled(result) if isinstance(result, dict) else ["not valid JSON"]
        if isinstance(result, dict) and not errors:
            _CACHE[key] = result
            return result
        try:
            retry = await asyncio.wait_for(
                llm.compile_with_llm(text, errors), timeout=config.LLM_TIMEOUT_S)
        except Exception:
            retry = None
        if isinstance(retry, dict) and not lint_compiled(retry):
            _CACHE[key] = retry
            return retry

    _CACHE[key] = None
    return None


def default_only(rules_json: dict) -> CompiledRuleset:
    """The state after a failed SESSION_START: no rules, just the default."""
    default = rules_json.get("default") or {}
    return CompiledRuleset(
        version=str(rules_json.get("version", "")),
        default_decision=default.get("decision", "APPROVE"),
        default_reason=default.get("reason", "NONE"),
        rules=[],
        ok=False,
    )


async def compile_ruleset(rules_json: dict) -> CompiledRuleset:
    rule_specs = rules_json.get("rules") or []
    if not isinstance(rule_specs, list):
        rule_specs = []
    texts = [spec.get("text", "") if isinstance(spec, dict) else "" for spec in rule_specs]
    enabled = [bool(spec.get("enabled", True)) if isinstance(spec, dict) else False
               for spec in rule_specs]

    try:
        results = await asyncio.wait_for(
            asyncio.gather(*(compile_text(t) for t in texts), return_exceptions=True),
            timeout=config.COMPILE_BUDGET_S,
        )
    except asyncio.TimeoutError:
        results = [None] * len(texts)

    default = rules_json.get("default") or {}
    compiled_rules: list[Rule] = []
    ok = True
    for spec, compiled, is_enabled in zip(rule_specs, results, enabled):
        failed = isinstance(compiled, Exception) or not isinstance(compiled, dict)
        if failed:
            if is_enabled:
                # Degrade one rule rather than failing the whole night: the
                # missing fact makes its condition false.  The ACK is still the
                # graded answer, and every other rule stays exact.
                ok = False
                rule_id = spec.get("id", "?") if isinstance(spec, dict) else "?"
                log.warning("could not compile rule %s: %r", rule_id,
                            spec.get("text") if isinstance(spec, dict) else spec)
            compiled = {
                "when": _NEVER_MATCH,
                "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False},
                "stop": False,
            }
        then = compiled.get("then") or {}
        compiled_rules.append(Rule(
            id=str(spec.get("id", "")),
            priority=int(spec.get("priority", 0)) if isinstance(spec.get("priority"), int) else 0,
            enabled=is_enabled,
            when=compiled.get("when") or _NEVER_MATCH,
            decision=then.get("decision", "APPROVE"),
            reason=then.get("reason", "NONE"),
            freeze=bool(then.get("freeze", False)),
            stop=bool(compiled.get("stop", False)),
            text=spec.get("text", "") if isinstance(spec, dict) else "",
        ))

    return CompiledRuleset(
        version=str(rules_json.get("version", "")),
        default_decision=default.get("decision", "APPROVE"),
        default_reason=default.get("reason", "NONE"),
        rules=compiled_rules,
        ok=ok,
    )
