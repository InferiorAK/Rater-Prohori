# Rater-Prohori: Architecture

> *Rater Prohori* (রাতের প্রহরী) means "the night guard". It is our entry for **Byte City AI Hackathon, Mission 01: Night Watch**: a real-time fraud rule engine for the fictional Byte City Bank.

This document explains **how the system is built and why**. For **what it does**, see [FEATURES.md](./FEATURES.md).

---

## 1. What the system does

One HTTP service, two endpoints:

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Returns `{"status":"ok"}` with HTTP 200 |
| POST | `/decide` | Takes one banking event, returns one decision, synchronously |

The grader streams many simulated "nights" (one night = one `session_id`) to `/decide`. For every event we must:

1. Put it in its correct place in the night (events arrive late, twice, out of order, or never).
2. Update the night's state (balances, holds, freezes, history).
3. Turn the English fraud rules into exact rules, then run them.
4. Return the single correct response within **8 seconds**.

Nothing carries over between nights. Every night is isolated.

---

## 2. Tech stack and hard constraints

| Choice | Why |
|---|---|
| Python 3.11+, FastAPI, Uvicorn | Required by us; fast to write, async-friendly |
| Pydantic (for internal models only) | Validation of *our* structures. **Request validation is hand-written** (see 6.2) because we need exact error codes |
| httpx (async) | Calls the LLM API without blocking the loop |
| In-memory state per session | Fastest, simplest; nights are short |
| Optional SQLite snapshot | Crash safety (stretch goal, see FEATURES.md) |

**Hard constraints that shape the design**

- **Run exactly ONE worker process** (`uvicorn --workers 1`). Session state lives in memory, so two workers would split a night in half.
- **One event loop, no threads for state.** Processing an event is plain synchronous code with no `await` inside it, so it is atomic by construction.
- **8 s per request**, including time spent waiting for a missing seq and time spent compiling rules.
- **Service must stay up 48 h** after the deadline. No redeploys or commits after 10:00 PM.
- **Use a host that does not sleep.** A sleeping or restarted instance loses every live night.

---

## 3. High-level view

```mermaid
flowchart TD
    G["Grader"] -->|POST /decide| API["API layer (FastAPI)"]
    API --> V["Validator (hand-written, exact error codes)"]
    V -->|400| ERR["Error response"]
    V --> S["Session store"]
    S --> D{"Dedupe / stale check"}
    D -->|duplicate| CACHE["Replay stored response"]
    D -->|payload differs| E409["409 PAYLOAD_MISMATCH"]
    D -->|seq already skipped| E409b["409 STALE_SEQ"]
    D -->|new| SEQ["Sequencer (reorder buffer + gap timer)"]
    SEQ -->|"next in order"| PROC["Event processor"]
    PROC --> PIPE["Money pipeline"]
    PIPE --> ENG["Rule engine"]
    ENG --> FEAT["Feature engine + built-in facts"]
    FEAT --> HIST[("Session history")]
    PIPE --> LED[("Ledger: balances, holds, freezes")]
    PROC -->|"RULES_UPDATE / SESSION_START"| COMP["Rule compiler (LLM + deterministic checks)"]
    COMP --> CCACHE[("Compile cache")]
    PROC --> RESP["Response builder + explanation"]
    RESP --> STORE[("Stored response per seq")]
    RESP --> G
```

---

## 4. Repository layout

```
rater-prohori/
├── app/
│   ├── main.py              # FastAPI app, /health, /decide, exception handlers
│   ├── config.py            # env vars: LLM key, model, timeouts, log level
│   ├── errors.py            # ApiError(status, code); all 8.4 error codes
│   ├── validation.py        # envelope + per-type field validation
│   ├── timeutil.py          # parse ts, Dhaka hour/date, whole-minute math
│   ├── session/
│   │   ├── store.py         # dict[session_id] -> Session
│   │   ├── models.py        # Session, HistoryEvent, Hold dataclasses
│   │   └── sequencer.py     # reorder buffer, gap timers, skipped slots
│   ├── bank/
│   │   ├── pipeline.py      # steps 1-7 of the decision pipeline
│   │   ├── ledger.py        # balances, holds, freezes, hold capacity
│   │   └── verdicts.py      # ANALYST_VERDICT handling, confirmed_fraud
│   ├── rules/
│   │   ├── schema.py        # compiled rule dataclasses + JSON schema
│   │   ├── keywords.py      # the keyword table as data (single source of truth)
│   │   ├── compiler.py      # orchestrates LLM -> lint -> fallback -> 422
│   │   ├── llm.py           # provider adapter (Anthropic/OpenAI/etc.)
│   │   ├── prompt.py        # system prompt + few-shot examples
│   │   ├── fallback_parser.py  # deterministic parser for common phrasings
│   │   ├── lint.py          # semantic checks on compiled rules
│   │   └── engine.py        # condition evaluation, rule ordering, outcome merge
│   ├── features/
│   │   ├── registry.py      # declarative feature definitions
│   │   ├── compute.py       # generic feature evaluator over history
│   │   └── builtins.py      # account.balance, txn.hour, counterparty.* ...
│   └── response.py          # response builder + explanation text
├── tools/
│   ├── replay.py            # replays Night_Watch_Night_0.json and diffs results
│   ├── chaos.py             # duplicates, shuffles, drops, bursts of 30
│   └── fixtures/            # extra hand-made nights
├── tests/
├── Dockerfile
├── requirements.txt
├── README.md                # must list AI coding assistants used
├── ARCHITECTURE.md
└── FEATURES.md
```

**Rule of thumb:** the keyword table lives in **one** place (`rules/keywords.py` and `features/registry.py`). The LLM prompt, the lint step, the feature engine and the `facts` output are all generated from it. Never retype keyword names by hand elsewhere.

---

## 5. Request lifecycle

For every `POST /decide`:

1. **Read raw body.** Not valid JSON, or not a JSON object: `400 MALFORMED_JSON`.
2. **Validate** (section 6.2). Any failure returns 400 and **changes nothing**: nothing stored, the seq is not consumed.
3. **Find the session.** Anything other than `SESSION_START` for an unknown `session_id`: `400 UNKNOWN_SESSION`.
4. **Dedupe check** against stored events for that seq:
   - Same payload: return the **stored response unchanged**, even if rules changed since.
   - Different payload: `409 PAYLOAD_MISMATCH`.
5. **Stale check.** If `seq < next_expected` and we have no stored event for it (its slot was given up): `409 STALE_SEQ`.
6. **Sequencer.** If `seq == next_expected`, process now. If `seq > next_expected`, park it and wait (section 7).
7. **Process in order**: update history and ledger, run the pipeline, build the response, store it under `seq`.
8. **Resolve** every parked request that this unblocked, each with its own response.

---

## 6. Components

### 6.1 API layer (`main.py`)

- `/health` returns immediately.
- `/decide` takes `Request`, reads `await request.body()` and parses JSON by hand. FastAPI's automatic 422 validation must **never** run, because the contract only allows 400, 409 and the special 422 `COMPILATION_FAILED`.
- A global exception handler turns `ApiError` into `{"error": CODE}` with the right status. A catch-all handler must still return valid JSON. If our own code crashes, return something sensible rather than an HTML 500.

### 6.2 Validator (`validation.py`)

Table-driven: for each event type, a list of required fields with a type check.

| Check | Result |
|---|---|
| Body not JSON / not an object | `MALFORMED_JSON` |
| `type` not in the 14 known types | `UNKNOWN_TYPE` |
| Required field absent **or `null`** | `MISSING_FIELD` |
| Wrong type or impossible value | `INVALID_FIELD` |
| Money event `account_id` (or INTERNAL `counterparty.account_id`) not in `config.accounts` | `UNKNOWN_ACCOUNT` |
| Session has no `SESSION_START` | `UNKNOWN_SESSION` |

Details worth getting right:

- **`bool` is not an integer.** In Python `isinstance(True, int)` is `True`. Always check `bool` first and reject it for integer fields.
- `amount` must be a positive integer. Reject floats, strings, zero and negatives.
- `rail` in {NPSB, BEFTN, RTGS, INTERNAL}. `entry_mode` in {ONLINE, POS}. `verdict` in {FRAUD, LEGIT}.
- Timestamps must match `YYYY-MM-DDTHH:MM:SS+06:00` exactly.
- `memo` may be absent or `null`. `counterparty.first_seen` **key** must be present, but its value may be `null`.
- Unknown extra fields are ignored.
- Each bad test event has exactly one problem, so check order only matters for being deterministic.

### 6.3 Session store (`session/`)

One `Session` object per `session_id`, created on a valid `SESSION_START`.

```python
@dataclass
class Session:
    id: str
    config: Config                    # accounts, hold_capacity_per_hour, gap_timeout_ms
    next_seq: int = 1                 # next seq we are willing to process
    stored: dict[int, Stored]         # seq -> (canonical payload hash, response, status)
    skipped: set[int]                 # seqs we gave up on
    parked: dict[int, Parked]         # seq -> (event, asyncio.Future)
    history: list[HistoryEvent]       # every valid processed event, in seq order
    ruleset: CompiledRuleset | None   # live rules
    balances: dict[str, int]          # available balance per account
    holds: dict[int, Hold]            # open holds by seq
    frozen: set[str]                  # frozen account_ids
    fraud_payees: set[str]            # confirmed fraudster account_ids
    hold_used: dict[tuple, int]       # (date, dhaka_hour) -> count
    gap_task: asyncio.Task | None
```

Isolation is trivially guaranteed: nothing is global except the `session_id -> Session` dict.

### 6.4 Sequencer (`session/sequencer.py`)

See section 7 for the algorithm.

### 6.5 Money pipeline (`bank/pipeline.py`)

Runs for **money events only** (SALARY_CREDIT, REMITTANCE_IN are money-in; TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY are money-out). See section 8.

### 6.6 Rule compiler (`rules/compiler.py`)

See section 9.

### 6.7 Rule engine (`rules/engine.py`)

See section 10.

### 6.8 Feature engine (`features/`)

See section 11.

### 6.9 Response builder (`response.py`)

- Non-money events: the constant ACK `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.
- Money events: `decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after`, `explanation`, plus `facts` if the event reached the rule engine.
- `facts` contains **every non-`event.*` fact read by any enabled rule of the live ruleset**, `null` where missing. Nothing else.
- The explanation follows the Night 0 style: `HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: a=1, b=2.` It is not scored, but keep it faithful.

---

## 7. Ordering, gaps, duplicates (the "messy delivery" problem)

### State

- `next_seq`: the next seq to process (starts at 2 after `SESSION_START`).
- `parked`: events that arrived early, each with an `asyncio.Future` for its response.
- `skipped`: slots we gave up on.

### Algorithm

```
on_arrival(event):
    if event.seq == next_seq:
        process(event); next_seq += 1
        drain()
    elif event.seq > next_seq:
        parked[event.seq] = (event, future)
        ensure_gap_timer()          # waits for the head slot
        return await future         # resolved when processed
    # seq < next_seq was already handled by the stale check

drain():
    while next_seq in parked:
        process(parked.pop(next_seq)); next_seq += 1
    if parked: ensure_gap_timer()   # still a hole at the head

gap_timer():
    sleep(gap_timeout_ms)
    if head slot (next_seq) still missing:
        skipped.add(next_seq); next_seq += 1
        drain()
```

### Rules we enforce

- A given-up slot is **never processed later**. A late copy arrives at least 4 s afterwards and gets `409 STALE_SEQ`.
- Skipped events are **not in history**. A verdict that references a skipped or unprocessed seq has no money effect.
- A parked request must still answer within 8 s. With a 1.5 s gap per missing slot, a chain of missing slots can add up, so keep a **hard cap** (for example 6 s since the request was parked): when it fires, give up every missing slot in front of that event and process it.
- Cancel and recreate the gap timer whenever the head slot changes, so one timer is never reused for the wrong slot.
- `SESSION_END` is just another seq. After it, further events for that night are stale.

### Duplicates

- Store a **canonical hash of the payload excluding `received_at`** (network delay can differ between copies of the same event) next to each stored response.
- Same seq, same hash: replay the stored response with the original status code. Duplicates of a 422 get the same 422.
- Same seq, different hash: `409 PAYLOAD_MISMATCH`.
- A duplicate of a parked (not yet processed) event should simply await the same future.

---

## 8. Bank mechanics: pipeline and ledger

### Event classification

| Class | Types |
|---|---|
| Money in | `SALARY_CREDIT`, `REMITTANCE_IN` |
| Money out | `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` |
| Non-money | everything else |

### Pipeline (money events), in this exact order

1. **Money in.** Credit the account, **even if frozen**. Respond `APPROVE`, `["NONE"]`. No rules.
2. **Frozen.** `DECLINE`, `["ACCOUNT_FROZEN"]`, `matched_rules: []`, `actions: []`.
3. **Funds.** Available balance `< amount`: `DECLINE`, `["INSUFFICIENT_FUNDS"]`, `matched_rules: []`, `actions: []`. (Equal is fine.)
4. **Rule engine.** Evaluate the live ruleset (section 10).
5. **Hold capacity.** If the result is `HOLD` and this Dhaka hour's `hold_capacity_per_hour` is used up: decision becomes `APPROVE`, `reason_codes = ["HOLD_CAPACITY_EXCEEDED"]`. `matched_rules` is unchanged.
6. **Freeze.** If the final decision is `DECLINE` and any matched DECLINE rule has `freeze: true`: `actions = [{"type":"FREEZE","account_id":...}]` and the account is frozen for the rest of the night.
7. **Apply and store.** Money effect, `balance_after`, store the response under the seq.

### Ledger rules

| Outcome | Effect on available balance |
|---|---|
| APPROVE (out) | `balance -= amount`; if INTERNAL, receiver `+= amount` immediately |
| HOLD | `balance -= amount` (reserved); open `Hold` recorded; capacity for that hour `+= 1` |
| DECLINE | none |
| Money in | `balance += amount` |

- **Capacity** is counted per Dhaka clock hour of the held event's `ts` (key it by `(date, hour)`). Only **final** HOLDs consume it. Capacity is never given back, not even when a hold is resolved.
- **`balance_after`** is the available balance of the event's own `account_id` after the event.

### Analyst verdicts (`bank/verdicts.py`)

For `ANALYST_VERDICT{ref_seq, verdict}`, look up `ref_seq` in **our stored decisions**:

| Situation | Effect |
|---|---|
| Stored decision was `HOLD` and the hold is open, verdict `FRAUD` | Release: `balance += amount`; close hold |
| Same, verdict `LEGIT` | Capture: reservation becomes final; for INTERNAL, credit the receiver; close hold |
| Not a HOLD, already resolved, never processed, skipped, future seq, non-money event | **No money effect** |
| Verdict `FRAUD` on a **TRANSFER** (whatever we decided) | Add `counterparty.account_id` to `fraud_payees` |

Always respond with the plain ACK. A repeated verdict changes nothing more.

Note that the fraud-payee marking applies even when the transfer was approved or declined, as long as the referenced event was a processed TRANSFER.

---

## 9. Rule compiler: English to exact rules

This is the riskiest component. Rules are graded **by effect**: a wrong translation costs marks on every event it touches.

### 9.1 Input and output

Input: a ruleset JSON with `version`, `default`, and rules `{id, priority, enabled, text}`.

Output per rule:

```json
{ "id": "R-ATO-03",
  "when": { "all": [ {"fact":"f.failed_logins_45m","op":"gte","value":2},
                     {"fact":"f.mins_since_sim_swap","op":"lte","value":60} ] },
  "then": { "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": false },
  "stop": false }
```

Operators: `eq neq gt gte lt lte in not_in contains_any is_missing`. Combinators: `all`, `any`, `not`.

### 9.2 Strategy: hybrid, validated

```
text ──► cache hit? ──yes──► compiled rule
            │no
            ▼
   Tier 1: LLM (structured JSON, temperature 0)
            ▼
   Tier 2: lint (keyword exists? types right? enum values legal?)
            │fail → retry once with the lint error appended
            │fail again ▼
   Tier 3: deterministic fallback parser (common phrasings)
            │fail ▼
        ruleset compile fails → 422 COMPILATION_FAILED
```

- **Compile rules in parallel** (`asyncio.gather`) with a per-rule timeout. Total budget for the whole compile: about 5 s, leaving margin under the 8 s limit.
- **Start compiling as soon as a `RULES_UPDATE` or `SESSION_START` is received**, even if it is still parked waiting for earlier seqs. Ordering then only waits for an already-running task.
- **Cache** by `sha256(text)` across all sessions. The same rule text often repeats across nights and across the update.
- **Never put API keys in the repo.** Read them from environment variables.

### 9.3 Prompt contract (`rules/prompt.py`)

The system prompt is generated from the keyword table and contains:

1. The compiled-rule JSON schema.
2. The full keyword list with types and meanings.
3. The wording conventions (table below).
4. The outcome vocabulary.
5. Few-shot examples: both P-03 rules from Night 0, plus hand-made ones for `not`, `contains_any`, `neq`, `not_in`, empty lists, string-typed numbers, and unknown concepts.
6. Strict instruction: **output JSON only; translate literally; never add or remove conditions; never "fix" a rule that looks wrong**.

### 9.4 Wording conventions → operators (Rule Language §1.7)

| The desk says | Compiles to |
|---|---|
| "X or more", "at least X" | `gte X` |
| "X or less", "no more than X" | `lte X` |
| "more than X" | `gt X` |
| "less than X" | `lt X` |
| "is not equal to", "is something other than" | `neq` |
| "is one of" (also for 1 element) | `in` |
| "is none of" (also for 1 element) | `not_in` |
| "contains any of these, ignoring case" | `contains_any` |
| "is missing or null" | `is_missing` |
| "it is not the case that ..." | `not` over the **whole** group it covers |
| "both ... and ...", "all of these", "three things" | `all` |
| "either ... or ...", "any one of these" | `any` |
| "one of an empty list of values, which is never true" | `in` with `[]` |
| "all of an empty list of conditions" | `all: []` (always true) |
| `"Cash"`, `"GROCERY"` (double quotes) | exact string, case and spacing kept |
| "the number 1", "the string "7000"" | the value type is named; keep it |
| "true" / "false" / "null" | JSON boolean / null |
| "sent by RTGS", "elderly customers", "aged 60 or more" | enum values `RTGS`, `ELDERLY`, `60+` |

Outcome words: "approve it / hold it (for the analysts) / decline it"; "as an account takeover / mule activity / a social engineering scam / card testing / a dormant reactivation / with no fraud reason"; "and freeze the account" (otherwise `freeze: false`); "and don't check any further rules" (`stop: true`) or "and keep checking the rest" (`stop: false`).

### 9.5 Phrase → keyword mapping

The desk never says code names. It describes meaning, for example "the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one" is `f.out_count_10m`.

Details that catch people out:

- "Outgoing payments" always means all four kinds: transfers, MFS cash-outs, card payments, bill payments.
- Pick the feature whose **window, key, event types and "current event counts or not"** all match the sentence.
- A window with no matching feature (for example 7 minutes) means the rule reads a **missing** fact. Emit a fact name that is not in the table (such as `f.unknown_window_7m`); the engine will treat it as missing. **Do not compute it yourself and do not fail.**
- A concept that does not exist (a "risk score") is also compiled as an unknown fact.
- Memos, reset methods and categories are quoted open-text values. Keep them byte-for-byte.

### 9.6 Failure behaviour (Rule Language §1.8)

| Case | Behaviour |
|---|---|
| Compile fails on `SESSION_START` | `422 COMPILATION_FAILED`; the night exists with its config and accounts but **no rules**, so every event reaching the engine gets the ruleset's **default** (we have no default either, so use `APPROVE`/`NONE`) |
| Compile fails on `RULES_UPDATE` | `422`; **previous ruleset stays** |
| Either case | The event still consumes its seq. A duplicate gets the same 422 |

Prefer a degraded-but-compiled ruleset over a 422 whenever a single rule is the problem, but never silently drop a rule.

---

## 10. Rule engine (`rules/engine.py`)

### Evaluation order

1. Take **enabled** rules only.
2. Sort by `(priority ascending, id ascending by codepoint)`.
3. For each rule: evaluate `when`. If true, append the id to `matched_rules` and record its outcome. If it also has `stop: true`, end evaluation. A stop rule that does not match has no effect.
4. If nothing matched: decision and reason from `default`, `matched_rules: []`.

### Leaf semantics (Rule Language §1.4, the "WANTED" box)

- **If the fact is missing, null, or the wrong type for the operator or value, the leaf is `false`**, for **every operator except `is_missing`**. This includes `neq` and `not_in`. A surrounding `not` then flips it to `true`, and that is intended.
- Types are strict: **a boolean is never a number.** `counterparty.is_new eq 1` never matches.
- `gt/gte/lt/lte`: fact must be a number (not bool) and the value an integer.
- `in/not_in`: elements of a different type never equal the fact. Empty list: `in` false, `not_in` true (when the fact is present).
- `contains_any`: fact must be a string. NFC-normalize and lower-case **both sides**, then substring test. An empty-string element matches any present string. Empty list is false.
- `eq/neq`: strings are exact (case-sensitive, no trim).
- Any fact name not in the keyword table is missing.
- Empty `all` is true. Empty `any` is false.

### Merging several matched rules (see Open question Q1)

Matched rules with `stop: false` can pile up. The documents we have do not say how several matched rules combine into one decision, so this logic is isolated in **one function** (`merge_outcomes`) and defaults to:

- **Decision:** the most severe matched decision (`DECLINE` > `HOLD` > `APPROVE`).
- **reason_codes:** the reasons of matched rules, in evaluation order, without duplicates.
- **Freeze:** any matched DECLINE rule with `freeze: true` (as pipeline step 6 says).

---

## 11. Feature engine (`features/`)

### Declarative registry

There are roughly 45 features. Do **not** hand-write 45 functions. Describe each as data and run one generic evaluator.

```python
@dataclass(frozen=True)
class Feature:
    name: str                 # "f.out_count_10m"
    kinds: set[str]           # event types counted
    key: str                  # "account_id" | "customer.id" | "card_id" | "device_id" | "counterparty.account_id"
    window_min: int | None    # None for "latest ever" features
    include_current: bool
    agg: str                  # count | sum | max | distinct | mins_since | latest_value
    field: str | None         # field to sum / max / distinct / extract
    where: Callable | None    # extra filter (success==False, amount>=10000, ...)
```

Parametrised families (`f.out_count_{10,15,20,25,30}m`, `f.out_sum_{15,30,60,90}m`, `f.failed_logins_{20,30,45,60}m`) are expanded programmatically. A window outside the listed set is **not defined** and reads as missing.

### Evaluation rules (Rule Language §1.6)

1. **History** = every valid, non-duplicate event already processed, in seq order, **whatever decision it got**. Lost, invalid, skipped and duplicate events are not in it.
2. A past event counts only if its value at the feature's **key** equals the current event's. If the **current event has no value at that key, the feature is missing** (`None`). A past event with no value there never counts.
3. **Window:** `ts` in `[t - W, t]`, both ends included, in whole seconds. "Minutes since" = `floor((t - t_prev) / 60)`.
4. Each feature states whether **the current event also counts**. Follow the row exactly. For "also counts if it qualifies", the current event must match the type, filter and key like any other.
5. "Count" features return `0` when nothing counts. "Max", "latest value" and "minutes since" return **missing** when nothing counts.
6. Features see everything that happened tonight, **including events before the RULES_UPDATE** that introduced the rule. So we always keep the full history and compute **lazily at decision time**. Never pre-aggregate only what the current rules need.
7. Features are computed **only for events that reach the rule engine** (pipeline step 4).

### Built-in facts (`features/builtins.py`)

| Fact | How |
|---|---|
| `account.balance` | Available balance **before** this event |
| `txn.hour` | Dhaka hour of `ts` (0-23) |
| `txn.geo_is_home` | `geo == customer.home_geo` (missing if no `geo`) |
| `txn.amount_pct_of_monthly_avg` | `amount * 100 // max(1, avg_monthly_out)` |
| `counterparty.is_new` | `first_seen is None` (TRANSFER only) |
| `counterparty.first_seen_days` | Dhaka calendar days between event date and `first_seen` |
| `counterparty.confirmed_fraud` | payee in `fraud_payees` (TRANSFER only) |
| `counterparty.mins_since_beneficiary_add` | Minutes since the customer's latest `BENEFICIARY_ADD` of that payee |

Money-out only facts are missing on non-money-out events. TRANSFER-only facts are missing on every other type.

### `event.*` facts

`event.<dotted.path>` reads the current event. Absent or `null` is missing. `""` is present. Array elements cannot be addressed. These are **never echoed in `facts`**.

---

## 12. Concurrency model

- One asyncio loop, one process. **All state mutation happens in synchronous code with no `await`**, so two events can never interleave inside the pipeline. This is what keeps balances correct under a 30-request rush.
- The only `await`s are: waiting on the sequencer future, waiting on a compile task, and the LLM HTTP call.
- Events of one night are processed strictly in `seq` order, so "many withdrawals at the same moment" is resolved deterministically: the lower seq gets the money first.
- Different sessions never share mutable state.
- Never run CPU-heavy work on the loop. Feature scans are small (one night), so linear scans over the session history are fine. Add per-account indexes only if profiling says so.

---

## 13. Error handling matrix

| Status | Code | Raised by |
|---|---|---|
| 400 | `MALFORMED_JSON` | body parse |
| 400 | `MISSING_FIELD` | validator |
| 400 | `INVALID_FIELD` | validator |
| 400 | `UNKNOWN_TYPE` | validator |
| 400 | `UNKNOWN_SESSION` | session lookup |
| 400 | `UNKNOWN_ACCOUNT` | validator (needs session config) |
| 409 | `PAYLOAD_MISMATCH` | dedupe |
| 409 | `STALE_SEQ` | stale check |
| 422 | `COMPILATION_FAILED` | compiler, only on `SESSION_START` / `RULES_UPDATE` |

Invalid (400) events change no state and do not take their seq's turn. A 422 **does** take its seq's turn.

---

## 14. Timing budget (8 s per request)

| Stage | Typical | Cap |
|---|---|---|
| Validation + dedupe | under 1 ms | |
| Waiting for a missing seq | 0 | 1.5 s per slot, hard cap about 6 s |
| Rule compile (cache miss) | 1-3 s | 5 s total, then fallback |
| Pipeline + features | few ms | |

If the LLM is slow, fall back to the deterministic parser **before** the timeout, not after.

---

## 15. Deployment and operations

- `Dockerfile`: `python:3.11-slim`, `pip install -r requirements.txt`, `CMD uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`.
- Hosts such as Render, Railway or Fly.io work. Pick one that **does not sleep** and supports a single always-on instance. The grader waits 90 s for `/health` before the first night, but cold starts **mid-night** destroy state.
- Environment variables: `LLM_API_KEY`, `LLM_MODEL`, `LLM_TIMEOUT_S`, `LOG_LEVEL`.
- Log one line per event (session, seq, type, decision, ms). No secrets in logs.
- Keep the GitHub repo **private until 10:00 PM, public by 10:05 PM**. After 10:00 PM: **no commits, no redeploys**.
- README must list the AI coding assistants used.

---

## 16. Testing strategy

| Layer | How |
|---|---|
| Night 0 | `tools/replay.py` replays every delivery in order (respecting the `ooo` wave: send seq 4 and 3 concurrently, 4 first) and diffs status and every graded field |
| Validation | One test per error code, plus a check that the seq is still usable afterwards |
| Ordering | Shuffle a night, drop events, send duplicates, delay a late copy by more than 4 s |
| Concurrency | 30 simultaneous withdrawals on one account; assert the balance never goes negative |
| Compiler | A bank of rule texts covering every row in 9.4 and every feature; assert the compiled JSON |
| Engine | Table tests for missing/type-mismatch semantics, including `not` over a missing fact |
| Features | One test per registry entry: boundary of the window (exactly `t-W`, exactly `t`), current-event-counts flag, missing key |
| Pipeline | Frozen account, insufficient funds (exact equality), capacity exhausted, freeze only on DECLINE, INTERNAL credit on approve and on LEGIT |
| Isolation | Two sessions with the same account ids run concurrently |

---

## 17. Assumptions and open questions

We could only work from the documents provided. These points are not fully specified, so each is isolated in one place for a quick change.

| # | Question | Current default | Where |
|---|---|---|---|
| Q1 | How are several matched rules merged into one decision and reason list? | Most severe decision wins; reasons in evaluation order, deduplicated | `engine.merge_outcomes` |
| Q2 | Does a duplicate with a different `received_at` count as the same payload? | Yes: `received_at` is ignored in the comparison | `session/store.py` |
| Q3 | Is a whole float such as `15000.0` a valid `amount`? | No: `INVALID_FIELD` | `validation.py` |
| Q4 | How long to wait when several consecutive seqs are missing? | 1.5 s per slot, hard cap about 6 s | `sequencer.py` |
| Q5 | Default ruleset after a failed `SESSION_START`? | Treat as `APPROVE` / `NONE` (the failed ruleset's own default is unknown to us) | `compiler.py` |

If Night 0 or any later clarification contradicts a default, change that single function.

---

## 18. Risks and mitigations

| Risk | Mitigation |
|---|---|
| LLM mistranslates a rule | Low temperature, schema + lint, retry with lint error, deterministic fallback, large test bank |
| LLM API down or slow during grading | Compile cache, fallback parser, per-rule timeouts |
| Process restart mid-night | Non-sleeping host; optional SQLite snapshot per processed event |
| Hidden spec corner (Q1-Q5) | Isolated functions, easy to flip |
| Python `bool`/`int` confusion | Central `is_number()` helper used by validator and engine |
| Event loop blocked | No sync network calls; no heavy loops |
| Forgetting to echo `facts` correctly | `facts` built from the compiled ruleset's referenced names, not from a hand list |
