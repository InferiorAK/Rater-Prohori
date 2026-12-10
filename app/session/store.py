"""The only global state: session_id -> Session."""
from __future__ import annotations

import asyncio
import hashlib
import json

from .models import Session, NightConfig


class SessionStore:
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}

    def get(self, session_id: str) -> Session | None:
        return self.sessions.get(session_id)

    def create(self, session_id: str, config: NightConfig) -> Session:
        session = Session(id=session_id, config=config)
        session.balances = dict(config.accounts)
        self.sessions[session_id] = session
        return session


def payload_hash(event: dict) -> str:
    """Canonical hash of the payload, ignoring received_at (network jitter only)."""
    payload = {k: v for k, v in event.items() if k != "received_at"}
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
