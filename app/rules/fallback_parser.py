"""Deterministic English -> rule compiler.

Rule Language section 1.7 fixes the wording conventions, so a careful
deterministic parser is both fast and predictable. It is the first tier here;
an optional LLM (rules/llm.py) is only consulted when this returns None.
"""
from __future__ import annotations

import re

from ..features.registry import FEATURES

# ---------------------------------------------------------------------------
# Lexical helpers
# ---------------------------------------------------------------------------

QUOTE_PAIRS = {'"': '"', "\u201c": "\u201d", "\u2018": "\u2019", "'": "'"}


def _normalise(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    # Collapse runs of whitespace outside quotes only: open-text values keep
    # their exact spacing.
    out: list[str] = []
    in_quote = False
    for ch in text:
        if ch == '"':
            in_quote = not in_quote
            out.append(ch)
        elif not in_quote and ch.isspace():
            if out and out[-1] != " ":
                out.append(" ")
        else:
            out.append(ch)
    return "".join(out).strip()


def _protected_mask(text: str) -> list[bool]:
    """Mark characters inside parentheses or quotes so we never split there."""
    mask = [False] * len(text)
    depth = 0
    quote: str | None = None
    for i, ch in enumerate(text):
        if quote is not None:
            mask[i] = True
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "\u201c", "\u2018"):
            quote = QUOTE_PAIRS.get(ch, ch)
            mask[i] = True
        elif ch == "(":
            depth += 1
            mask[i] = True
        elif ch == ")":
            depth = max(0, depth - 1)
            mask[i] = True
        elif depth > 0:
            mask[i] = True
    return mask


def _find_top(text: str, pattern: str) -> list[re.Match]:
    mask = _protected_mask(text)
    found = []
    for m in re.finditer(pattern, text, flags=re.IGNORECASE):
        if m.start() < len(mask) and mask[m.start()]:
            continue
        found.append(m)
    return found


def _split_top(text: str, pattern: str) -> list[str]:
    pieces: list[str] = []
    last = 0
    for m in _find_top(text, pattern):
        pieces.append(text[last:m.start()])
        last = m.end()
    pieces.append(text[last:])
    return [p.strip(" ,;.") for p in pieces if p.strip(" ,;.")]


def _clean(text: str) -> str:
    text = _normalise(text)
    text = re.sub(r"^(?:then|so|and)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:once that matches|once matched)[, ]*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"[,;]?\s*then\s*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"[,;]?\s*once that matches[,.]?\s*$", "", text, flags=re.IGNORECASE)
    # A conjunction left dangling by cutting at the outcome/stop sentence.
    text = re.sub(r"[,;]?\s+(?:and|or)\s*$", "", text, flags=re.IGNORECASE)
    return text.strip(" ,;.")


# ---------------------------------------------------------------------------
# Outcome extraction
# ---------------------------------------------------------------------------

REASONS = [
    ("account takeover", "ACCOUNT_TAKEOVER"),
    ("mule activity", "MULE_ACTIVITY"),
    ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    ("card testing", "CARD_TESTING"),
    ("dormant reactivation", "DORMANT_REACTIVATION"),
    ("no fraud reason", "NONE"),
]

DECISION_RE = re.compile(r"\b(approve|hold|decline)\b", re.IGNORECASE)
INTRO_RE = re.compile(r"\b(if|when|whenever)\b", re.IGNORECASE)


def _parse_outcome(text: str) -> dict | None:
    lower = text.lower()
    m = DECISION_RE.search(lower)
    if not m:
        return None
    decision = {"approve": "APPROVE", "hold": "HOLD", "decline": "DECLINE"}[m.group(1).lower()]
    reason = "NONE"
    for phrase, code in REASONS:
        if phrase in lower:
            reason = code
            break
    freeze = bool(re.search(r"freeze the (?:customer'?s )?account", lower))
    stop = bool(re.search(r"don'?t check any further rules|do not check any further rules"
                         r"|stop checking|no further rules", lower))
    return {"decision": decision, "reason": reason, "freeze": freeze, "stop": stop}


def _extract_condition(text: str, decision_pos: int) -> str | None:
    lower = text.lower()
    intro = INTRO_RE.search(lower)
    if intro is not None and intro.start() <= decision_pos:
        cond_start = intro.end()
        cond_end = decision_pos
        return _clean(text[cond_start:cond_end])
    if intro is not None and intro.start() > decision_pos:
        # Outcome first ("Decline it ... when <condition> ..."), condition runs
        # from the introducer to the first trailing outcome / stop sentence.
        cond_start = intro.end()
        tail_markers = [
            r"don'?t check any further rules",
            r"do not check any further rules",
            r"keep checking the rest",
            r"freeze the account",
            r"\bonce that matches\b",
        ]
        cond_end = len(text)
        for marker in tail_markers:
            mm = re.search(marker, text[cond_start:], re.IGNORECASE)
            if mm:
                cond_end = min(cond_end, cond_start + mm.start())
        return _clean(text[cond_start:cond_end])
    return _clean(text[:decision_pos])


# ---------------------------------------------------------------------------
# Condition parsing
# ---------------------------------------------------------------------------

GROUP_PREFIXES = [
    (r"^(?:the following are all true|all of these(?: are true| are met)?"
     r"|all of the following(?: are true| are met)?)\s*:?\s*", "all"),
    (r"^(?:any one of (?:these|the following)|any of (?:these|the following))"
     r"(?: is true| are true)?\s*:?\s*", "any"),
    (r"^(?:the following )?(?:\d+|two|three|four|five) things"
     r"(?: come together| are true)?\s*:?\s*", "all"),
    (r"^both of these(?: are true)?\s*:?\s*", "all"),
]


def parse_condition(text: str) -> dict | None:
    text = _clean(text)
    if not text:
        return None

    # A fully parenthesised condition is the same condition. The mask keeps
    # inner parentheses intact while outer ones are unwrapped.
    while text.startswith("(") and text.endswith(")"):
        inner = text[1:-1].strip()
        if not inner:
            break
        text = inner

    text = re.sub(r"^on top of both of those\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^on top of that\s+", "", text, flags=re.IGNORECASE)

    lower = text.lower()
    m = re.match(r"^it(?:'s| is) not the case that\s+(.+)$", text, re.IGNORECASE)
    if m:
        child = parse_condition(m.group(1))
        return {"not": child} if child else None

    # "neither A nor B" is the negation of the disjunction (defensive: the
    # desk's own convention uses "it is not the case that ...").
    m = re.match(r"^neither\s+(.+?)\s+nor\s+(.+)$", text, re.IGNORECASE)
    if m:
        children = [parse_condition(p) for p in (m.group(1), m.group(2))]
        if all(children):
            return {"not": {"any": children}}

    if re.match(r"^all of an empty list of conditions(?: are met)?,? which is always true\.?$",
                lower):
        return {"all": []}

    # explicit disjunction
    if lower.startswith("either "):
        body = _clean(text[7:])
        # "50000 Taka or more" is a boundary, not a disjunction.
        parts = _split_top(body, r"\bor\b(?!\s+(?:more|less|fewer)\b)")
        if len(parts) > 1:
            children = [parse_condition(p) for p in parts]
            if all(children):
                return {"any": children}

    # explicit group prefixes
    for pattern, kind in GROUP_PREFIXES:
        mm = re.match(pattern, text, re.IGNORECASE)
        if mm:
            body = _clean(text[mm.end():])
            if kind == "all":
                parts = _split_list(body)
                children = [parse_condition(p) for p in parts]
                if all(children):
                    return {"all": children}
            else:
                parts = _split_list(body, split_and=False)
                children = [parse_condition(p) for p in parts]
                if all(children):
                    return {"any": children}

    # "both A and B" is an explicit conjunction.
    if lower.startswith("both "):
        body = _clean(text[5:])
        parts = _split_top(body, r"\s+and\s+")
        if len(parts) > 1:
            children = [parse_condition(p) for p in parts]
            if all(children):
                return {"all": children}

    # plain conjunction
    parts = _split_top(text, r"\s+and\s+")
    if len(parts) > 1:
        children = [parse_condition(p) for p in parts]
        if all(children):
            return {"all": children}

    # A bare "A or B" disjunction. "X or more/less/fewer" is a boundary and
    # stays with its atom; quotes and parentheses are masked. The desk's own
    # convention uses "either ... or ...", but free wording may still say
    # "or" between two complete conditions.
    or_parts = _split_top(text, r"\s+or\s+(?!more\b|less\b|fewer\b)")
    if len(or_parts) > 1:
        children = [parse_condition(p) for p in or_parts]
        if all(children):
            return {"any": children}

    return parse_atom(text)


def _split_list(text: str, split_and: bool = True) -> list[str]:
    pieces = _split_top(text, r"[,;]")
    out: list[str] = []
    for piece in pieces:
        if split_and:
            out.extend(_split_top(piece, r"\s+and\s+"))
        else:
            # Split the spoken OR list, but keep "50000 or more" intact.
            out.extend(_split_top(piece, r"\bor\b(?!\s+(?:more|less|fewer)\b)"))
    return [p for p in (_clean(p) for p in out) if p]


# ---------------------------------------------------------------------------
# Atoms
# ---------------------------------------------------------------------------

MISSING_RE = re.compile(r"^(?P<subj>.+?)\s+(?:is|are|was|were)\s+missing or (?:is )?null$",
                        re.IGNORECASE)
CONTAINS_RE = re.compile(
    r"^(?P<subj>.+?)\s+contains any of(?:\s+these)?(?:\s+values)?,?\s*ignoring case:?\s*"
    r"(?P<vals>.+)$",
    re.IGNORECASE)
NONE_OF_RE = re.compile(r"^(?P<subj>.+?)\s+is none of(?: these)?\s*:?\s*(?P<vals>.+)$",
                        re.IGNORECASE)
ONE_OF_RE = re.compile(r"^(?P<subj>.+?)\s+is (?:one|any one) of(?: these)?\s*:?\s*(?P<vals>.+)$",
                       re.IGNORECASE)
NOT_ONE_OF_RE = re.compile(r"^(?P<subj>.+?)\s+is not one of(?: these)?\s*:?\s*(?P<vals>.+)$",
                           re.IGNORECASE)

# A comparison operator followed by the value at the end of a clause.
TAIL_OPS = [
    (r"is\s+not\s+equal\s+to", "neq"),
    (r"is\s+something\s+other\s+than", "neq"),
    (r"is\s+equal\s+to", "eq"),
    (r"equals", "eq"),
    (r"is\s+at\s+least", "gte"),
    (r"is\s+at\s+most", "lte"),
    (r"is\s+no\s+more\s+than", "lte"),
    (r"is\s+more\s+than", "gt"),
    (r"is\s+less\s+than", "lt"),
    (r"at\s+least", "gte"),
    (r"at\s+most", "lte"),
    (r"no\s+more\s+than", "lte"),
    (r"more\s+than", "gt"),
    (r"less\s+than", "lt"),
    (r"is|are|was|were", "eq"),
]
OP_ONLY_RE = re.compile("|".join(f"(?:{p})" for p, _ in TAIL_OPS), re.IGNORECASE)
VALUE_STOP_RE = re.compile(
    r"\b(?:before this|in the \d+ minutes|in the last \d+ minutes|whose|and keep"
    r"|and don'?t|then|because)\b", re.IGNORECASE)


def parse_atom(text: str) -> dict | None:
    text = _clean(text)
    if not text:
        return None
    lower = text.lower()

    # ---- boolean / special phrases ---------------------------------------
    # Only use the boolean shorthand when the clause has no explicit comparison;
    # e.g. "whether the payee is new equals the number 1" must stay `eq 1`.
    if not _has_explicit_comparison(text):
        boolean = _boolean_atom(text)
        if boolean is not None:
            return boolean

    # ---- is missing or null ---------------------------------------------
    m = MISSING_RE.match(text)
    if m:
        fact = resolve_subject(m.group("subj")) or _unknown_fact(m.group("subj"))
        return {"fact": fact, "op": "is_missing", "value": None}

    # ---- list operators ---------------------------------------------------
    m = CONTAINS_RE.match(text)
    if m:
        fact = resolve_subject(m.group("subj")) or _unknown_fact(m.group("subj"))
        return {"fact": fact, "op": "contains_any",
                "value": _parse_list(m.group("vals"), fact)}
    m = NOT_ONE_OF_RE.match(text)
    if m:
        fact = resolve_subject(m.group("subj")) or _unknown_fact(m.group("subj"))
        return {"fact": fact, "op": "not_in", "value": _parse_list(m.group("vals"), fact)}
    m = NONE_OF_RE.match(text)
    if m:
        fact = resolve_subject(m.group("subj")) or _unknown_fact(m.group("subj"))
        return {"fact": fact, "op": "not_in", "value": _parse_list(m.group("vals"), fact)}
    m = ONE_OF_RE.match(text)
    if m:
        fact = resolve_subject(m.group("subj")) or _unknown_fact(m.group("subj"))
        return {"fact": fact, "op": "in", "value": _parse_list(m.group("vals"), fact)}

    # ---- feature-specific spoken forms -----------------------------------
    special = _feature_special(text)
    if special is not None:
        return special

    # ---- general comparison ----------------------------------------------
    # Walk operators from right to left: the main comparison is the last one.
    matches = _find_top(text, OP_ONLY_RE.pattern)
    for match in reversed(matches):
        subject_text = _clean(text[:match.start()])
        rest = _clean(text[match.end():])
        if not subject_text or not rest:
            continue
        if VALUE_STOP_RE.search(rest):
            continue
        fact = resolve_subject(subject_text) or _unknown_fact(subject_text)
        op, value = _parse_value(rest, fact, _op_for(match.group(0)))
        if op is None:
            continue
        return {"fact": fact, "op": op, "value": value}
    return None


EXPLICIT_COMPARISON_RE = re.compile(
    r"\b(?:equals|is\s+equal\s+to|is\s+not\s+equal\s+to"
    r"|is\s+something\s+other\s+than|at\s+least|at\s+most|no\s+more\s+than"
    r"|more\s+than|less\s+than|is\s+one\s+of|is\s+none\s+of"
    r"|contains\s+any\s+of\s+these|is\s+missing\s+or\s+null)\b"
    r"|(?:is|are|was|were)\s+(?:-?\d|true\b|false\b|null\b|the\s+(?:number|string)\b)",
    re.IGNORECASE)


def _has_explicit_comparison(text: str) -> bool:
    return bool(EXPLICIT_COMPARISON_RE.search(text))


def _unknown_fact(subject: str) -> str:
    """A concept the table does not define reads as a missing fact (never an error)."""
    slug = re.sub(r"[^a-z0-9]+", "_", subject.lower()).strip("_")[:48]
    return f"f.unknown_{slug or 'fact'}"


def _op_for(text: str) -> str:
    for pattern, op in TAIL_OPS:
        if re.fullmatch(pattern, text, re.IGNORECASE):
            return op
    return "eq"


# ---------------------------------------------------------------------------
# Value parsing
# ---------------------------------------------------------------------------

NUM_RE = re.compile(r"^-?\d+$")


def _parse_value(rest: str, fact: str, op: str):
    rest = rest.strip(" ,;.")
    lower = rest.lower()

    if lower.startswith("one of an empty list"):
        return "in", []
    if lower.startswith("all of an empty list"):
        return "all_empty", []

    # "is not 5000" / "is not the number 1" / "is not "
    # ("is not equal to ..." is already handled by the operator table).
    if op == "eq" and lower.startswith("not ") and not rest.startswith('"'):
        op = "neq"
        rest = rest[4:].strip()
        lower = rest.lower()

    # Leading boundary words may follow a generic "is".
    for prefix, new_op in [
        ("at least ", "gte"), ("at most ", "lte"), ("no more than ", "lte"),
        ("more than ", "gt"), ("less than ", "lt"),
        ("not equal to ", "neq"), ("something other than ", "neq"),
        ("equal to ", "eq"),
    ]:
        if lower.startswith(prefix):
            op = new_op
            rest = rest[len(prefix):].strip()
            lower = rest.lower()
            break

    suffix_more = bool(re.search(r"\bor more\b$", lower))
    suffix_less = bool(re.search(r"\bor less\b$|\bor fewer\b$", lower))
    rest = re.sub(r"\s+(?:or more|or less|or fewer)\s*$", "", rest, flags=re.IGNORECASE)
    if suffix_more and op in ("eq", "gte", "gt"):
        op = "gte" if op != "gt" else "gt"
    elif suffix_less and op in ("eq", "lte", "lt"):
        op = "lte" if op != "lt" else "lt"

    rest = re.sub(r"\s+(?:taka|tk|minutes?|times?|days?|hours?)\s*\.?$", "",
                  rest, flags=re.IGNORECASE).strip()
    rest = re.sub(r"^the number\s+", "", rest, flags=re.IGNORECASE)
    rest = re.sub(r"^the string\s+", "", rest, flags=re.IGNORECASE)
    if fact == "event.biller_category":
        rest = re.sub(r"^(?:a |an |the )?(?:bill )?(?:for )", "", rest,
                      flags=re.IGNORECASE).strip()

    if rest.startswith('"') and rest.endswith('"') and len(rest) >= 2:
        return op, rest[1:-1]
    if NUM_RE.match(rest):
        return op, int(rest)
    if lower in ("true", "false"):
        return op, lower == "true"
    if lower == "null":
        return op, None

    mapped = _enum_value(fact, rest)
    if mapped is not None:
        return op, mapped

    # Open text spoken in double quotes; otherwise keep the words verbatim.
    if rest.startswith('"') and rest.endswith('"'):
        return op, rest[1:-1]
    if rest.startswith('"'):
        return op, rest.strip('"')
    return op, rest


def _list_item(fact: str, piece: str):
    """Return (recognised, value) for one list element, without guessing."""
    piece = piece.strip(" ,;.()")
    if not piece:
        return False, None
    if piece.startswith('"') and piece.endswith('"') and len(piece) >= 2:
        return True, piece[1:-1]
    mapped = _enum_value(fact, piece)
    if mapped is not None:
        return True, mapped
    if NUM_RE.match(piece):
        return True, int(piece)
    if piece.lower() in ("true", "false"):
        return True, piece.lower() == "true"
    if piece.lower() == "null":
        return True, None
    return False, None


def _parse_list(text: str, fact: str) -> list:
    text = text.strip(" ,;.")
    if "empty list" in text.lower():
        return []

    pieces = _split_top(text, r"[,;]")
    values: list = []
    for piece in pieces:
        # An Oxford comma leaves "and BUSINESS" as its own piece.
        piece = re.sub(r"^(?:and|or)\s+", "", piece.strip())
        known, value = _list_item(fact, piece)
        if known:
            values.append(value)
            continue
        # One piece may hold several enum values: "STUDENT and SALARIED".
        # A boundary phrase ("aged 60 or more") or an age band ("between 18
        # and 25") was already recognised above and stays whole.
        for sub in re.split(r"\s+and\s+|\s+or\s+(?!more\b|less\b|fewer\b)", piece):
            sub = sub.strip(" ,;.()")
            if not sub:
                continue
            known, value = _list_item(fact, sub)
            values.append(value if known else sub)
    return values


def _enum_value(fact: str, text: str):
    lower = text.lower().strip(" .,;")
    if fact == "event.customer.segment":
        table = {
            "student": "STUDENT", "students": "STUDENT",
            "salaried": "SALARIED", "salary earners": "SALARIED",
            "salary earners": "SALARIED", "salaried customers": "SALARIED",
            "business": "BUSINESS", "business customers": "BUSINESS",
            "elderly": "ELDERLY", "elderly customers": "ELDERLY",
            "expat family": "EXPAT_FAMILY", "expat families": "EXPAT_FAMILY",
            "expat_family": "EXPAT_FAMILY", "expat-family": "EXPAT_FAMILY",
            "expat family customers": "EXPAT_FAMILY",
            "general": "GENERAL", "general customers": "GENERAL",
        }
        return table.get(lower)
    if fact == "event.customer.age_band":
        table = {
            "aged 60 or more": "60+", "60 or older": "60+", "60 and over": "60+",
            "aged 60 or older": "60+", "60+": "60+",
            "aged between 18 and 25": "18-25", "18-25": "18-25",
            "between 18 and 25": "18-25",
            "26-35": "26-35", "between 26 and 35": "26-35",
            "36-45": "36-45", "between 36 and 45": "36-45",
            "46-59": "46-59", "between 46 and 59": "46-59",
        }
        return table.get(lower)
    if fact == "event.rail":
        return {r.lower(): r for r in ("NPSB", "BEFTN", "RTGS", "INTERNAL")}.get(lower)
    if fact == "event.entry_mode":
        return {"online": "ONLINE", "pos": "POS", "point of sale": "POS"}.get(lower)
    if fact == "event.verdict":
        return {"fraud": "FRAUD", "legit": "LEGIT"}.get(lower)
    return None


# ---------------------------------------------------------------------------
# Subject  ->  keyword
# ---------------------------------------------------------------------------

SUBJECT_PATTERNS = [
    (r"\bmerchant'?s? category\b|\bmerchant'?s? type\b|\bwhat the merchant sells\b"
     r"|\bmerchant sells\b", "event.merchant.category"),
    (r"\bmerchant'?s? country\b", "event.merchant.country"),
    (r"\bmerchant'?s? id\b|\bmerchant id\b|\bthe merchant\b", "event.merchant.id"),
    (r"\bentry mode\b|\bhow the card was used\b", "event.entry_mode"),
    (r"\bbiller category\b|\bkind of bill\b|\bbill category\b|\bbill (?:is|was) for\b",
     "event.biller_category"),
    (r"\bwho paid the salary\b|\bsalary source\b|\bsource of the salary\b"
     r"|\bsalary (?:came|comes) from\b", "event.source"),
    (r"\bsource country\b|\bwhere the (?:remittance|money) came from\b"
     r"|\bremittance (?:came|comes) from\b", "event.source_country"),
    (r"\b(?<!saved )payee'?s? bank\b|\bcounterparty bank\b", "event.counterparty.bank"),
    (r"\b(?<!saved )payee'?s? name\b|\bcounterparty name\b", "event.counterparty.name"),
    (r"\b(?<!saved )payee'?s? account\b|\bcounterparty account\b|\bpayee account\b",
     "event.counterparty.account_id"),
    (r"\bdate (?:this customer )?first paid\b|\bfirst seen\b",
     "event.counterparty.first_seen"),
    (r"\bbeneficiary'?s? account\b|\baccount saved as a (?:beneficiary|payee)\b",
     "event.beneficiary.account_id"),
    (r"\bbeneficiary'?s? bank\b|\bsaved payee'?s? bank\b", "event.beneficiary.bank"),
    (r"\bbeneficiary'?s? name\b|\bsaved payee'?s? name\b", "event.beneficiary.name"),
    (r"\bnew device id\b|\bdevice after the change\b", "event.new_device_id"),
    (r"\bold device id\b|\bdevice before the change\b", "event.old_device_id"),
    (r"\breset method\b|\bmethod of the password reset\b|\bhow the password was reset\b"
     r"|\bpassword was reset (?:by|using|with)\b", "event.method"),
    (r"\bagent id\b|\bmfs agent\b", "event.agent_id"),
    (r"\bcustomer'?s? own account\b|\bevent'?s account\b|\baccount at the bank\b",
     "event.account_id"),
    (r"\bwhether the login (?:worked|succeeded|was successful)\b"
     r"|\bthe login (?:worked|succeeded)\b", "event.success"),
    (r"\baccount age\b|\bdays since (?:the )?(?:customer'?s? )?account was opened\b",
     "event.customer.account_age_days"),
    (r"\bdays since (?:the customer was )?last active\b|\blast active days\b",
     "event.customer.last_active_days"),
    (r"\bpercentage of (?:the )?(?:customer'?s? )?average monthly\b"
     r"|\bamount as a percentage\b",
     "txn.amount_pct_of_monthly_avg"),
    (r"\baverage monthly outgoing\b|\bavg monthly out\b|\baverage monthly out\b",
     "event.customer.avg_monthly_out"),
    (r"\bwhether the geo is (?:exactly )?(?:the customer'?s? )?home\b|\bgeo is home\b",
     "txn.geo_is_home"),
    (r"\bhome geo\b|\bhome city\b|\bhome district\b|\bthe customer'?s? usual (?:city|district)\b"
     r"|\busual city or district\b", "event.customer.home_geo"),
    (r"\bcustomer'?s? segment\b|\bsegment of the customer\b|\bthe segment\b",
     "event.customer.segment"),
    (r"\bcustomer'?s? age band\b|\bage band\b|\bcustomer'?s? age\b",
     "event.customer.age_band"),
    (r"\bcustomer'?s? id\b|\bcustomer id\b|\bthe customer identifier\b|^the customer$",
     "event.customer.id"),
    (r"\bref seq\b|\bseq of the earlier event\b|\bsequence number of the earlier event\b",
     "event.ref_seq"),
    (r"\bthe verdict\b|\banalyst'?s? verdict\b", "event.verdict"),
    (r"\bcard id\b|\bthe card\b", "event.card_id"),
    (r"\bdevice id\b|\bthe device used\b|\bthe device\b", "event.device_id"),
    (r"\bthe rail\b|\btransfer rail\b|\btransfer'?s? rail\b|\brail of the transfer\b",
     "event.rail"),
    (r"\bthe memo\b|\bthe customer'?s? memo\b|\btransfer memo\b|\bfree text\b"
     r"|\bnote (?:the customer|written) \b|\bthe note\b", "event.memo"),
    (r"\bthe geo\b|\blocation\b|\bplace where\b|\bthe place\b"
     r"|\bwhere (?:this|the) event (?:was made|happened)\b", "event.geo"),
    (r"\bthe amount\b|\btransaction amount\b|\btransfer amount\b|\bthe money\b",
     "event.amount"),
    (r"\bavailable balance\b|\baccount balance\b|\bthe balance\b"
     r"|\bwhat the customer could still spend\b", "account.balance"),
    (r"\bhour of the day\b|\bthe hour\b|\bdhaka hour\b", "txn.hour"),
    (r"\bwhether the payee is new\b|\bthe payee is new\b|\bnew payee\b"
     r"|\bwhether this is a transfer to a payee\b.*\bnever paid before\b",
     "counterparty.is_new"),
    (r"\bhow many days ago\b.*\bfirst paid\b|\bfirst seen days\b",
     "counterparty.first_seen_days"),
    (r"\bconfirmed (?:as a )?fraudster\b|\bconfirmed fraud\b"
     r"|\bwhether (?:the bank'?s? analysts have confirmed|the payee is confirmed)\b",
     "counterparty.confirmed_fraud"),
    (r"\bminutes since\b.*\bbeneficiary\b|\bbeneficiary add\b.*\bminutes\b"
     r"|\bfull minutes\b.*\bbeneficiary\b"
     r"|\bminutes that (?:had )?passed since this customer last added\b",
     "counterparty.mins_since_beneficiary_add"),
    (r"\bthe event type\b|\bwhat type of event\b", "event.type"),
]


def resolve_subject(text: str) -> str | None:
    if not text:
        return None
    lower = text.lower().strip(" ,;.")
    # Features first: their descriptions are much longer.
    feature = resolve_feature(lower)
    if feature:
        return feature
    # A value request, not "minutes since": explicit event fields.
    if re.search(r"\bhow (?:the )?password was reset\b|\breset method\b"
                 r"|\bmethod of the (?:earlier |latest |most recent |last |previous )*"
                 r"password reset\b"
                 r"|\b(?:earlier |latest |most recent |last |previous )?"
                 r"password reset method\b", lower):
        if re.search(r"\b(?:earlier|latest|most recent|last|previous)\b", lower):
            return "f.last_reset_method"
        return "event.method"
    if re.search(r"\bmemo\b", lower):
        head = lower.split(" is ", 1)[0]
        if re.search(r"\b(?:earlier|latest|most recent|last|previous|prior)\b", head):
            return ("f.last_out_memo"
                    if re.search(r"\bcash-?out\b|\boutgoing payment\b", head)
                    else "f.last_memo")
    if re.search(r"\bbeneficiary'?s? account\b|\baccount saved as a (?:beneficiary|payee)\b",
                 lower):
        return "event.beneficiary.account_id"
    if re.search(r"\bbeneficiary'?s? bank\b|\bsaved payee'?s? bank\b", lower):
        return "event.beneficiary.bank"
    if re.search(r"\bbeneficiary'?s? name\b|\bsaved payee'?s? name\b", lower):
        return "event.beneficiary.name"
    if re.search(r"\bnew device id\b|\bdevice after the change\b", lower):
        if re.search(r"\b(?:latest|most recent|last|previous)\b"
                     r"|\bof the same customer\b", lower):
            return "f.new_device"
        return "event.new_device_id"
    if re.search(r"\bold device id\b|\bdevice before the change\b", lower):
        return "event.old_device_id"
    named = _named_feature_subject(lower)
    if named and not re.search(r"\b(?:number of|count of|how many|sum of|total|largest"
                               r"|biggest|highest)\b", lower):
        return named
    for pattern, fact in SUBJECT_PATTERNS:
        if re.search(pattern, lower):
            return fact
    return None


def _named_feature_subject(text: str) -> str | None:
    """Short references to a single feature ("the latest SIM swap")."""
    if (re.search(r"\bbeneficiar", text)
            and re.search(r"\b(?:minutes?|time)\s+(?:since|that)\b|\bhow long\b"
                          r"|\bhow many minutes\b|\blast added\b|\badded\b.*\b(?:ago|minutes)\b",
                          text)):
        return "counterparty.mins_since_beneficiary_add"
    if re.search(r"\bsim swap\b|\bsim was swapped\b|\bcard was (?:swapped|replaced)\b", text):
        return "f.mins_since_sim_swap"
    if re.search(r"\bdevice change\b|\bmoved .* to a (?:new|different) device\b", text):
        return "f.mins_since_device_change"
    if re.search(r"\bpassword reset\b|\bpassword was reset\b|\breset the password\b", text):
        return "f.mins_since_reset"
    if re.search(r"\bfailed login\b|\blogin failed\b|\bfailed to log in\b", text):
        return "f.mins_since_fail"
    if re.search(r"\bsuccessful login\b|\blogin succeeded\b|\blogged in successfully\b", text):
        return "f.mins_since_login"
    if re.search(r"\b(?:latest|most recent|last)\b.*\b(?:outgoing payment|outgoing transfer"
                 r"|cash-?out|card payment|bill payment|transfer)\b", text):
        return "f.mins_since_out"
    return None


# ---------------------------------------------------------------------------
# Feature description  ->  f.* keyword
# ---------------------------------------------------------------------------

FAILED_FEATURES = {"f.failed_25m", "f.failed_logins_20m", "f.failed_logins_30m",
                   "f.failed_logins_45m", "f.failed_logins_60m", "f.dev_fail_30m",
                   "f.mins_since_fail"}
SUCCESS_FEATURES = {"f.mins_since_login"}
BIG_FEATURES = {"f.dev_big_60m"}
SMALL_FEATURES = {"f.small_card_10m"}
NEW_PAYEE_FEATURES = {"f.out_new_sum_90m"}


def _detect_kinds(text: str) -> set[str]:
    kinds: set[str] = set()
    if re.search(r"\boutgoing payments?\b", text):
        return {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
    if re.search(r"\btransfers?\b", text):
        kinds.add("TRANSFER")
    if re.search(r"\bmfs cash-?outs?\b|\bcash-?outs?\b|\bcash out\b", text):
        kinds.add("MFS_CASHOUT")
    if re.search(r"\bcard (?:payments?|transactions?|txns?)\b", text):
        kinds.add("CARD_TXN")
    if re.search(r"\bbill (?:payments?|pays?|pay)\b", text):
        kinds.add("BILL_PAY")
    if re.search(r"\blogins?\b", text):
        kinds.add("LOGIN")
    if re.search(r"\bdevice changes?\b", text):
        kinds.add("DEVICE_CHANGE")
    if re.search(r"\bsim swaps?\b|\bsim (?:was|card was) (?:swapped|replaced)\b", text):
        kinds.add("SIM_SWAP")
    if re.search(r"\bpassword resets?\b", text):
        kinds.add("PASSWORD_RESET")
    if re.search(r"\bbeneficiar(?:y|ies) (?:adds?|added)\b|\badded .* as a beneficiary\b",
                 text):
        kinds.add("BENEFICIARY_ADD")
    return kinds


def _detect_key(text: str, kinds: set[str]) -> str | None:
    if kinds == {"DEVICE_CHANGE"}:
        return "customer.id"
    if re.search(r"\bpayee(?:'?s)? account\b|\bsame payee\b|\bthat payee\b"
                 r"|\bthe payee\b", text):
        return "counterparty.account_id"
    if re.search(r"\bsame card\b|\bof the card\b|\bcard id\b", text):
        return "card_id"
    if re.search(r"\bsame device\b|\bof the device\b", text):
        return "device_id"
    if re.search(r"\bsame account\b|\bof the account\b|\bfrom the account\b"
                 r"|\baccount id\b|\bthe account'?s\b|\bcustomer'?s? account\b", text):
        return "account_id"
    if re.search(r"\bsame customer\b|\bof the customer\b|\bcustomer id\b"
                 r"|\bthe customer'?s\b", text):
        return "customer.id"
    if re.search(r"\bdevice id\b", text):
        return "device_id"
    if kinds == {"LOGIN"} or kinds == {"DEVICE_CHANGE"} or kinds == {"SIM_SWAP"} \
            or kinds == {"PASSWORD_RESET"} or kinds == {"BENEFICIARY_ADD"}:
        return "customer.id"
    if "CARD_TXN" in kinds and len(kinds) == 1:
        return "card_id"
    if kinds == {"TRANSFER", "MFS_CASHOUT"}:
        return "device_id"
    return "account_id"


def _detect_agg(text: str) -> str:
    if re.search(r"\bdifferent values\b|\bdistinct\b|\bhow many different\b"
                 r"|\bnumber of different\b", text):
        return "distinct"
    if re.search(r"\bminutes since\b|\btime since\b|\bhow many minutes\b|\bfull minutes\b", text):
        return "mins_since"
    if re.search(r"\bmemo of the (?:latest|most recent)\b|\bmethod of the (?:latest|most recent)\b"
                 r"|\bnew device id of the (?:latest|most recent)\b"
                 r"|\b(?:latest|most recent)\b.*\b(?:memo|method|device)\b",
                 text):
        return "latest_value"
    if re.search(r"\bsum of\b|\btotal (?:amount|value)?\b|\bcombined\b|\badded up\b", text):
        return "sum"
    if re.search(r"\blargest\b|\bbiggest\b|\bhighest\b|\bmaximum\b", text):
        return "max"
    return "count"


def _detect_include_current(text: str) -> bool:
    return bool(re.search(
        r"including (?:this|the current)(?: (?:event|one))?"
        r"|up to and including"
        r"|counting (?:this|the current)(?: (?:event|one))?(?: too| as well)?"
        r"|(?:this|the current)(?: (?:event|one))? (?:also )?counts"
        r"|also counts|counts this (?:event|one)"
        r"|current event also counts|including the current event", text))


def _detect_filter(text: str) -> str:
    if re.search(r"\bnever paid\b|\bfirst seen (?:is )?(?:missing|null)"
                 r"|\bno first seen\b|\bnot paid before\b", text):
        return "newpayee"
    if re.search(r"\bfailed\b|\bunsuccessful\b|\bnot successful\b|\bfailure\b"
                 r"|\bsuccess (?:equals|is) false\b", text):
        return "failed"
    if re.search(r"\bsuccessful\b|\bsucceeded\b|\bsuccess is true\b"
                 r"|\bsuccess (?:equals|is) true\b", text):
        return "success"
    if re.search(r"\bat least 10000\b|\b10000 or more\b|\bno less than 10000\b"
                 r"|\b10000 minimum\b", text):
        return "big"
    if re.search(r"\bat most 100\b|\b100 or less\b|\bno more than 100\b"
                 r"|\bup to 100\b|\b100 maximum\b", text):
        return "small"
    return "none"


def _feature_window(text: str) -> int | None:
    m = re.search(r"(\d+)\s*minutes?\b", text)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+)\s*hours?\b", text)
    if m:
        return int(m.group(1)) * 60
    return None


def resolve_feature(text: str) -> str | None:
    text = text.lower()
    if not re.search(r"\b(?:number of|count of|sum of|total|combined|added up|largest"
                     r"|biggest|highest|different values|minutes since|time since"
                     r"|memo of the (?:latest|most recent)"
                     r"|method of the (?:latest|most recent)"
                     r"|new device id of the (?:latest|most recent)"
                     r"|how many)\b", text):
        return None

    kinds = _detect_kinds(text)
    if not kinds:
        return None
    window = _feature_window(text)
    agg = _detect_agg(text)
    key = _detect_key(text, kinds)
    include = _detect_include_current(text)
    filt = _detect_filter(text)

    if agg in ("mins_since", "latest_value"):
        window = None

    candidates = []
    for name, feature in FEATURES.items():
        if feature.kinds != kinds:
            continue
        if feature.key != key:
            continue
        if feature.agg != agg:
            continue
        if feature.window_min != window:
            continue
        if feature.include_current != include:
            continue
        candidates.append(name)

    filtered = []
    for name in candidates:
        f = FEATURES[name]
        is_failed = name in FAILED_FEATURES
        is_success = name in SUCCESS_FEATURES
        is_big = name in BIG_FEATURES
        is_small = name in SMALL_FEATURES
        is_newpayee = name in NEW_PAYEE_FEATURES
        if filt == "failed" and not is_failed:
            continue
        if filt == "success" and not is_success:
            continue
        if filt == "big" and not is_big:
            continue
        if filt == "small" and not is_small:
            continue
        if filt == "newpayee" and not is_newpayee:
            continue
        if filt == "none" and (is_failed or is_success or is_big or is_small or is_newpayee):
            continue
        filtered.append(name)

    if len(filtered) == 1:
        return filtered[0]

    # A single candidate that differs only on the include-current flag.
    loose = []
    for name, feature in FEATURES.items():
        if (feature.kinds == kinds and feature.key == key and feature.agg == agg
                and feature.window_min == window):
            loose.append(name)
    if len(loose) == 1:
        return loose[0]

    # A described family with a window the table does not define reads as a
    # missing fact; ARCHITECTURE 9.5 suggests the f.unknown_window_{W}m name.
    if window is not None:
        family = [f for f in FEATURES.values()
                  if f.kinds == kinds and f.key == key
                  and f.window_min is not None]
        if not family or all(f.window_min != window for f in family):
            return f"f.unknown_window_{window}m"
    return None


# ---------------------------------------------------------------------------
# Spoken feature forms ("the account has already sent 1 or more ...")
# ---------------------------------------------------------------------------

def _out_count_name(window: int) -> str | None:
    if window == 60:
        return "f.out_cnt_60m"
    return f"f.out_count_{window}m"


def _failed_name(window: int) -> str | None:
    if window == 25:
        return "f.failed_25m"
    return f"f.failed_logins_{window}m"


def _feature_special(text: str) -> dict | None:
    lower = text.lower()

    # "it has been 30 minutes or less since ..." / "20 minutes have passed since ..."
    m = re.search(r"it has been\s+(\d+)\s+minutes?\s+(or\s+(?:less|fewer)|or\s+more|at\s+least|at\s+most"
                  r"|more than|less than)?\s*since\s+(.+)", lower)
    if m:
        amount = int(m.group(1))
        marker = (m.group(2) or "").strip()
        name = _mins_since_name(lower)
        if name:
            op = "lte" if ("less" in marker or "fewer" in marker or "most" in marker) else \
                 "lt" if "less than" in marker else \
                 "gte" if ("more" in marker or "least" in marker) else "eq"
            return {"fact": name, "op": op, "value": amount}
    m = re.search(r"(\d+)\s+minutes?\s+(or\s+(?:less|fewer|more)|at\s+least|at\s+most)"
                  r"\s+(?:have\s+|had\s+)?passed since\s+(.+)", lower)
    if m:
        amount = int(m.group(1))
        marker = m.group(2)
        name = _mins_since_name(lower)
        if name:
            op = "lte" if ("less" in marker or "fewer" in marker or "most" in marker) else "gte"
            return {"fact": name, "op": op, "value": amount}
    m = re.search(r"(?:the\s+)?time since\s+(.+?)\s+is\s+(\d+)\s+minutes?\s+or\s+(less|fewer)",
                  lower)
    if m:
        name = _mins_since_name(lower)
        if name:
            return {"fact": name, "op": "lte", "value": int(m.group(2))}

    # failed logins: "... has failed to log in 2 or more times in the last 45 minutes"
    m = re.search(r"(?:has\s+|had\s+)?failed to log in\s+(\d+)\s+(?:or more times|times or more)"
                  r"(?:\s*,?\s*(?:in|within|during) (?:the )?(?:last\s+)?(\d+)\s*minutes?"
                  r"\s*before (?:this|the current) (?:event|one))?", lower)
    if m and m.group(2):
        count = int(m.group(1))
        window = int(m.group(2))
        name = _failed_name(window)
        if name in FEATURES:
            return {"fact": name, "op": "gte", "value": count}

    # outgoing payment count: "already sent 1 or more outgoing payments ... in W minutes"
    m = re.search(r"(?:already\s+)?(?:sent|made|done|completed)\s+(\d+)\s+"
                  r"(?:or more\s+)?outgoing payments?", lower)
    if m:
        count = int(m.group(1))
        window = _feature_window(lower)
        name = _out_count_name(window) if window is not None else None
        if name in FEATURES:
            return {"fact": name, "op": "gte", "value": count}

    # "at least N outgoing payments ... in W minutes"
    m = re.search(r"at least\s+(\d+)\s+outgoing payments?", lower)
    if m:
        count = int(m.group(1))
        window = _feature_window(lower)
        name = _out_count_name(window) if window is not None else None
        if name in FEATURES:
            return {"fact": name, "op": "gte", "value": count}

    # The desk sometimes drops "outgoing" but still lists all four kinds.
    if (re.search(r"\btransfers?\b", lower)
            and re.search(r"cash-?outs?", lower)
            and re.search(r"\bcard payments?\b", lower)
            and re.search(r"\bbill payments?\b", lower)):
        m = re.search(r"(?:sent|made|done|completed)\s+(\d+)\s+(?:or more\s+)?payments?",
                      lower)
        if m:
            count = int(m.group(1))
            window = _feature_window(lower)
            name = _out_count_name(window) if window is not None else None
            if name in FEATURES:
                return {"fact": name, "op": "gte", "value": count}
        m = re.search(r"at least\s+(\d+)\s+payments?", lower)
        if m:
            count = int(m.group(1))
            window = _feature_window(lower)
            name = _out_count_name(window) if window is not None else None
            if name in FEATURES:
                return {"fact": name, "op": "gte", "value": count}

    # "latest X was N minutes ago or less"
    m = re.search(r"(\d+)\s*minutes?\s+ago or (?:less|fewer)", lower)
    if m:
        minutes = int(m.group(1))
        name = _mins_since_name(lower)
        if name:
            return {"fact": name, "op": "lte", "value": minutes}

    # "N minutes have passed since ..."
    m = re.search(r"(\d+)\s+minutes? (?:have |had )?passed since", lower)
    if m:
        minutes = int(m.group(1))
        name = _mins_since_name(lower)
        if name:
            return {"fact": name, "op": "gte", "value": minutes}

    return None


def _mins_since_name(text: str) -> str | None:
    if re.search(r"\bbeneficiar", text):
        return "counterparty.mins_since_beneficiary_add"
    if re.search(r"\bsim (?:swap|was swapped|card was replaced|card was swapped)\b"
                 r"|\bsim swap\b", text):
        return "f.mins_since_sim_swap"
    if re.search(r"\bdevice change\b|\bmoved .* to a new device\b", text):
        return "f.mins_since_device_change"
    if re.search(r"\bpassword reset\b|\bpassword was reset\b", text):
        return "f.mins_since_reset"
    if re.search(r"\bfailed login\b|\blogin failed\b|\bfailed to log in\b", text):
        return "f.mins_since_fail"
    if re.search(r"\bsuccessful login\b|\blogin succeeded\b|\blogged in successfully\b", text):
        return "f.mins_since_login"
    if re.search(r"\boutgoing payment\b|\boutgoing transfer\b|\bcash-?out\b"
                 r"|\bcard payment\b|\bbill payment\b|\btransfer\b", text):
        return "f.mins_since_out"
    return None


# ---------------------------------------------------------------------------
# Boolean / enum phrasings
# ---------------------------------------------------------------------------

def _boolean_atom(text: str) -> dict | None:
    lower = text.lower()

    def leaf(fact: str, value) -> dict:
        return {"fact": fact, "op": "eq", "value": value}

    # "the merchant sells GROCERY" names the category, not the merchant id.
    m = re.match(r"^(?:the |what the )?merchant sells (?:an? |the )?(.+)$", text,
                 re.IGNORECASE)
    if m:
        value = m.group(1).strip()
        if value.startswith('"') and value.endswith('"') and len(value) >= 2:
            value = value[1:-1]
        return leaf("event.merchant.category", value)

    # "the transfer is internal" / "an internal transfer".
    if re.search(r"\b(?:internal|same-bank) (?:transfer|rail)\b"
                 r"|\btransfer (?:is|was) (?:an? )?internal\b"
                 r"|\brail (?:is|was) internal\b", lower):
        return leaf("event.rail", "INTERNAL")

    m = re.search(r"\b(?:transfer|payment) (?:went|goes|was sent|is sent) "
                  r"(?:over|by|on|via) (NPSB|BEFTN|RTGS|INTERNAL)\b", text, re.IGNORECASE)
    if m:
        return leaf("event.rail", m.group(1).upper())

    def value_of(group: str) -> str:
        value = group.strip()
        if value.startswith('"') and value.endswith('"') and len(value) >= 2:
            value = value[1:-1]
        return value

    m = re.match(r"^(?:the )?bill (?:is|was) for (.+)$", text, re.IGNORECASE)
    if m:
        return leaf("event.biller_category", value_of(m.group(1)))
    m = re.match(r"^(?:the )?salary (?:came|comes|was paid) from (.+)$", text,
                 re.IGNORECASE)
    if m:
        return leaf("event.source", value_of(m.group(1)))
    m = re.match(r"^(?:the )?remittance (?:came|comes) from (.+)$", text,
                 re.IGNORECASE)
    if m:
        return leaf("event.source_country", value_of(m.group(1)))
    m = re.match(r"^(?:the )?password was reset (?:by|using|with) (.+)$", text,
                 re.IGNORECASE)
    if m:
        return leaf("event.method", value_of(m.group(1)))

    # Existing payee first: "not a new payee" contains the words "new payee".
    if re.search(r"\bpayee (?:is|was) not new\b|\bnot a new payee\b"
                 r"|\bpayee (?:has|was) (?:been )?paid before\b|\bexisting payee\b"
                 r"|\bhas paid (?:this payee|them|this customer) before\b", lower):
        return leaf("counterparty.is_new", False)
    if re.search(r"\bnever paid (?:this payee |them |before\b|this customer )?"
                 r"|\bnever been paid\b"
                 r"|\bpayee (?:they|this customer) (?:has )?never paid\b"
                 r"|\bnot paid (?:this payee )?before\b"
                 r"|\bpays? (?:this payee |them )?for the first time\b"
                 r"|\bnew payee\b|\bpayee is new\b", lower):
        return leaf("counterparty.is_new", True)
    if re.search(r"\b(?:transfer|payment) to a payee (?:this customer|they|customer)"
                 r" (?:has )?never paid before\b", lower):
        return leaf("counterparty.is_new", True)
    if re.search(r"\bconfirmed (?:as a )?fraudster\b|\bconfirmed fraud\b"
                 r"|\bconfirmed-fraud payee\b", lower):
        return leaf("counterparty.confirmed_fraud", True)
    if re.search(r"\blogin (?:failed|was unsuccessful|did not succeed)\b"
                 r"|\bfailed login\b|\bunsuccessful login\b", lower):
        return leaf("event.success", False)
    if re.search(r"\blogin (?:succeeded|was successful)\b|\bsuccessful login\b", lower):
        return leaf("event.success", True)
    if re.search(r"\b(?:made|initiated|sent|performed) at home\b"
                 r"|\bgeo is (?:the customer'?s? )?home\b|\bat the customer'?s? home\b", lower):
        return leaf("txn.geo_is_home", True)
    if re.search(r"\bnot (?:made|initiated|sent|performed) at home\b"
                 r"|\baway from home\b|\boutside the customer'?s? home\b", lower):
        return leaf("txn.geo_is_home", False)

    # "sent by RTGS" / "sent over BEFTN"
    m = re.search(r"\b(?:sent|transferred|made) (?:by|over|on|using) "
                  r"(NPSB|BEFTN|RTGS|INTERNAL)\b", text, re.IGNORECASE)
    if m:
        return leaf("event.rail", m.group(1).upper())
    m = re.fullmatch(r"(?:sent by|over|using) (NPSB|BEFTN|RTGS|INTERNAL)",
                     text.strip(), re.IGNORECASE)
    if m:
        return leaf("event.rail", m.group(1).upper())

    # "the card was used online" / "... at a point of sale"
    if re.search(r"\bcard (?:payment )?(?:was|is)?\s*(?:made |used |paid )?"
                 r"(?:online|on the internet)\b", lower):
        return leaf("event.entry_mode", "ONLINE")
    if re.search(r"\bcard (?:payment )?.*\b(?:at (?:a )?)?(?:point of sale|pos)\b", lower):
        return leaf("event.entry_mode", "POS")
    if re.search(r"\bpayment (?:was |is )?(?:made |paid )?at (?:a )?(?:point of sale|pos)\b",
                 lower):
        return leaf("event.entry_mode", "POS")

    # customer segment / age band plain words
    m = re.search(r"\b(?:the customer is|the customer'?s? segment is|segment is"
                  r"|the customer is in)\s+(?:in )?(?:an? )?(?:the )?"
                  r"(student|salaried|business|elderly|expat famil(?:y|ies)|general)"
                  r"(?: segment|customers?)?\b", lower)
    if m:
        value = _enum_value("event.customer.segment", m.group(1))
        if value:
            return leaf("event.customer.segment", value)
    m = re.search(r"\b(student|salaried|business|elderly|expat famil(?:y|ies)|general)"
                  r"\s+(?:customers?|segment)\b", lower)
    if m:
        value = _enum_value("event.customer.segment", m.group(1))
        if value:
            return leaf("event.customer.segment", value)
    m = re.search(r"\b(?:elderly customers?|the elderly|the customer is elderly)\b", lower)
    if m:
        return leaf("event.customer.segment", "ELDERLY")
    m = re.search(r"\b(?:aged|age) 60 or (?:more|older|above)\b|\b60\s*(?:and|\+)\s*"
                  r"(?:older|over)?\b|\bthe 60\+ age band\b", lower)
    if m:
        return leaf("event.customer.age_band", "60+")
    for band, (lo, hi) in (("18-25", ("18", "25")), ("26-35", ("26", "35")),
                           ("36-45", ("36", "45")), ("46-59", ("46", "59"))):
        if re.search(rf"\baged (?:between )?{lo} (?:and|to) {hi}\b"
                     rf"|\bthe {band} age band\b", lower):
            return leaf("event.customer.age_band", band)

    # event type
    types = {
        "transfer": "TRANSFER", "mfs cash-out": "MFS_CASHOUT",
        "mfs cashout": "MFS_CASHOUT", "card payment": "CARD_TXN",
        "bill payment": "BILL_PAY", "login": "LOGIN",
        "sim swap": "SIM_SWAP", "device change": "DEVICE_CHANGE",
        "password reset": "PASSWORD_RESET", "beneficiary add": "BENEFICIARY_ADD",
    }
    m = re.search(r"\b(?:it'?s|it is|this is|the event is) (?:an? )?"
                  r"(transfer|mfs cash-?out|card payment|bill payment|login|sim swap"
                  r"|device change|password reset|beneficiary add)\b", lower)
    if m:
        return leaf("event.type", types[m.group(1)])
    return None
