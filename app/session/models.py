"""Per-night state objects. Nothing here is global."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime

from ..rules.schema import CompiledRuleset


@dataclass
class NightConfig:
    night_start: datetime
    night_end: datetime
    hold_capacity_per_hour: int
    gap_timeout_ms: int
    accounts: dict[str, int]          # account_id -> opening balance


@dataclass
class HistoryEvent:
    seq: int
    kind: str
    ts: datetime
    event: dict


@dataclass
class Hold:
    seq: int
    account_id: str
    amount: int
    internal_receiver: str | None
    account: str | None = None        # alias kept for readability
    resolved: bool = False


@dataclass
class Stored:
    payload_hash: str
    status: int
    body: dict


@dataclass
class Active:
    payload_hash: str
    future: asyncio.Future


@dataclass
class Parked:
    seq: int
    event: dict
    kind: str
    payload_hash: str
    future: asyncio.Future
    deadline: float


@dataclass
class Session:
    id: str
    config: NightConfig
    next_seq: int = 1
    stored: dict[int, Stored] = field(default_factory=dict)
    skipped: set[int] = field(default_factory=set)
    parked: dict[int, Parked] = field(default_factory=dict)
    active: dict[int, Active] = field(default_factory=dict)
    history: list[HistoryEvent] = field(default_factory=list)
    event_by_seq: dict[int, HistoryEvent] = field(default_factory=dict)
    ruleset: CompiledRuleset | None = None
    balances: dict[str, int] = field(default_factory=dict)
    holds: dict[int, Hold] = field(default_factory=dict)
    frozen: set[str] = field(default_factory=set)
    fraud_payees: set[str] = field(default_factory=set)
    hold_used: dict[tuple[str, int], int] = field(default_factory=dict)
    ended: bool = False
    gap_task: asyncio.Task | None = None
    gap_deadline: float | None = None
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    compile_tasks: dict[int, asyncio.Task] = field(default_factory=dict)
