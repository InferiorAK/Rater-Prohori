# Rater-Prohori: Features

> Real-time fraud rule engine for Byte City Bank, built for **RUET CSE Fest 2K27, Byte City AI Hackathon, Mission 01: Night Watch**.

This document lists **what the system does**, how each feature is verified, and which scoring dimension it earns marks in. For **how it is built**, see [ARCHITECTURE.md](./ARCHITECTURE.md).

**Priority legend:** **P0** = must work or we lose a lot of marks. **P1** = important. **P2** = stretch / polish.

---

## 1. Scoring map

| Dimension | Marks | Features that earn it |
|---|---:|---|
| Facts & features | 18 | F-30 to F-36 |
| Rule engine | 14 | F-20 to F-26 |
| Concurrency | 12 | F-40, F-41 |
| Out-of-order handling | 12 | F-10 to F-13 |
| Consequences (Taka) | 12 | F-20 to F-26, F-52 (plus every correct decision) |
| Ledger | 10 | F-50 to F-56 |
| Idempotency | 9 | F-14, F-15 |
| Validation | 7 | F-02 |
| Isolation | 6 | F-03 |
| **Total** | **100** | |

Marks per dimension = `marks x (checks passed / checks in that dimension)`. Every graded response field is one check: status or error code, `decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after`, and **each value inside `facts`**.

You are graded against **your own earlier answers**, so one mistake does not cascade into every later event.

---

## 2. API surface

### F-01 Health endpoint (P0)
- `GET /health` returns `200 {"status":"ok"}`.
- **Done when:** responds immediately, also right after a cold start.

### F-02 Strict request validation (P0, Validation)
- Hand-written validation with the exact codes below. FastAPI's automatic 422 is disabled.

| Status | Code | Trigger |
|---|---|---|
| 400 | `MALFORMED_JSON` | Body is not JSON, or not an object |
| 400 | `MISSING_FIELD` | Required field absent **or `null`** |
| 400 | `INVALID_FIELD` | Wrong type or impossible value (non-integer or non-positive `amount`, unknown `rail`, bad timestamp format, ...) |
| 400 | `UNKNOWN_TYPE` | `type` not one of the 14 event types |
| 400 | `UNKNOWN_SESSION` | No `SESSION_START` seen for that `session_id` |
| 400 | `UNKNOWN_ACCOUNT` | Money event `account_id`, or INTERNAL `counterparty.account_id`, not in `config.accounts` |
| 409 | `PAYLOAD_MISMATCH` | Known `seq` arrives with a different payload |
| 409 | `STALE_SEQ` | Event arrives after the night moved past its `seq` without it |
| 422 | `COMPILATION_FAILED` | Only for `SESSION_START` / `RULES_UPDATE` we cannot compile |

- **Done when:** an invalid event leaves **no trace**: nothing stored, the seq is still usable by a later valid event.
- Edge cases: `true` is not an integer; `memo` may be absent or `null`; `counterparty.first_seen` key is required but its value may be `null`; unknown extra fields are ignored.

### F-03 Per-night isolation (P0, Isolation)
- State is keyed by `session_id`. Nothing leaks between nights, even when two nights use the same account ids.
- **Done when:** two concurrent sessions with identical `A-` accounts never affect each other.

---

## 3. Delivery handling

### F-10 Reordering (P0, Out-of-order)
- Events are processed strictly in `seq` order, whatever order they arrive in.
- An early event waits (parked) until all earlier seqs are processed or given up.
- **Done when:** Night 0's wave `[4, 3]` produces the exact expected responses for both events.

### F-11 Gap timeout (P0, Out-of-order)
- Wait up to `config.gap_timeout_ms` (1500 ms) for a missing seq, then give up on that slot and continue. Never wait forever.
- **Done when:** a dropped event delays later events by about 1.5 s per missing slot and every request still answers well under 8 s.

### F-12 Late copies of dropped events (P0, Out-of-order)
- A copy that arrives after its slot was given up gets `409 STALE_SEQ` and has **no effect** on state or history.

### F-13 Lost events stay out of history (P1)
- Skipped, invalid and duplicate events are never part of the history that features read.
- An `ANALYST_VERDICT` pointing at a skipped, unprocessed or future seq has no money effect.

### F-14 Idempotent duplicates (P0, Idempotency)
- Same `seq`, same payload: return **exactly** the stored first response (same status, same body), even if the rules changed since.
- Includes duplicates of a `422`.

### F-15 Payload mismatch (P0, Idempotency)
- Same `seq`, different payload: `409 PAYLOAD_MISMATCH`, state unchanged.
- `received_at` is ignored when comparing payloads.

---

## 4. Rule engine

### F-20 Spoken-rule compiler (P0, Rule engine + Taka)
- Turns each rule's English `text` into `{when, then{decision, reason, freeze}, stop}`.
- Runs on `SESSION_START` and every `RULES_UPDATE`.
- Hybrid pipeline: LLM (structured output) → lint → retry → deterministic fallback → `422`.
- Results are cached by text hash.
- **Done when:** both P-03 rule sets compile to the exact JSON shown in the Rule Language document, and a bank of at least 40 hand-written phrasings compiles correctly.

### F-21 Wording conventions (P0)
Understands every convention in Rule Language §1.7:
- Boundaries: "X or more / at least X" (gte), "X or less / no more than X" (lte), "more than X" (gt), "less than X" (lt).
- Negation and missing: "is not equal to / is something other than" (neq), "it is not the case that ..." (not, over the whole group), "is missing or null".
- Lists: "is one of" / "is none of" (also for one element), "contains any of these, ignoring case".
- Empty lists and groups, with their stated truth value.
- Grouping: "both ... and ...", "either ... or ...", "all of these", "any one of these", "three things".
- Typed values: "the number 1", "the string "7000"", `true`, `false`, `null`.
- Quoted open-text values kept exactly, including case, spacing and Bangla.
- Plain-word enums: "sent by RTGS", "elderly customers", "aged 60 or more".

### F-22 Phrase → keyword linking (P0)
- Maps the desk's descriptive wording to exactly one keyword of the table (about 45 features, 8 built-in facts, about 35 event fields).
- "Outgoing payments" always means transfers, MFS cash-outs, card payments and bill payments.
- Chooses the keyword whose window, key, event types and "current event counts" flag all match.
- Concepts the table does not define (a "risk score", an unlisted window) become **missing facts**. Never invented, never a failure.

### F-23 Rule evaluation order (P0, Rule engine)
- Skip `enabled: false` rules entirely.
- Sort by `priority` ascending, ties by `id` ascending (codepoint).
- A matching `stop: true` rule ends evaluation. A non-matching stop rule changes nothing.
- No match: use the ruleset's `default` decision and reason.

### F-24 Exact leaf semantics (P0, Rule engine)
- Missing, `null`, or wrong-type fact makes the leaf **false** for every operator except `is_missing`. This includes `neq` and `not_in`. A surrounding `not` flips it to true.
- Booleans are never numbers.
- Empty `all` is true, empty `any` is false.
- `contains_any`: NFC normalisation plus lower-casing on both sides; empty-string element matches any present string.
- Numbers may exceed 32 bits.

### F-25 Outcome merging (P0, Rule engine)
- Several non-stop rules can match. Decision, `reason_codes` and `matched_rules` (in evaluation order) are produced by one isolated merge function. See ARCHITECTURE.md, Q1.

### F-26 Live ruleset swap (P0)
- `RULES_UPDATE` replaces the whole ruleset for the events **after it**.
- A failed compile leaves the previous ruleset in force. A failed `SESSION_START` compile leaves the night with no rules (default decision).
- **Done when:** Night 0 seq 6 is decided by `R-2` and not by `R-1`.

---

## 5. Facts and features

### F-30 Declarative feature registry (P0, Facts & features)
- All `f.*` features are defined as data (event types, key, window, include-current flag, aggregation, optional filter) and evaluated by one generic function.
- Parametrised families: `f.out_count_{10,15,20,25,30}m`, `f.out_sum_{15,30,60,90}m`, `f.failed_logins_{20,30,45,60}m`. Any other window is undefined, hence missing.

### F-31 Window arithmetic (P0)
- Window is `[t - W, t]` on `ts`, both ends included.
- "Minutes since" = whole minutes, rounded down.
- Tested at the exact boundaries.

### F-32 Key matching (P0)
- A past event counts only if it shares the feature's key (account, customer, card, device or payee account) with the current event.
- If the current event has no value at that key, the feature is `null`.

### F-33 Current-event flag (P0)
- Each feature either includes or excludes the current event, exactly as its table row says.

### F-34 Full-history visibility (P0)
- Features see **everything** processed earlier tonight, including events from before the `RULES_UPDATE` that first reads them, and events that were declined or held.
- History is always kept in full and computed at decision time.

### F-35 Built-in facts (P0)
- `account.balance`, `txn.hour` (Dhaka clock), `txn.geo_is_home`, `txn.amount_pct_of_monthly_avg` (`floor(amount x 100 / max(1, avg_monthly_out))`), `counterparty.is_new`, `counterparty.first_seen_days` (Dhaka calendar), `counterparty.confirmed_fraud`, `counterparty.mins_since_beneficiary_add`.

### F-36 `facts` in the response (P0, Facts & features)
- Echo the value of **every feature and built-in fact read by an enabled rule of the live ruleset**, `null` when missing.
- Never echo `event.*` fields, disabled rules' facts, or facts no rule reads.
- Only for events that reached the rule engine. Others may omit `facts` or send `{}`.
- Each value is graded separately.

---

## 6. Concurrency

### F-40 Atomic event processing (P0, Concurrency)
- Pipeline code runs synchronously inside one event loop, with no `await` between reading and writing state.
- **Done when:** 30 simultaneous withdrawals against one account never drive the balance below zero, and results match a sequential replay by seq.

### F-41 Many nights at once (P0, Concurrency)
- Several sessions are served in parallel from a single process without cross-talk or blocking.
- No blocking network calls on the event loop.

---

## 7. Money and ledger

### F-50 Money-in handling (P0, Ledger)
- `SALARY_CREDIT` and `REMITTANCE_IN`: credit the amount and respond `APPROVE` with `["NONE"]`. No rules run.
- Credits are applied **even to frozen accounts**.

### F-51 Pipeline order (P0, Ledger)
Frozen check, then funds check, then rules, then hold capacity, then freeze, then apply and store.
- `ACCOUNT_FROZEN` and `INSUFFICIENT_FUNDS` responses carry `matched_rules: []` and `actions: []`.
- Funds check is `balance < amount`. Equal amounts pass.

### F-52 Decision effects (P0, Ledger + Taka)
- `APPROVE` debits. `HOLD` reserves (lowers the available balance). `DECLINE` changes nothing.
- `balance_after` = available balance of the event's own account after the event.
- Approved INTERNAL transfers credit the receiver immediately; held ones credit only after a LEGIT verdict.

### F-53 Hold capacity (P0, Ledger)
- At most `hold_capacity_per_hour` final HOLDs per Dhaka clock hour (by the held event's `ts`).
- Over capacity: decision becomes `APPROVE`, reason `["HOLD_CAPACITY_EXCEEDED"]`, `matched_rules` unchanged.
- Capacity is never returned, not even when a hold is resolved. A HOLD converted to APPROVE does not use capacity.

### F-54 Freeze (P0, Ledger)
- Final `DECLINE` plus any matched DECLINE rule with `freeze: true`: `actions = [{"type":"FREEZE","account_id":...}]` and the account is frozen for the rest of the night.
- Later money-out events from that account are declined with `ACCOUNT_FROZEN`.

### F-55 Analyst verdicts (P0, Ledger)
- On an **open HOLD**: `FRAUD` releases the reserved amount; `LEGIT` captures it (and credits the receiver on INTERNAL).
- Any other case: no money effect (not a HOLD, already resolved, never processed, skipped, future, non-money event).
- Response is always the plain ACK.

### F-56 Confirmed-fraud payees (P0, Facts + Ledger)
- A `FRAUD` verdict on a processed TRANSFER marks its payee as a fraudster, **whatever we decided about that transfer**.
- From then on `counterparty.confirmed_fraud` is `true` for every transfer to that payee. Repeats change nothing.

---

## 8. Responses

### F-60 Standard ACK (P0)
`{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}` for every non-money event, including `SESSION_START`, `SESSION_END` and `RULES_UPDATE`. Non-money events are still recorded in history.

### F-61 Money-event response (P0)
`decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after`, `explanation`, plus `facts` when the engine ran.

### F-62 Explanation text (P2)
Short, faithful, human-readable: `HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: ...`. Not scored.

---

## 9. Reliability and delivery

### F-70 Deploy (P0)
- Public HTTPS URL, single worker, no sleeping, up through 12 Dec 10:00 PM.
- `/health` ready within the 90 s grace period.

### F-71 Replay harness (P0)
- `tools/replay.py` replays `Night_Watch_Night_0.json` against a local or deployed URL and diffs status and every graded field. Respects the out-of-order wave.

### F-72 Chaos harness (P1)
- `tools/chaos.py`: shuffles, duplicates, drops events, sends bursts of 30, and checks the invariants (no negative balance, identical duplicate responses).

### F-73 LLM resilience (P1)
- Compile cache, per-rule timeout, retry with lint feedback, deterministic fallback so the service still works if the LLM API is down.

### F-74 Crash safety (P2)
- Optional write-through SQLite snapshot of each session so a restart can resume a live night.

### F-75 Submission package (P0)
- Base URL, GitHub repo (private until 10:00 PM, public by 10:05 PM), explanation video.
- README lists every AI coding assistant used. Every team member can explain the code.

---

## 10. Out of scope

- Any frontend or dashboard (explicitly not judged).
- Real SIEM or log storage. Plain console logs are enough.
- Callbacks, polling endpoints or anything the service must call out to (none exist).
- Persisting anything across nights.
- Inventing fraud checks beyond the live rules. The spec says to enforce the text exactly, even when it looks like a mistake.

---

## 11. Build checklist (4-hour order)

- [ ] F-01, F-02: skeleton, `/health`, validator, error handler
- [ ] F-03, F-10 to F-15: sessions, sequencer, gap timer, dedupe
- [ ] F-50 to F-56: money pipeline and ledger (verdicts, freeze, capacity)
- [ ] F-30 to F-36: feature registry, built-ins, `facts` output
- [ ] F-23, F-24, F-25: rule engine with exact leaf semantics
- [ ] F-20 to F-22, F-26: compiler (LLM + lint + fallback), live swap
- [ ] F-71: replay Night 0 until every field matches
- [ ] F-40, F-41, F-72: concurrency and chaos tests
- [ ] F-70: deploy early, re-run replay against the live URL
- [ ] F-75: README (with AI tools list), video, submit before 10:00 PM

---

## 12. Night 0 acceptance (P-03)

The practice night must match exactly:

| seq | Event | Expected |
|---|---|---|
| 1 | SESSION_START | ACK |
| 2 | LOGIN (failed) at 22:40 | ACK |
| 4 then 3 | SIM_SWAP at 23:05, failed LOGIN at 23:03 (arrive swapped) | ACK, ACK |
| 5 | RULES_UPDATE R-2 | ACK |
| 6 | TRANSFER 15000 to new payee at 23:20 | `HOLD`, `["ACCOUNT_TAKEOVER"]`, matched `["R-ATO-03"]`, `balance_after: 65000`, facts `f.mins_since_sim_swap=15`, `counterparty.is_new=true`, `f.out_count_10m=0`, `f.failed_logins_45m=2` |
| 7 | SESSION_END | ACK |

Why seq 6 is a HOLD: R-ATO-02 needs amount of at least 50000 **or** at least 1 outgoing payment in the last 10 minutes. Neither is true, so it does not match. R-ATO-03 needs 2 or more failed logins in 45 minutes (there are 2) and a SIM swap 60 minutes ago or less (15), so it matches and holds.
