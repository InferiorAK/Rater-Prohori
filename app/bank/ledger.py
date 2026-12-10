"""Balances, holds, freezes and per-hour hold capacity."""
from __future__ import annotations

from datetime import datetime

from ..session.models import Hold, Session
from ..timeutil import dhaka_date, dhaka_hour


def available(session: Session, account_id: str) -> int:
    return session.balances.get(account_id, 0)


def internal_receiver(event: dict) -> str | None:
    if event.get("rail") != "INTERNAL":
        return None
    cp = event.get("counterparty") or {}
    receiver = cp.get("account_id")
    return receiver if isinstance(receiver, str) else None


def credit(session: Session, account_id: str, amount: int) -> None:
    session.balances[account_id] = session.balances.get(account_id, 0) + amount


def debit(session: Session, account_id: str, amount: int) -> None:
    session.balances[account_id] = session.balances.get(account_id, 0) - amount


def capacity_key(ts: datetime) -> tuple[str, int]:
    return (dhaka_date(ts).isoformat(), dhaka_hour(ts))


def capacity_used(session: Session, ts: datetime) -> int:
    return session.hold_used.get(capacity_key(ts), 0)


def consume_capacity(session: Session, ts: datetime) -> None:
    key = capacity_key(ts)
    session.hold_used[key] = session.hold_used.get(key, 0) + 1


def open_hold(session: Session, seq: int, account_id: str, amount: int,
              receiver: str | None, ts: datetime) -> None:
    session.holds[seq] = Hold(seq=seq, account_id=account_id, amount=amount,
                              internal_receiver=receiver, account=account_id)
    consume_capacity(session, ts)
