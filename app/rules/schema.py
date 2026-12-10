"""Compiled rule structures (plain JSON-shaped dicts for conditions)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Rule:
    id: str
    priority: int
    enabled: bool
    when: dict
    decision: str
    reason: str
    freeze: bool = False
    stop: bool = False
    text: str = ""


@dataclass
class CompiledRuleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list[Rule] = field(default_factory=list)
    ok: bool = True

    def enabled_rules(self) -> list[Rule]:
        rules = [r for r in self.rules if r.enabled]
        rules.sort(key=lambda r: (r.priority, r.id))
        return rules

    def referenced_facts(self) -> list[str]:
        """Every non-event fact read by at least one enabled rule (for `facts`)."""
        names: list[str] = []

        def walk(cond: dict) -> None:
            if "fact" in cond:
                fact = cond.get("fact")
                if isinstance(fact, str) and not fact.startswith("event."):
                    if fact not in names:
                        names.append(fact)
            elif "all" in cond:
                for child in cond.get("all") or []:
                    walk(child)
            elif "any" in cond:
                for child in cond.get("any") or []:
                    walk(child)
            elif "not" in cond:
                walk(cond.get("not") or {})

        for rule in self.enabled_rules():
            walk(rule.when)
        return names


def all_ruleset(decision: str = "APPROVE", reason: str = "NONE") -> CompiledRuleset:
    """Fallback used only after a failed SESSION_START compile (Q5)."""
    return CompiledRuleset(version="fallback", default_decision=decision,
                           default_reason=reason, rules=[])
