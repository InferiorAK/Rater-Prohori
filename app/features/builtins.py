"""Built-in facts (Rule Language section 1.5)."""
from __future__ import annotations

from datetime import datetime

from ..timeutil import dhaka_date, dhaka_hour, whole_minutes_between
from ..session.models import HistoryEvent, Session
from .compute import MISSING, get_path, is_money_out


def compute_builtin(name: str, event: dict, kind: str, ts: datetime,
                    session: Session, balance_before: int):
    if name == "account.balance":
        return balance_before if is_money_out(kind) else None

    if name == "txn.hour":
        return dhaka_hour(ts) if is_money_out(kind) else None

    if name == "txn.geo_is_home":
        if not is_money_out(kind):
            return None
        geo = event.get("geo")
        customer = event.get("customer") or {}
        home = customer.get("home_geo")
        if geo is None or home is None:
            return None
        return geo == home

    if name == "txn.amount_pct_of_monthly_avg":
        if not is_money_out(kind):
            return None
        amount = event.get("amount")
        customer = event.get("customer") or {}
        avg = customer.get("avg_monthly_out")
        if not isinstance(amount, int) or isinstance(amount, bool) or not isinstance(avg, int):
            return None
        return amount * 100 // max(1, avg)

    if name.startswith("counterparty."):
        if kind != "TRANSFER":
            return None
        cp = event.get("counterparty")
        if not isinstance(cp, dict):
            return None
        payee = cp.get("account_id")
        if name == "counterparty.is_new":
            return cp.get("first_seen") is None
        if name == "counterparty.confirmed_fraud":
            if payee is None:
                return None
            return payee in session.fraud_payees
        if name == "counterparty.first_seen_days":
            first_seen = cp.get("first_seen")
            if first_seen is None:
                return None
            from ..timeutil import parse_date
            day = parse_date(first_seen)
            if day is None:
                return None
            return (dhaka_date(ts) - day).days
        if name == "counterparty.mins_since_beneficiary_add":
            customer = event.get("customer") or {}
            customer_id = customer.get("id")
            if payee is None or customer_id is None:
                return None
            latest: HistoryEvent | None = None
            for h in session.history:
                if h.kind != "BENEFICIARY_ADD":
                    continue
                hc = h.event.get("customer") or {}
                ben = h.event.get("beneficiary") or {}
                if hc.get("id") == customer_id and ben.get("account_id") == payee:
                    if latest is None or h.ts > latest.ts:
                        latest = h
            if latest is None:
                return None
            return whole_minutes_between(latest.ts, ts)
    return None
