"""Runtime configuration, all from environment variables (never keys in the repo)."""
from __future__ import annotations

import os

LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "4.0"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

# Sequencer tuning (ARCHITECTURE section 7 / open question Q4).
DEFAULT_GAP_TIMEOUT_MS = 1500
GAP_SAFETY_MS = 100          # stay a hair under the per-slot timeout
MAX_WAIT_S = 5.8             # hard cap since a request was parked (< 8 s HTTP limit)
COMPILE_BUDGET_S = 4.5       # total rule-compilation budget for one ruleset

# Pipeline / engine constants
MAX_AMOUNT_DIGITS = 24
