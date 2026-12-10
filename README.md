<div align="center">

<img src="assets/icon.svg" width="120" height="120" alt="Rater-Prohori icon">

# Rater-Prohori

**Real-Time Fraud Decision Engine** | Night Watch Mission 01 | Byte City Bank

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.166-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Uvicorn](https://img.shields.io/badge/Uvicorn-0.56-499848?style=flat-square&logo=gunicorn&logoColor=white)](https://www.uvicorn.org/)
[![Docker](https://img.shields.io/badge/Docker-ready-2496ed?style=flat-square&logo=docker&logoColor=white)](https://www.docker.com/)
[![Docs](https://img.shields.io/badge/Docs-Architecture%20%2B%20Features-4f46e5?style=flat-square&logo=readthedocs&logoColor=white)](docs/ARCHITECTURE.md)

[![Stars](https://img.shields.io/github/stars/InferiorAK/Rater-Prohori?style=flat-square&logo=github)](https://github.com/InferiorAK/Rater-Prohori)
[![Forks](https://img.shields.io/github/forks/InferiorAK/Rater-Prohori?style=flat-square&logo=github)](https://github.com/InferiorAK/Rater-Prohori)
[![Visitors](https://visitor-badge.laobi.icu/badge?page_id=InferiorAK.Rater-Prohori)](https://github.com/InferiorAK/Rater-Prohori)

---

<h3>One verdict per event, in order, within the clock.</h3>
<p><strong>Rater-Prohori</strong> (রাতের প্রহরী, "the night guard") is a single-worker FastAPI service built for <strong>Byte City AI Hackathon, Mission 01: Night Watch</strong>. It ingests a stream of banking events, rebuilds each night in sequence despite late, duplicate or out-of-order delivery, and returns one fraud decision per event: <strong>APPROVE</strong>, <strong>HOLD</strong> or <strong>DECLINE</strong>.</p>

---

</div>

It implements the contract in [ARCHITECTURE.md](docs/ARCHITECTURE.md) and
[FEATURES.md](docs/FEATURES.md).

## Documentation

- [Architecture](docs/ARCHITECTURE.md): system design, sequencing, API contract and
  error behavior.
- [Features](docs/FEATURES.md): feature list, scoring and validation expectations.

## Run

```bash
python -m venv .venv
./.venv/bin/pip install -r requirements.txt
./.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

or with Docker:

```bash
docker build -t rater-prohori .
docker run --rm -p 8000:8000 rater-prohori
```

The service keeps all state in memory, so run exactly **one** worker and do not
restart it during a night.

## API

- `GET /health` returns `200 {"status":"ok"}`
- `POST /decide` returns one decision, normally within a second; ordering waits are
  bounded by `gap_timeout_ms` and a 5.8 s hard cap per parked request.

`POST /decide` accepts the raw JSON event, validates it by hand, and answers with
the exact contract error codes (`MALFORMED_JSON`, `MISSING_FIELD`, `INVALID_FIELD`,
`UNKNOWN_TYPE`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT`, `PAYLOAD_MISMATCH`,
`STALE_SEQ`, `COMPILATION_FAILED`).

## API examples with curl

Start the service on one worker, then point `BASE_URL` at it:

```bash
export BASE_URL=http://127.0.0.1:8000
```

### GET /health

Request:

```bash
curl -sS "$BASE_URL/health"
```

Response `200 OK`:

```json
{
  "status": "ok"
}
```

### POST /decide

The body is one raw event. Run the following sequence in order. It uses the
session `S-DEMO`, whose two rules produce a `HOLD` and a `DECLINE`:

- `R-HOLD-1` holds a transfer to a payee this customer has never paid before.
- `R-DECLINE-1` declines an amount of 50000 Taka or more and freezes the account.

#### 1. SESSION_START

Request:

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{
  "session_id": "S-DEMO",
  "seq": 1,
  "type": "SESSION_START",
  "ts": "2026-12-10T22:30:00+06:00",
  "received_at": "2026-12-10T22:30:00+06:00",
  "config": {
    "night_start": "2026-12-10T22:30:00+06:00",
    "night_end": "2026-12-11T04:00:00+06:00",
    "hold_capacity_per_hour": 5,
    "gap_timeout_ms": 1500,
    "accounts": [
      {
        "account_id": "A-100",
        "customer_id": "C-100",
        "balance": 100000
      },
      {
        "account_id": "A-200",
        "customer_id": "C-200",
        "balance": 50000
      }
    ],
    "rules": {
      "version": "R-DEMO",
      "default": {
        "decision": "APPROVE",
        "reason": "NONE"
      },
      "rules": [
        {
          "id": "R-HOLD-1",
          "priority": 10,
          "enabled": true,
          "text": "If it's a transfer to a payee this customer has never paid before, hold it as account takeover, and keep checking the rest."
        },
        {
          "id": "R-DECLINE-1",
          "priority": 20,
          "enabled": true,
          "text": "If the amount is 50000 Taka or more, decline it as mule activity, freeze the account, and don't check any further rules."
        }
      ]
    }
  }
}
JSON
```

Response `200 OK`:

```json
{
  "decision": "ACK",
  "reason_codes": [
    "NONE"
  ],
  "matched_rules": [],
  "actions": []
}
```

#### 2. TRANSFER that matches a HOLD rule

Request:

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{
  "session_id": "S-DEMO",
  "seq": 2,
  "type": "TRANSFER",
  "ts": "2026-12-10T22:35:00+06:00",
  "received_at": "2026-12-10T22:35:00+06:00",
  "customer": {
    "id": "C-100",
    "segment": "STUDENT",
    "age_band": "26-35",
    "account_age_days": 1000,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Dhaka"
  },
  "account_id": "A-100",
  "amount": 15000,
  "rail": "NPSB",
  "device_id": "D-1",
  "geo": "Dhaka",
  "counterparty": {
    "account_id": "X-900",
    "bank": "Other Bank",
    "name": "New Payee",
    "first_seen": null
  },
  "memo": "rent"
}
JSON
```

Response `200 OK`:

```json
{
  "decision": "HOLD",
  "reason_codes": [
    "ACCOUNT_TAKEOVER"
  ],
  "matched_rules": [
    "R-HOLD-1"
  ],
  "actions": [],
  "balance_after": 85000,
  "explanation": "HOLD by R-HOLD-1 (ACCOUNT_TAKEOVER); facts: counterparty.is_new=true.",
  "facts": {
    "counterparty.is_new": true
  }
}
```

#### 3. ANALYST_VERDICT for the held transfer

Request:

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{
  "session_id": "S-DEMO",
  "seq": 3,
  "type": "ANALYST_VERDICT",
  "ts": "2026-12-10T22:36:00+06:00",
  "received_at": "2026-12-10T22:36:00+06:00",
  "ref_seq": 2,
  "verdict": "LEGIT"
}
JSON
```

Response `200 OK`:

```json
{
  "decision": "ACK",
  "reason_codes": [
    "NONE"
  ],
  "matched_rules": [],
  "actions": []
}
```

#### 4. TRANSFER that matches a DECLINE rule and freezes the account

Request:

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{
  "session_id": "S-DEMO",
  "seq": 4,
  "type": "TRANSFER",
  "ts": "2026-12-10T22:40:00+06:00",
  "received_at": "2026-12-10T22:40:00+06:00",
  "customer": {
    "id": "C-100",
    "segment": "STUDENT",
    "age_band": "26-35",
    "account_age_days": 1000,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Dhaka"
  },
  "account_id": "A-100",
  "amount": 60000,
  "rail": "NPSB",
  "device_id": "D-1",
  "geo": "Dhaka",
  "counterparty": {
    "account_id": "X-901",
    "bank": "Other Bank",
    "name": "Known Payee",
    "first_seen": "2026-01-01"
  },
  "memo": null
}
JSON
```

Response `200 OK`:

```json
{
  "decision": "DECLINE",
  "reason_codes": [
    "MULE_ACTIVITY"
  ],
  "matched_rules": [
    "R-DECLINE-1"
  ],
  "actions": [
    {
      "type": "FREEZE",
      "account_id": "A-100"
    }
  ],
  "balance_after": 85000,
  "explanation": "DECLINE by R-DECLINE-1 (MULE_ACTIVITY); facts: counterparty.is_new=false.",
  "facts": {
    "counterparty.is_new": false
  }
}
```

`facts` contains every non-`event.*` fact read by any enabled rule, even when the
rule that read it did not match. That is why `counterparty.is_new` appears here.

#### 5. SALARY_CREDIT, money in

Request:

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{
  "session_id": "S-DEMO",
  "seq": 5,
  "type": "SALARY_CREDIT",
  "ts": "2026-12-10T22:45:00+06:00",
  "received_at": "2026-12-10T22:45:00+06:00",
  "customer": {
    "id": "C-100",
    "segment": "STUDENT",
    "age_band": "26-35",
    "account_age_days": 1000,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Dhaka"
  },
  "account_id": "A-100",
  "amount": 10000,
  "source": "ACME"
}
JSON
```

Response `200 OK`:

```json
{
  "decision": "APPROVE",
  "reason_codes": [
    "NONE"
  ],
  "matched_rules": [],
  "actions": [],
  "balance_after": 95000,
  "explanation": "APPROVE (NONE); facts: none."
}
```

#### 6. LOGIN, a non-money event

Request:

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{
  "session_id": "S-DEMO",
  "seq": 6,
  "type": "LOGIN",
  "ts": "2026-12-10T22:46:00+06:00",
  "received_at": "2026-12-10T22:46:00+06:00",
  "customer": {
    "id": "C-100",
    "segment": "STUDENT",
    "age_band": "26-35",
    "account_age_days": 1000,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Dhaka"
  },
  "device_id": "D-1",
  "geo": "Dhaka",
  "success": true
}
JSON
```

Response `200 OK`:

```json
{
  "decision": "ACK",
  "reason_codes": [
    "NONE"
  ],
  "matched_rules": [],
  "actions": []
}
```

#### 7. SESSION_END

Request:

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{
  "session_id": "S-DEMO",
  "seq": 7,
  "type": "SESSION_END",
  "ts": "2026-12-10T22:47:00+06:00",
  "received_at": "2026-12-10T22:47:00+06:00"
}
JSON
```

Response `200 OK`:

```json
{
  "decision": "ACK",
  "reason_codes": [
    "NONE"
  ],
  "matched_rules": [],
  "actions": []
}
```

### Duplicate delivery

A duplicate has the same `session_id`, `seq` and payload, except that
`received_at` may differ. It returns the stored response and does not process the
event again:

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{
  "session_id": "S-DEMO",
  "seq": 6,
  "type": "LOGIN",
  "ts": "2026-12-10T22:46:00+06:00",
  "received_at": "2026-12-10T22:46:03+06:00",
  "customer": {
    "id": "C-100",
    "segment": "STUDENT",
    "age_band": "26-35",
    "account_age_days": 1000,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Dhaka"
  },
  "device_id": "D-1",
  "geo": "Dhaka",
  "success": true
}
JSON
```

Response `200 OK`, the same response stored for seq 6:

```json
{
  "decision": "ACK",
  "reason_codes": [
    "NONE"
  ],
  "matched_rules": [],
  "actions": []
}
```

### Error responses

Each error body has one field, `error`. The examples below assume the `S-DEMO`
session from above unless stated otherwise.

#### 400 MALFORMED_JSON

Request:

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d '{"session_id": "S-DEMO", "seq":'
```

Response `400 Bad Request`:

```json
{
  "error": "MALFORMED_JSON"
}
```

#### 400 MISSING_FIELD

`ts` is absent, and every required field must be present and non-null.

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d '{"session_id": "S-DEMO", "seq": 8, "type": "LOGIN", "received_at": "2026-12-10T22:48:00+06:00"}'
```

Response `400 Bad Request`:

```json
{
  "error": "MISSING_FIELD"
}
```

#### 400 INVALID_FIELD

`seq` must be a positive integer.

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d '{"session_id": "S-DEMO", "seq": 0, "type": "LOGIN", "ts": "2026-12-10T22:48:00+06:00", "received_at": "2026-12-10T22:48:00+06:00"}'
```

Response `400 Bad Request`:

```json
{
  "error": "INVALID_FIELD"
}
```

#### 400 UNKNOWN_TYPE

`type` must be one of the 15 event types.

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d '{"session_id": "S-DEMO", "seq": 8, "type": "REFUND", "ts": "2026-12-10T22:48:00+06:00", "received_at": "2026-12-10T22:48:00+06:00"}'
```

Response `400 Bad Request`:

```json
{
  "error": "UNKNOWN_TYPE"
}
```

#### 400 UNKNOWN_SESSION

No valid `SESSION_START` has been seen for the session.

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d '{"session_id": "S-NOPE", "seq": 1, "type": "SESSION_END", "ts": "2026-12-10T22:30:00+06:00", "received_at": "2026-12-10T22:30:00+06:00"}'
```

Response `400 Bad Request`:

```json
{
  "error": "UNKNOWN_SESSION"
}
```

#### 400 UNKNOWN_ACCOUNT

The money event `account_id` is not in `config.accounts`. For an `INTERNAL`
transfer, the counterparty account must also be in `config.accounts`.

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{
  "session_id": "S-DEMO",
  "seq": 8,
  "type": "TRANSFER",
  "ts": "2026-12-10T22:48:00+06:00",
  "received_at": "2026-12-10T22:48:00+06:00",
  "customer": {
    "id": "C-100",
    "segment": "STUDENT",
    "age_band": "26-35",
    "account_age_days": 1000,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Dhaka"
  },
  "account_id": "A-999",
  "amount": 1000,
  "rail": "NPSB",
  "device_id": "D-1",
  "geo": "Dhaka",
  "counterparty": {
    "account_id": "X-1",
    "bank": "Other Bank",
    "name": "Shop",
    "first_seen": null
  }
}
JSON
```

Response `400 Bad Request`:

```json
{
  "error": "UNKNOWN_ACCOUNT"
}
```

#### 409 PAYLOAD_MISMATCH

The same `seq` arrives with a different payload. Here seq 7 is repeated with a
different `ts`.

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d '{"session_id": "S-DEMO", "seq": 7, "type": "SESSION_END", "ts": "2026-12-10T22:48:00+06:00", "received_at": "2026-12-10T22:48:00+06:00"}'
```

Response `409 Conflict`:

```json
{
  "error": "PAYLOAD_MISMATCH"
}
```

#### 409 STALE_SEQ

The event arrives after the night has moved past its `seq`. This example sends a
new event after `SESSION_END`.

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d '{"session_id": "S-DEMO", "seq": 8, "type": "SESSION_END", "ts": "2026-12-10T22:49:00+06:00", "received_at": "2026-12-10T22:49:00+06:00"}'
```

Response `409 Conflict`:

```json
{
  "error": "STALE_SEQ"
}
```

#### 422 COMPILATION_FAILED

A `SESSION_START` or `RULES_UPDATE` that cannot be compiled returns 422. Its
`seq` is still consumed, and a duplicate of it returns the same 422.

```bash
curl -sS -X POST "$BASE_URL/decide" \
  -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{
  "session_id": "S-BAD",
  "seq": 1,
  "type": "SESSION_START",
  "ts": "2026-12-10T22:30:00+06:00",
  "received_at": "2026-12-10T22:30:00+06:00",
  "config": {
    "night_start": "2026-12-10T22:30:00+06:00",
    "night_end": "2026-12-11T04:00:00+06:00",
    "hold_capacity_per_hour": 5,
    "gap_timeout_ms": 1500,
    "accounts": [
      {
        "account_id": "A-100",
        "customer_id": "C-100",
        "balance": 100000
      }
    ],
    "rules": {
      "version": "R-BAD",
      "default": {
        "decision": "APPROVE",
        "reason": "NONE"
      },
      "rules": [
        {
          "id": "R-BAD-1",
          "priority": 10,
          "enabled": true,
          "text": "Decline it as mule activity, and keep checking the rest."
        }
      ]
    }
  }
}
JSON
```

Response `422 Unprocessable Entity`:

```json
{
  "error": "COMPILATION_FAILED"
}
```

## Layout

| Path | Role |
|---|---|
| `app/main.py` | FastAPI entry point, raw-body parsing, exact error responses |
| `app/service.py` | session lookup, validation, sequencing and event dispatch |
| `app/session/sequencer.py` | reordering, gap timer, hard wait cap, duplicate replay |
| `app/session/store.py` | per-session state and canonical payload hash (ignores `received_at`) |
| `app/validation.py` | hand-written request validation |
| `app/bank/` | pipeline, ledger, holds, freezes and analyst verdicts |
| `app/rules/` | deterministic English to rule compiler, lint, engine and optional LLM tier |
| `app/features/` | declarative feature registry, lazy evaluator and built-in facts |
| `app/response.py` | response shape, `facts`, explanation |
| `tools/replay.py` | replays `ref/Night_Watch_Night_0.json`, including the out-of-order wave |
| `tests/` | contract, sequencer, bank-mechanics, rule-semantics and compiler tests |

## How rules are compiled

The text of each rule is translated into the exact condition tree by a
deterministic parser built from the keyword table and the wording conventions in
Rule Language §1.7. If `LLM_API_KEY` is set, an OpenAI-compatible model is used
as an additional tier with the same schema and a lint/retry step; without a key
the service is fully deterministic. A ruleset that cannot be compiled answers
`422 COMPILATION_FAILED`; its seq is still consumed, as the contract requires.

When several rules match, the strictest decision wins (`DECLINE` > `HOLD` >
`APPROVE`) and `reason_codes` carries only the reasons of matched rules with that
winning decision, in evaluation order, deduplicated.

## Tests and Night 0

```bash
./.venv/bin/python -m pytest -q
./.venv/bin/python tools/replay.py
```

`tools/replay.py` accepts `--url https://host` to check a deployed instance.

## AI assistants used

- I created the Architecture and Features documentation using **Claude Sonnet 5.5**
- Then I implemented the service with OpenCode coding agent with the **DeepSeek V4.1 Flash Free** model
  (implementation, test generation and review).
- The runtime optionally uses an OpenAI-compatible LLM only when the grader or
  operator supplies `LLM_API_KEY`; no key is stored in this repository.
