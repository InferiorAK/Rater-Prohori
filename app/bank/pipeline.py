"""The decision pipeline for money events (Problem Statement 10.2)."""
from __future__ import annotations

from datetime import datetime

from ..response import build_fact_provider, explain, money_response
from ..rules.engine import evaluate
from ..session.models import Session
from . import ledger


MONEY_IN_TYPES = {"SALARY_CREDIT", "REMITTANCE_IN"}


def process_money(session: Session, event: dict, kind: str, ts: datetime) -> dict:
    account_id = event["account_id"]
    amount = event["amount"]

    # 1. Money coming in: credit even a frozen account, no rules.
    if kind in MONEY_IN_TYPES:
        ledger.credit(session, account_id, amount)
        return money_response(
            "APPROVE", ["NONE"], [], [], ledger.available(session, account_id),
            explanation=explain("APPROVE", ["NONE"], [], {}, "NONE"),
        )

    # 2. Frozen account.
    if account_id in session.frozen:
        return money_response(
            "DECLINE", ["ACCOUNT_FROZEN"], [], [],
            ledger.available(session, account_id),
            explanation=explain("DECLINE", ["ACCOUNT_FROZEN"], [], {}, "ACCOUNT_FROZEN"),
        )

    # 3. Funds.
    balance_before = ledger.available(session, account_id)
    if balance_before < amount:
        return money_response(
            "DECLINE", ["INSUFFICIENT_FUNDS"], [], [],
            ledger.available(session, account_id),
            explanation=explain("DECLINE", ["INSUFFICIENT_FUNDS"], [], {},
                                "INSUFFICIENT_FUNDS"),
        )

    # 4. Rule engine.
    get_fact, referenced_values = build_fact_provider(
        session, event, kind, ts, balance_before)
    result = evaluate(session.ruleset, get_fact)
    decision = result.decision
    reasons = list(result.reasons)
    matched = list(result.matched_rules)
    actions: list[dict] = []

    # 5. Hold capacity.
    if decision == "HOLD":
        used = ledger.capacity_used(session, ts)
        if used >= session.config.hold_capacity_per_hour:
            decision = "APPROVE"
            reasons = ["HOLD_CAPACITY_EXCEEDED"]

    # 6. Freeze.
    if decision == "DECLINE" and result.freeze:
        actions = [{"type": "FREEZE", "account_id": account_id}]
        session.frozen.add(account_id)

    # 7. Apply the money effect.
    receiver = ledger.internal_receiver(event)
    if decision == "APPROVE":
        ledger.debit(session, account_id, amount)
        if receiver is not None:
            ledger.credit(session, receiver, amount)
    elif decision == "HOLD":
        ledger.debit(session, account_id, amount)
        ledger.open_hold(session, event["seq"], account_id, amount, receiver, ts)

    facts = referenced_values(session.ruleset)
    balance_after = ledger.available(session, account_id)
    return money_response(
        decision, reasons, matched, actions, balance_after, facts=facts,
        explanation=explain(decision, reasons, matched, facts),
    )
