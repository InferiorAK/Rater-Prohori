"""Hand-written request validation with the exact contract error codes.

FastAPI's automatic validation is never used: the contract only allows
400 MALFORMED_JSON / MISSING_FIELD / INVALID_FIELD / UNKNOWN_TYPE /
UNKNOWN_SESSION / UNKNOWN_ACCOUNT, plus 409 and the special 422.
"""
from __future__ import annotations

import json

from .errors import (
    invalid_field,
    malformed_json,
    missing_field,
    unknown_account,
    unknown_type,
)
from .timeutil import parse_date, parse_ts

EVENT_TYPES = {
    "ANALYST_VERDICT",
    "BENEFICIARY_ADD",
    "BILL_PAY",
    "CARD_TXN",
    "DEVICE_CHANGE",
    "LOGIN",
    "MFS_CASHOUT",
    "PASSWORD_RESET",
    "REMITTANCE_IN",
    "RULES_UPDATE",
    "SALARY_CREDIT",
    "SESSION_END",
    "SESSION_START",
    "SIM_SWAP",
    "TRANSFER",
}

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_EVENTS = MONEY_IN | MONEY_OUT

RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
VERDICTS = {"FRAUD", "LEGIT"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
           "CARD_TESTING", "DORMANT_REACTIVATION", "NONE"}


def parse_body(raw: bytes) -> dict:
    try:
        obj = json.loads(raw)
    except Exception:
        raise malformed_json()
    if not isinstance(obj, dict):
        raise malformed_json()
    return obj


def is_int(value: object) -> bool:
    """True for a JSON integer; booleans are explicitly excluded."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_str(value: object) -> bool:
    return isinstance(value, str)


def _req(obj: dict, key: str):
    if key not in obj or obj[key] is None:
        raise missing_field()
    return obj[key]


def _req_str(obj: dict, key: str) -> str:
    value = _req(obj, key)
    if not isinstance(value, str):
        raise invalid_field()
    return value


def _req_int(obj: dict, key: str) -> int:
    value = _req(obj, key)
    if not is_int(value):
        raise invalid_field()
    return value


def _req_bool(obj: dict, key: str) -> bool:
    value = _req(obj, key)
    if not isinstance(value, bool):
        raise invalid_field()
    return value


def _enum(obj: dict, key: str, allowed: set[str]) -> str:
    value = _req_str(obj, key)
    if value not in allowed:
        raise invalid_field()
    return value


def _opt_str_null(obj: dict, key: str) -> None:
    if key in obj and obj[key] is not None and not isinstance(obj[key], str):
        raise invalid_field()


def _timestamp(obj: dict, key: str) -> None:
    value = _req(obj, key)
    if parse_ts(value) is None:
        raise invalid_field()


def _block(obj: dict, key: str) -> dict:
    value = _req(obj, key)
    if not isinstance(value, dict):
        raise invalid_field()
    return value


def _customer(obj: dict) -> None:
    c = _block(obj, "customer")
    _req_str(c, "id")
    _enum(c, "segment", SEGMENTS)
    _enum(c, "age_band", AGE_BANDS)
    for key in ("account_age_days", "last_active_days", "avg_monthly_out"):
        value = _req_int(c, key)
        if value < 0:
            raise invalid_field()
    _req_str(c, "home_geo")


def _counterparty(obj: dict) -> None:
    c = _block(obj, "counterparty")
    _req_str(c, "account_id")
    _req_str(c, "bank")
    _req_str(c, "name")
    # The key itself is required, but its value may be null.
    if "first_seen" not in c:
        raise missing_field()
    first_seen = c["first_seen"]
    if first_seen is not None and parse_date(first_seen) is None:
        raise invalid_field()


def _merchant(obj: dict) -> None:
    m = _block(obj, "merchant")
    _req_str(m, "id")
    _req_str(m, "category")
    _req_str(m, "country")


def _beneficiary(obj: dict) -> None:
    b = _block(obj, "beneficiary")
    _req_str(b, "account_id")
    _req_str(b, "bank")
    _req_str(b, "name")


def _ruleset(rules: dict) -> None:
    if not isinstance(rules, dict):
        raise invalid_field()
    _req_str(rules, "version")
    default = _req(rules, "default")
    if not isinstance(default, dict):
        raise invalid_field()
    _enum(default, "decision", DECISIONS)
    _enum(default, "reason", REASONS)
    rule_list = _req(rules, "rules")
    if not isinstance(rule_list, list):
        raise invalid_field()
    for rule in rule_list:
        if not isinstance(rule, dict):
            raise invalid_field()
        _req_str(rule, "id")
        _req_int(rule, "priority")
        _req_bool(rule, "enabled")
        _req_str(rule, "text")


def _config(obj: dict) -> None:
    config = _block(obj, "config")
    _timestamp(config, "night_start")
    _timestamp(config, "night_end")
    start = parse_ts(config["night_start"])
    end = parse_ts(config["night_end"])
    if start is None or end is None or end <= start:
        raise invalid_field()
    cap = _req_int(config, "hold_capacity_per_hour")
    if cap < 0:
        raise invalid_field()
    gap = _req_int(config, "gap_timeout_ms")
    if gap < 0:
        raise invalid_field()
    accounts = _req(config, "accounts")
    if not isinstance(accounts, list):
        raise invalid_field()
    for account in accounts:
        if not isinstance(account, dict):
            raise invalid_field()
        _req_str(account, "account_id")
        _req_str(account, "customer_id")
        balance = _req_int(account, "balance")
        if balance < 0:
            raise invalid_field()
    _ruleset(_req(config, "rules"))


def validate_event(event: dict) -> str:
    """Validate one event; raise ApiError on the first problem. Returns its type."""
    # ---- envelope ---------------------------------------------------------
    _req_str(event, "session_id")
    seq = _req_int(event, "seq")
    if seq < 1:
        raise invalid_field()
    _timestamp(event, "ts")
    _timestamp(event, "received_at")
    if parse_ts(event["received_at"]) < parse_ts(event["ts"]):
        raise invalid_field()

    kind = _req(event, "type")
    if not isinstance(kind, str):
        raise invalid_field()
    if kind not in EVENT_TYPES:
        raise unknown_type()

    # ---- per-type fields --------------------------------------------------
    if kind == "SESSION_START":
        _config(event)
    elif kind == "RULES_UPDATE":
        _ruleset(_block(event, "rules"))
    elif kind == "SESSION_END":
        pass
    elif kind == "LOGIN":
        _customer(event)
        _req_str(event, "device_id")
        _req_str(event, "geo")
        _req_bool(event, "success")
    elif kind == "SIM_SWAP":
        _customer(event)
    elif kind == "DEVICE_CHANGE":
        _customer(event)
        _req_str(event, "old_device_id")
        _req_str(event, "new_device_id")
    elif kind == "PASSWORD_RESET":
        _customer(event)
        _req_str(event, "device_id")
        _req_str(event, "method")
    elif kind == "BENEFICIARY_ADD":
        _customer(event)
        _beneficiary(event)
    elif kind == "TRANSFER":
        _customer(event)
        _req_str(event, "account_id")
        _positive_amount(event)
        _enum(event, "rail", RAILS)
        _req_str(event, "device_id")
        _req_str(event, "geo")
        _counterparty(event)
        _opt_str_null(event, "memo")
    elif kind == "MFS_CASHOUT":
        _customer(event)
        _req_str(event, "account_id")
        _positive_amount(event)
        _req_str(event, "agent_id")
        _req_str(event, "geo")
        _opt_str_null(event, "memo")
    elif kind == "CARD_TXN":
        _customer(event)
        _req_str(event, "account_id")
        _positive_amount(event)
        _req_str(event, "card_id")
        _merchant(event)
        _enum(event, "entry_mode", ENTRY_MODES)
    elif kind == "BILL_PAY":
        _customer(event)
        _req_str(event, "account_id")
        _positive_amount(event)
        _req_str(event, "biller_category")
    elif kind == "SALARY_CREDIT":
        _customer(event)
        _req_str(event, "account_id")
        _positive_amount(event)
        _req_str(event, "source")
    elif kind == "REMITTANCE_IN":
        _customer(event)
        _req_str(event, "account_id")
        _positive_amount(event)
        _req_str(event, "source_country")
    elif kind == "ANALYST_VERDICT":
        ref = _req_int(event, "ref_seq")
        if ref < 1:
            raise invalid_field()
        _enum(event, "verdict", VERDICTS)
    return kind


def _positive_amount(event: dict) -> None:
    amount = _req_int(event, "amount")
    if amount <= 0:
        raise invalid_field()


def check_accounts(event: dict, kind: str, accounts: dict[str, int]) -> None:
    """UNKNOWN_ACCOUNT: money account_id, and INTERNAL counterparty account_id."""
    if kind in MONEY_EVENTS and event["account_id"] not in accounts:
        raise unknown_account()
    if kind == "TRANSFER" and event.get("rail") == "INTERNAL":
        cp = event.get("counterparty") or {}
        if cp.get("account_id") not in accounts:
            raise unknown_account()
