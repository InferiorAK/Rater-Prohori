"""ANALYST_VERDICT handling (Problem Statement 10.4)."""
from __future__ import annotations

from ..session.models import Session


def apply_verdict(session: Session, event: dict) -> None:
    ref_seq = event.get("ref_seq")
    verdict = event.get("verdict")
    if not isinstance(ref_seq, int) or verdict not in ("FRAUD", "LEGIT"):
        return

    referenced = session.event_by_seq.get(ref_seq)

    # A FRAUD verdict on a processed TRANSFER marks its payee, whatever we decided.
    if verdict == "FRAUD" and referenced is not None and referenced.kind == "TRANSFER":
        cp = referenced.event.get("counterparty") or {}
        payee = cp.get("account_id")
        if isinstance(payee, str):
            session.fraud_payees.add(payee)

    hold = session.holds.get(ref_seq)
    if hold is None or hold.resolved:
        return

    if verdict == "FRAUD":
        # Release the reserved amount back to the sender.
        session.balances[hold.account_id] = session.balances.get(hold.account_id, 0) + hold.amount
    else:  # LEGIT: the reservation becomes a final debit; INTERNAL credits the receiver.
        receiver = hold.internal_receiver
        if receiver is not None:
            session.balances[receiver] = session.balances.get(receiver, 0) + hold.amount
    hold.resolved = True
