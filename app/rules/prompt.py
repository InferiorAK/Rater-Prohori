"""System prompt for the optional LLM tier, generated from the keyword table."""
from __future__ import annotations

from .keywords import BUILTIN_FACTS, EVENT_FIELDS, FEATURES

SYSTEM_PROMPT = """You translate one bank fraud rule from English into a JSON condition tree.
Output JSON only, no prose. Translate literally: never add, remove or "fix" a condition.
If a value's type differs from what the fact holds, keep the type the text names.

OUTPUT SHAPE
{"when": <condition>, "then": {"decision": "APPROVE|HOLD|DECLINE",
  "reason": "ACCOUNT_TAKEOVER|MULE_ACTIVITY|SOCIAL_ENGINEERING_SCAM|CARD_TESTING|DORMANT_REACTIVATION|NONE",
  "freeze": true|false}, "stop": true|false}

CONDITION
{"fact": KEYWORD, "op": OPERATOR, "value": VALUE}
{"all": [condition, ...]}   (empty all is true)
{"any": [condition, ...]}   (empty any is false)
{"not": condition}
OPERATORS: eq neq gt gte lt lte in not_in contains_any is_missing

CONVENTIONS
- "X or more"/"at least X" -> gte; "X or less"/"no more than X" -> lte;
  "more than X" -> gt; "less than X" -> lt.
- "is not equal to"/"is something other than" -> neq; "is one of" -> in;
  "is none of" -> not_in; "contains any of these, ignoring case" -> contains_any.
- "it is not the case that ..." -> not over the whole group it covers.
- "is missing or null" -> is_missing (value null).
- "both ... and ..."/"all of these"/"three things" -> all; "either ... or ..."/
  "any one of these" -> any.
- Double-quoted text is an exact string value (case, spacing, Bangla kept).
- true/false/null are JSON literals; "the number 1" -> 1; "the string "7000"" -> "7000".
- "sent by RTGS" -> event.rail eq "RTGS"; "elderly customers" -> event.customer.segment
  eq "ELDERLY"; "aged 60 or more" -> event.customer.age_band eq "60+".
- A concept or window with no keyword below reads as a missing fact: emit a fact name
  like "f.unknown_risk_score" (it is never computed). Do not invent a computation.
- If a past fact's definition says the current event does not count, that is simply
  what the feature returns; do not add conditions for it.
- stop true on "don't check any further rules", false on "keep checking the rest".
- freeze true only on "freeze the account".

EVENT FIELDS
{event_fields}

BUILT-IN FACTS
{builtins}

FEATURES
{features}

EXAMPLES
Text: If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a
payee they have never paid before, and on top of both of those either the amount is 50000
Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS
cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline
it as an account takeover, freeze the account, and don't check any further rules.
JSON: {{"when": {{"all": [{{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}},
{{"fact": "counterparty.is_new", "op": "eq", "value": true}},
{{"any": [{{"fact": "event.amount", "op": "gte", "value": 50000}},
{{"fact": "f.out_count_10m", "op": "gte", "value": 1}}]}}]}},
"then": {{"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true}}, "stop": true}}

Text: If the customer has failed to log in 2 or more times in the 45 minutes before this
event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an
account takeover, and keep checking the rest.
JSON: {{"when": {{"all": [{{"fact": "f.failed_logins_45m", "op": "gte", "value": 2}},
{{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}}]}},
"then": {{"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": false}}, "stop": false}}
"""


def build_system_prompt() -> str:
    event_fields = "\n".join(f"- {name}" for name in sorted(EVENT_FIELDS))
    builtins = "\n".join(f"- {name} ({kind})" for name, kind in sorted(BUILTIN_FACTS.items()))
    features = "\n".join(f"- {name} ({kind})" for name, kind in sorted(FEATURES.items()))
    # The examples use doubled braces for readability in source; the prompt
    # itself must show plain JSON.
    prompt = SYSTEM_PROMPT.replace("{{", "{").replace("}}", "}")
    return (prompt
            .replace("{event_fields}", event_fields)
            .replace("{builtins}", builtins)
            .replace("{features}", features))


def user_prompt(text: str, lint_errors: list[str] | None = None) -> str:
    prompt = f"Rule text:\n{text}\nJSON:"
    if lint_errors:
        prompt += "\nThe previous answer was rejected for: " + "; ".join(lint_errors) + \
                  "\nReturn corrected JSON only."
    return prompt
