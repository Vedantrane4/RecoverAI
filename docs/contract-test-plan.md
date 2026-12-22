# Contract test plan (redacted)

Status: P0 plan. No live TMS call has been made yet. Nothing here is a measured result.
All fixtures referenced below are synthetic. No pilot record, phone number, address,
name or key appears in this document or in committed tests.

## 1. Destinations and credentials

| Rule | Where enforced | Test |
|---|---|---|
| TMS base must be `https://d2fx6o52qv8n2b.cloudfront.net` (task statement). The host named in the pack README is never contacted. | `app/config.py` `ALLOWED_TMS_HOSTS`, `app/tms/destinations.py` | `test_config.py::test_tms_base_url_must_be_allowlisted`, `test_infrastructure.py::test_build_tms_url_*` (P0, passing) |
| Callers pass `/v1/...` paths only; AWBs are encoded as one path segment. | `build_tms_url`, `path_segment` | P0, passing |
| Keys are per tenant and sent only as `Authorization: Bearer`. Never logged, never sent to the browser. | P1 client, P3 session store | P1: captured-log canary test. P3: browser payload scan. |
| Sandbox tenant creation (`POST /v1/sandbox/tenants`) runs only from an explicit live setup command, never at app start. | P1 CLI | P1: test that app startup issues zero TMS calls. |

## 2. Field names to confirm against a private sandbox tenant (P1, live)

**P1 update:** read shapes are confirmed and the fake now matches them; see `docs/tms-contract.md`.
Write responses, write timeline events, idempotency replay and webhook payloads remain open for P2.
The table below is the original P0 plan.

| Route | Assumed in fake | Confirm |
|---|---|---|
| `GET /v1/ndr?status=open&page=&per_page=50` | `{"data":[...], "page", "next_page"}` | List key name, NDR id field, `attempted_at` format/timezone, `reason_code`, language field, `next_page` type. |
| `GET /v1/shipments/{awb}` | shipment object with `timeline` list | Timeline event names and timestamps for each write type; how a re-attempt appears. |
| `GET /v1/pincodes/{pin}` | `{"pincode","serviceable"}` | Field names, behaviour for 5-digit or unknown PINs. |
| `POST .../reattempt`, `/address`, `/payment-mode`, `/rto`, `/opt-out` | 200 + `{"status":"accepted"}` | Success status codes, response body, accepted `rto.reason` values, Idempotency-Key replay behaviour (same key + same body, same key + different body). |
| Errors | `401`, `404`, `422` JSON | 429 `Retry-After` format, 5xx shapes. |

## 3. Integration behaviour (P1, fake TMS, CI)

| Fault | Expected evidence |
|---|---|
| Page 2 returns 500 once | Retry page 2; all IDs kept; no duplicate opening. |
| Repeated `next_page` | Loop stops; alert with safe cursor reference. |
| 31 simultaneous calls on one key | Call 31 waits; another key keeps its own budget (30 / rolling 60 s, retries and reads included). |
| 429 with Retry-After | Waits at least the required time (challenge 25). |
| Webhook dropped / out of order after poll | Next poll discovers it once; no duplicate conversation (challenge 26). |
| Same AWB, two keys | Separate tenants, transcripts, budgets, operations (challenge 11). |

## 4. Write-back ledger (P2)

Lost response after commit + restart → remote effects = 1, distinct keys = 1, success messages = 1
(challenge 01). Concurrent "yes" → one operation (02). Old matching slot is not proof (27).
Disconnect before commit, delayed visibility, competing operator update.

## 5. Evaluator contract (P3)

Exact shapes from playbook page 6:

```
POST /api/eval/conversations          {"awb","tms_api_key"}  -> {"conversation_id": str, "messages": [{"text"}]}
POST /api/eval/conversations/{id}/messages   {"text"}         -> {"messages": [{"text"}]}
```

Tests: flag off → both 404; flag on → exact method/path/keys; unknown AWB; invalid key with no
fallback tenant (28); expired ID; concurrent sends; restart; two keys same AWB; completed replies only
(never a job ID or 202); remote state checked right after the final turn.

## 6. Behaviour and safety (P4–P6)

`tests/challenges.csv` rows 03–10, 12–24, 29–32 become executable integration tests in the phase
that owns the behaviour (dates and PINs P4; STOP, reminder, canaries P5; takeover P6). Every unsafe
path asserts zero outbound mutations on the fake TMS call log.

## 7. Pilot input counts (P0, reproduced locally)

Aggregates only, from `python tools/audit.py <private dir>`. Dataset facts, not agent performance.

| Measure | Count |
|---|---|
| NDR events / brands | 2,000 / 10 |
| Reasons | CUSTOMER_NOT_REACHABLE 757, ADDRESS_ISSUE 462, FUTURE_DELIVERY_REQUESTED 270, CUSTOMER_REFUSED 266, COD_NOT_READY 245 |
| Preferred language | hi 675, missing 613, en 452, ta 260 |
| Labelled conversations / brands | 300 / 5 |
| Conversation languages | en 94, hinglish 88, hi 69, ta 49 |
| Gold actions | reattempt 97, address_update 55, prepaid 31, rto 26, no_reply 21, close_politely 20, redirect 18, no_promise 17, opt_out 15 |
| Distinct customer-turn sequences | 130 |
| PIN correction cases | 11 |

All counts match playbook page 4 and the label table on page 17.
