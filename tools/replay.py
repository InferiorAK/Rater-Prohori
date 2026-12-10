#!/usr/bin/env python3
"""Replay Night_Watch_Night_0.json and diff every graded field.

Usage:
    python tools/replay.py                     # in-process ASGI app
    python tools/replay.py --url https://...   # deployed service
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

GRADED = ["decision", "reason_codes", "matched_rules", "actions",
          "balance_after", "facts"]


async def _post(client, event):
    response = await client.post("/decide", json=event, timeout=10.0)
    try:
        body = response.json()
    except Exception:
        body = {"__non_json__": response.text}
    return response.status_code, body


def _diff(expected: dict, got: dict) -> list[str]:
    problems = []
    for field in GRADED:
        if field not in expected:
            continue
        if field == "facts":
            exp_facts = expected.get("facts") or {}
            got_facts = got.get("facts") or {}
            for name, value in exp_facts.items():
                if got_facts.get(name) != value:
                    problems.append(f"facts[{name}]: expected {value!r}, got {got_facts.get(name)!r}")
            extra = set(got_facts) - set(exp_facts)
            if extra:
                problems.append(f"unexpected facts: {sorted(extra)}")
        elif field == "balance_after" and got.get(field) is None:
            problems.append(f"{field}: expected {expected[field]!r}, got missing")
        elif got.get(field) != expected.get(field):
            problems.append(f"{field}: expected {expected[field]!r}, got {got.get(field)!r}")
    return problems


async def run(url: str | None) -> int:
    import httpx

    night = json.loads((ROOT / "ref" / "Night_Watch_Night_0.json").read_text())
    deliveries = night["deliveries"]
    ooo_order = None
    for wave in night.get("waves", []):
        if wave.get("kind") == "ooo":
            ooo_order = wave.get("order")

    if url:
        client = httpx.AsyncClient(base_url=url)
    else:
        from app.main import app
        transport = httpx.ASGITransport(app=app)
        client = httpx.AsyncClient(transport=transport, base_url="http://nightwatch")

    failures = 0
    total = 0
    async with client:
        index = 0
        while index < len(deliveries):
            delivery = deliveries[index]
            if delivery.get("wave") == "ooo":
                block = delivery.get("block")
                batch = []
                while index < len(deliveries) and deliveries[index].get("wave") == "ooo" \
                        and deliveries[index].get("block") == block:
                    batch.append(deliveries[index])
                    index += 1
                if ooo_order:
                    by_seq = {d["event"]["seq"]: d for d in batch}
                    batch = [by_seq[s] for s in ooo_order if s in by_seq]

                async def send(d, delay):
                    if delay:
                        await asyncio.sleep(delay)
                    return d, await _post(client, d["event"])

                results = await asyncio.gather(
                    *(send(d, 0.05 * i) for i, d in enumerate(batch)))
            else:
                d = delivery
                index += 1
                results = [(d, await _post(client, d["event"]))]

            for d, (status, body) in results:
                total += 1
                event = d["event"]
                label = f"seq {event['seq']} {event['type']}"
                if status != d["status"]:
                    failures += 1
                    print(f"FAIL {label}: status expected {d['status']}, got {status} ({body})")
                    continue
                problems = _diff(d["body"], body)
                if problems:
                    failures += 1
                    print(f"FAIL {label}:")
                    for problem in problems:
                        print(f"   - {problem}")
                    print(f"   got: {json.dumps(body, ensure_ascii=False)}")
                else:
                    print(f"ok   {label}")

    print(f"\n{total - failures}/{total} deliveries match every graded field "
          f"(facts include every value).")
    if failures:
        print(f"{failures} FAILED")
    return 0 if failures == 0 else 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=None)
    args = parser.parse_args()
    sys.exit(asyncio.run(run(args.url)))


if __name__ == "__main__":
    main()
