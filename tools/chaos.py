#!/usr/bin/env python3
"""Randomized reordering, duplication and isolation stress test.

Every event of two sessions is submitted in random order, some events are
submitted twice at the same moment (sometimes with a different ``received_at``,
which must not change their identity), and afterwards every event is replayed
to check idempotency.  The final balance must equal the ledger.

Usage:
    python tools/chaos.py             # seeds 1..5
    python tools/chaos.py --seeds 7 8 --events 60 --gap 200
"""
from __future__ import annotations

import argparse
import asyncio
import random
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.main import app  # noqa: E402

NIGHT_START = "2026-12-10T22:00:00+06:00"
NIGHT_END = "2026-12-11T04:00:00+06:00"


def customer(cid: str) -> dict:
    return {
        "id": cid, "segment": "SALARIED", "age_band": "26-35",
        "account_age_days": 300, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": "Dhaka",
    }


def session_start(sid: str, balance: int, gap: int) -> dict:
    return {
        "session_id": sid, "seq": 1, "type": "SESSION_START",
        "ts": NIGHT_START, "received_at": NIGHT_START,
        "config": {
            "night_start": NIGHT_START, "night_end": NIGHT_END,
            "hold_capacity_per_hour": 100, "gap_timeout_ms": gap,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": balance},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 0},
            ],
            "rules": {
                "version": "chaos",
                "default": {"decision": "APPROVE", "reason": "NONE",
                            "freeze": False},
                "rules": [],
            },
        },
    }


def transfer(sid: str, seq: int, amount: int, minute: int) -> dict:
    ts = f"2026-12-10T22:{minute:02d}:00+06:00"
    return {
        "session_id": sid, "seq": seq, "type": "TRANSFER", "ts": ts,
        "received_at": ts, "customer": customer("C-1"),
        "account_id": "A-1", "amount": amount, "rail": "INTERNAL",
        "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {
            "account_id": "A-2", "bank": "Byte City", "name": "Payee",
            "first_seen": None,
        },
    }


def salary(sid: str, seq: int, amount: int) -> dict:
    ts = "2026-12-10T23:30:00+06:00"
    return {
        "session_id": sid, "seq": seq, "type": "SALARY_CREDIT", "ts": ts,
        "received_at": ts, "customer": customer("C-1"),
        "account_id": "A-1", "amount": amount, "source": "Employer",
    }


class Failure(AssertionError):
    pass


async def decide(client: httpx.AsyncClient, event: dict) -> tuple[int, dict]:
    response = await client.post("/decide", json=event, timeout=15.0)
    try:
        body = response.json()
    except Exception:
        body = {"raw": response.text}
    return response.status_code, body


def key(status: int, body: dict) -> str:
    return f"{status} {sorted(body.items())!r}"


async def run_seed(seed: int, count: int, gap: int) -> None:
    rng = random.Random(seed)
    sid_a = f"S-chaos-{seed}-a"
    sid_b = f"S-chaos-{seed}-b"
    start_a = session_start(sid_a, 100_000, gap)
    start_b = session_start(sid_b, 50_000, gap)

    events_a = [transfer(sid_a, seq, rng.choice([1000, 2500, 4000, 7000]),
                         (seq * 3) % 60)
                for seq in range(2, count + 2)]
    events_b = [transfer(sid_b, seq, rng.choice([1000, 3000, 5000]),
                         (seq * 7) % 60)
                for seq in range(2, count + 2)]
    amounts = {sid_a: {e["seq"]: e["amount"] for e in events_a},
               sid_b: {e["seq"]: e["amount"] for e in events_b}}

    async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://chaos") as client:
        assert (await decide(client, start_a))[0] == 200
        assert (await decide(client, start_b))[0] == 200

        batch: list[dict] = []
        for event in events_a + events_b:
            batch.append(event)
            if rng.random() < 0.35:
                duplicate = dict(event)
                # received_at is explicitly ignored by payload identity.
                duplicate["received_at"] = event["ts"].replace(":00+", ":01+")
                batch.append(duplicate)
        rng.shuffle(batch)

        results = await asyncio.gather(*(decide(client, e) for e in batch))

        first: dict[tuple[str, int], tuple[int, dict]] = {}
        for event, result in zip(batch, results):
            status, body = result
            if status not in (200, 409):
                raise Failure(f"{sid_a}/{sid_b}: unexpected {status} {body} "
                              f"for seq {event['seq']}")
            slot = (event["session_id"], event["seq"])
            if slot in first and key(*first[slot]) != key(status, body):
                raise Failure(f"duplicate seq {slot} got two answers: "
                              f"{first[slot]} vs {(status, body)}")
            first.setdefault(slot, result)

        # After the night settles, every event replays with the same answer.
        for event in events_a + events_b:
            slot = (event["session_id"], event["seq"])
            if slot not in first:
                continue
            replay = await decide(client, event)
            if key(*replay) != key(*first[slot]):
                raise Failure(f"replay of {slot} changed answer: "
                              f"{first[slot]} vs {replay}")

        # Ledger check: final balance is only moved by approved money out.
        for sid, start_balance, events in (
                (sid_a, 100_000, events_a), (sid_b, 50_000, events_b)):
            spent = sum(
                amounts[sid][seq]
                for seq in amounts[sid]
                if (sid, seq) in first
                and first[(sid, seq)][0] == 200
                and first[(sid, seq)][1].get("decision") == "APPROVE"
            )
            credit = salary(sid, count + 2, 12345)
            status, body = await decide(client, credit)
            expected = start_balance - spent + 12345
            if status != 200 or body.get("balance_after") != expected:
                raise Failure(f"{sid}: balance_after {body.get('balance_after')} "
                              f"!= expected {expected} (spent {spent})")
            if expected < 0:
                raise Failure(f"{sid}: overspent")

    print(f"seed {seed}: {count} events x2 sessions, {len(batch)} submissions, "
          f"gap {gap} ms -> ok")


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    parser.add_argument("--events", type=int, default=40)
    parser.add_argument("--gap", type=int, default=300)
    args = parser.parse_args()

    try:
        for seed in args.seeds:
            await run_seed(seed, args.events, args.gap)
    except Failure as exc:
        print(f"CHAOS FAILURE: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
