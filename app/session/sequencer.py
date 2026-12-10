"""Reordering, gap timers and duplicate handling (ARCHITECTURE section 7).

The supervisor is the only place that gives up on a missing seq.  It starts a
gap timer when a hole first appears at the head, keeps that same deadline while
the hole remains (new arrivals must not postpone it), and honours each parked
request's hard wait cap independently.
"""
from __future__ import annotations

import asyncio
import logging

from .. import config
from ..errors import ApiError, payload_mismatch, stale_seq
from .models import Active, Parked, Session, Stored
from .store import payload_hash

log = logging.getLogger("nightwatch.sequencer")


class Sequencer:
    def __init__(self, process):
        # process(session, event, kind) -> (status, body)
        self.process = process

    async def submit(self, session: Session, event: dict, kind: str,
                     prepare=None) -> tuple[int, dict]:
        seq = event["seq"]
        phash = payload_hash(event)

        # Duplicates of anything we already know replay the same answer.
        stored = session.stored.get(seq)
        if stored is not None:
            if stored.payload_hash == phash:
                return stored.status, stored.body
            raise payload_mismatch()

        active = session.active.get(seq)
        if active is not None:
            if active.payload_hash != phash:
                raise payload_mismatch()
            return await active.future

        parked = session.parked.get(seq)
        if parked is not None:
            if parked.payload_hash != phash:
                raise payload_mismatch()
            return await parked.future

        # A slot the night has moved past (processed or given up on).
        if seq < session.next_seq or session.ended:
            raise stale_seq()

        if prepare is not None:
            prepare(session, event, kind)

        if seq == session.next_seq:
            return await self._run_head(session, event, kind)

        loop = asyncio.get_running_loop()
        future = loop.create_future()
        session.parked[seq] = Parked(
            seq=seq, event=event, kind=kind, payload_hash=phash,
            future=future, deadline=loop.time() + config.MAX_WAIT_S,
        )
        session.wake.set()
        self._ensure_supervisor(session)
        return await future

    # ------------------------------------------------------------------
    async def _run_head(self, session: Session, event: dict, kind: str) -> tuple[int, dict]:
        seq = event["seq"]
        phash = payload_hash(event)
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        session.active[seq] = Active(phash, future)
        session.gap_deadline = None
        try:
            status, body = await self.process(session, event, kind)
        except ApiError as exc:
            status, body = exc.status, exc.body
        except Exception:
            log.exception("processing failed for %s seq %s", session.id, seq)
            status, body = 500, {"error": "INTERNAL"}

        session.stored[seq] = Stored(phash, status, body)
        session.next_seq = seq + 1
        session.active.pop(seq, None)
        if not future.done():
            future.set_result((status, body))
        session.wake.set()
        if session.parked:
            self._ensure_supervisor(session)
        return status, body

    def _ensure_supervisor(self, session: Session) -> None:
        task = session.gap_task
        if task is not None and not task.done():
            session.wake.set()
            return
        session.gap_task = asyncio.create_task(self._supervise(session))

    async def _supervise(self, session: Session) -> None:
        loop = asyncio.get_running_loop()
        try:
            while session.parked:
                # Never skip a seq that is currently being processed.
                if session.next_seq in session.active:
                    session.wake.clear()
                    if session.next_seq in session.active:
                        await session.wake.wait()
                    continue

                if session.next_seq in session.parked:
                    await self._drain(session)
                    continue

                # There is a hole at the head.  Its gap timer starts now and
                # must not be pushed back by later arrivals.
                now = loop.time()
                if session.gap_deadline is None:
                    gap = max(0, session.config.gap_timeout_ms) / 1000.0
                    session.gap_deadline = now + gap

                hard_cap = min(p.deadline for p in session.parked.values())
                wake_at = min(session.gap_deadline, hard_cap)

                session.wake.clear()
                # Re-check after clearing: a head may have arrived meanwhile.
                if session.next_seq in session.active or session.next_seq in session.parked:
                    continue
                if wake_at > now:
                    try:
                        await asyncio.wait_for(session.wake.wait(), timeout=wake_at - now)
                    except asyncio.TimeoutError:
                        pass

                now = loop.time()
                if session.next_seq in session.active or session.next_seq in session.parked:
                    continue

                # Hard cap: a parked request has waited too long.  Give up
                # every missing slot in front of it and process it now.
                expired = [p.seq for p in session.parked.values() if p.deadline <= now]
                if expired:
                    await self._advance_to(session, min(expired))
                    continue

                if now >= session.gap_deadline:
                    session.skipped.add(session.next_seq)
                    session.next_seq += 1
                    session.gap_deadline = None
                    session.wake.set()
        finally:
            session.gap_task = None
            # If we stopped while events are still parked, keep supervising.
            if session.parked and not session.ended:
                session.gap_task = asyncio.create_task(self._supervise(session))

    async def _drain(self, session: Session) -> None:
        while session.next_seq in session.parked:
            parked = session.parked.pop(session.next_seq)
            status, body = await self._run_head(session, parked.event, parked.kind)
            if not parked.future.done():
                parked.future.set_result((status, body))

    async def _advance_to(self, session: Session, target: int) -> None:
        while session.next_seq <= target:
            seq = session.next_seq
            if seq in session.parked:
                parked = session.parked.pop(seq)
                status, body = await self._run_head(session, parked.event, parked.kind)
                if not parked.future.done():
                    parked.future.set_result((status, body))
            elif seq in session.active:
                return
            else:
                session.skipped.add(seq)
                session.next_seq += 1
        session.gap_deadline = None


