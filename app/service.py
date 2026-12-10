"""Event orchestration: validation, session lookup, sequencing and processing."""
from __future__ import annotations

import asyncio
import logging

from .bank.pipeline import process_money
from .bank.verdicts import apply_verdict
from .errors import compilation_failed, unknown_session
from .response import ack
from .rules.compiler import compile_ruleset, default_only
from .session.models import HistoryEvent, NightConfig, Session
from .session.sequencer import Sequencer
from .session.store import SessionStore
from .timeutil import parse_ts
from .validation import MONEY_EVENTS, MONEY_OUT, check_accounts, validate_event

log = logging.getLogger("nightwatch")


def config_from_event(event: dict) -> NightConfig:
    cfg = event["config"]
    accounts = {account["account_id"]: account["balance"] for account in cfg["accounts"]}
    return NightConfig(
        night_start=parse_ts(cfg["night_start"]),
        night_end=parse_ts(cfg["night_end"]),
        hold_capacity_per_hour=cfg["hold_capacity_per_hour"],
        gap_timeout_ms=cfg["gap_timeout_ms"],
        accounts=accounts,
    )


class DecisionService:
    def __init__(self) -> None:
        self.store = SessionStore()
        self.sequencer = Sequencer(self._process)

    async def handle(self, event: dict) -> tuple[int, dict]:
        kind = validate_event(event)
        session_id = event["session_id"]

        session = self.store.get(session_id)
        if kind == "SESSION_START":
            if session is None:
                session = self.store.create(session_id, config_from_event(event))
        elif session is None:
            raise unknown_session()

        check_accounts(event, kind, session.config.accounts)
        return await self.sequencer.submit(session, event, kind, prepare=self._prepare)

    # ------------------------------------------------------------------
    def _prepare(self, session: Session, event: dict, kind: str) -> None:
        """Start compiling rules on arrival, even if the event is still parked."""
        seq = event["seq"]
        if seq in session.compile_tasks:
            return
        if kind == "SESSION_START":
            rules_json = event.get("config", {}).get("rules")
        elif kind == "RULES_UPDATE":
            rules_json = event.get("rules")
        else:
            return
        if isinstance(rules_json, dict):
            session.compile_tasks[seq] = asyncio.create_task(compile_ruleset(rules_json))

    async def _process(self, session: Session, event: dict, kind: str) -> tuple[int, dict]:
        seq = event["seq"]
        ts = parse_ts(event["ts"])

        if kind == "SESSION_START":
            rules_json = event.get("config", {}).get("rules") or {}
            rules = await self._rules_for(session, seq, rules_json)
            if rules is None or not rules.ok:
                # The night exists with its config and accounts but no rules.
                session.ruleset = default_only(rules_json)
                raise compilation_failed()
            session.ruleset = rules
            body = ack()
        elif kind == "RULES_UPDATE":
            rules = await self._rules_for(session, seq, event.get("rules"))
            if rules is None or not rules.ok:
                # The previous ruleset stays in force.
                raise compilation_failed()
            session.ruleset = rules
            body = ack()
        elif kind == "ANALYST_VERDICT":
            apply_verdict(session, event)
            body = ack()
        elif kind in MONEY_EVENTS:
            body = process_money(session, event, kind, ts)
        else:
            body = ack()

        if kind == "SESSION_END":
            session.ended = True

        history = HistoryEvent(seq=seq, kind=kind, ts=ts, event=event)
        session.history.append(history)
        session.event_by_seq[seq] = history

        log.info("session=%s seq=%s type=%s decision=%s",
                 session.id, seq, kind, body.get("decision"))
        return 200, body

    async def _rules_for(self, session: Session, seq: int, rules_json):
        if not isinstance(rules_json, dict):
            return None
        task = session.compile_tasks.pop(seq, None)
        if task is None:
            task = asyncio.create_task(compile_ruleset(rules_json))
        try:
            return await task
        except Exception:
            log.exception("ruleset compilation crashed")
            return None
