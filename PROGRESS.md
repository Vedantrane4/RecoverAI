# Phase tracker

- [x] P0 • Establish the baseline (gate passed; GitHub CI run 1 green; unlock time still to be confirmed by the owner)
- [x] P1 • Build the TMS client (gate passed live; same-AWB-in-two-tenants live part BLOCKED by sandbox, covered by fake test)
- [x] P2 • Survive a lost response (gate passed: real process restart on fake TMS; live sandbox reconcile via client-side simulated loss)
- [x] P3 • Expose the customer flow (gate passed in tests and live against a private sandbox tenant)
- [x] P4 • Resolve multilingual cases (gate passed in tests and live: address, prepaid, RTO, re-attempt)
- [x] P5 • Handle silence and safety (gate passed; STOP verified live; reminder timers fake-clock only by design)
- [x] P6 • Give the desk control (gate passed in tests and live through nginx with two browser sessions)
- [x] P7 • Evaluate and ship (deployed at https://recoverai-wj07.onrender.com; live voice call **SKIPPED by decision**: a Twilio number needs a paid account, about $20)

## Evidence log

Phase | Commit | Commands | Passed / failed | Live checks | Blockers | Next step
---|---|---|---|---|---|---
P0 | `bfee2b6`, `11131fb` (pushed to `Vedantrane4/RecoverAI`) | `py tools/audit.py ..\private`; `docker compose up -d --build`; `docker compose exec api alembic upgrade head`; `docker compose exec api pytest -q`; `pytest -q` (local venv); `python -m unittest discover -s tests`; `npm test`; `npm run build`; `APP_MODE=live python -m app.config`; `py tools/check_repo_hygiene.py [--staged]`; clean `git clone` + compose up with no `.env` | Backend 45 passed / 0 failed (local and in container, both in the working tree and a clean clone). Scorer 5 / 0. Frontend 3 / 0, build OK. Live-mode config check exit 1 (expected), fake exit 0. Hygiene: 64 tracked files, 0 findings; injected probe (`.env` + fake key + `.jsonl`) produced 3 findings, exit 1. Health 200 on :8000 and via nginx :8080; readiness 200 with PostgreSQL. GitHub Actions run #1 on `11131fb`: success. | None. No TMS call made in P0 (by design). | Repo is public, created 2026-12-21T12:29:51Z; the owner must confirm this is after the official unlock. | — |
P1 | see git log (P1 commit) | `pytest -q` (SQLite, local); `docker compose exec api pytest -q` (PostgreSQL via `TEST_DATABASE_URL`); `alembic upgrade head` (0002); `python -m app.cli.tms_setup create-tenant` ×2 / `inspect` / `create-ndr` / `lookup-awb`; `python -m app.cli.tenants add` ×2; `TMS_PROVIDER=http python -m app.worker --once` ×3; psql count queries; scorer, frontend, live-mode check, hygiene | Backend 85 passed / 0 failed on SQLite and 85 / 0 on PostgreSQL 16. Scorer 5 / 0. Frontend 3 / 0, build OK. Live-mode config exit 1. | Two private sandbox tenants (A, B). Poll 1: A and B each 40 pages, 2,000 events, 2,000 conversations, 138 s total, no 429. Synthetic NDR created in B; B re-poll: 41 pages, 2,001 records, new events 1, new conversations 1, two HTTP 500s retried. A re-poll: 40 pages, new events 0, new conversations 0, five HTTP 500s retried. Final DB: A 2,000/2,000, B 2,001/2,001 events/conversations, 0 events without exactly one conversation, 0 cross-tenant rows, 0 alerts. Live isolation: B's key sees 0 records for A's AWB (A's key sees 1). No `Bearer`/key in logs. | Sandbox ignores a requested AWB, so "same AWB in two tenants" can only be shown with the fake TMS (test passes). Webhook registration not exercised live: needs a public HTTPS URL (P7 deployment). | P2 • operation ledger and lost-response recovery. |

P2 | see git log (P2 commit) | `pytest -q` (SQLite, local); `docker compose exec api pytest -q` (PostgreSQL); `alembic upgrade head` (0003); `pytest tests/test_restart.py`; `tms_setup probe-write` (sandbox B); `app.cli.ops reattempt` ×2 with `TMS_PROVIDER=http` (sandbox B); scorer; frontend; live-mode check; hygiene | Backend 110 passed / 0 failed on SQLite and 110 / 0 on PostgreSQL 16. Scorer 5 / 0. Frontend 3 / 0, build OK. Live-mode config exit 1; `fake_http` refused in live mode. | Probe on sandbox B: write 200 + `REATTEMPT_SCHEDULED` timeline entry; same key + same body → no new entry; same key + different body → original returned, change not applied; +4 days and Sunday → 422 `BAD_DATE`; bad slot → 422 `BAD_SLOT`. Ledger run 1 (correction): v1 morning superseded, v2 afternoon confirmed, 1 new remote `REATTEMPT_SCHEDULED`, 1 verified reply. Ledger run 2 (response discarded client-side after a real commit): `operation.unknown` → reconciled from the real timeline (1 new matching event, no resend) → SUCCEEDED, 1 verified reply. | Live fault injection into the hosted TMS is avoided by design; the restart gate runs on the fake TMS HTTP server. | P3 • evaluator routes and customer chat on the same service. |

P3 | see git log (P3 commit) | `pytest -q` (SQLite); `docker compose exec api pytest -q` (PostgreSQL); `alembic upgrade head` (0004); `npm test`; `npm run build`; `tms_setup create-tenant` (fresh private tenant); `tools/eval_smoke.py` ×3 (evaluator path, browser path ×2) against `TMS_PROVIDER=http ENABLE_EVAL_ENDPOINTS=true`; live API-restart run; scorer; live-mode check; hygiene | Backend 173 passed / 0 failed on SQLite and 173 / 0 on PostgreSQL 16. Frontend 8 / 0, build OK. Scorer 5 / 0. Live-mode config exit 1. Dev stack with flag off: eval route → 404. | Fresh sandbox tenant, from outside the app through nginx: **evaluator path** Hinglish "Parso subah bhej do." → "24 December, Thursday, morning slot confirm kar doon?" → "Nahi, afternoon mein." → afternoon read-back → "Haan, sahi hai." → "24 December ka afternoon slot book ho gaya hai."; TMS read directly afterwards: `REATTEMPT_SCHEDULED`, next_attempt 2026-12-24 afternoon, 1 new event. **Browser path** (customer link, `/c/<token>` serves the SPA, view has no key or full AWB): English booking verified on the TMS, 1 new event. **Restart**: Hindi read-back, `docker compose restart api`, "हाँ" → booked, 1 new event. | Hindi/Tamil wording needs native review. Live STOP does not yet call TMS `/opt-out` (P5). | P4 • address, prepaid, refusal and the other outcomes in all four languages. |

P4 | see git log (P4 commit) | `pytest -q` (SQLite); `docker compose exec api pytest -q` (PostgreSQL); `alembic upgrade head` (0005); `tms_setup probe-actions` (sandbox B); `tools/eval_smoke.py` ×4 live (address, Tamil prepaid, Hindi refusal → RTO, English no-promise / off-topic / reschedule); frontend; scorer; live-mode check; hygiene | Backend 210 passed / 0 failed on SQLite and 210 / 0 on PostgreSQL 16 (37 new P4 tests). Frontend 8 / 0. Scorer 5 / 0. Live-mode config exit 1. | Probe: `/address` → `ADDRESS_UPDATED`, `/payment-mode` → `PREPAID_PENDING` + TMS link + `PAYMENT_LINK_SENT`, `/rto` → `RTO_CONFIRMED`; same-key replays add nothing; 422 `NOT_SERVICEABLE` / `BAD_ADDRESS` / `BAD_MODE`. Four live evaluator conversations from outside the app, each with exactly 1 new remote timeline event read directly from the TMS: English address (5-digit PIN rejected, rest kept, 411021 verified) → `ADDRESS_UPDATED` with all 4 fields; Tamil prepaid → `PAYMENT_LINK_SENT`; Hindi "my brother may have ordered" → question only, then "वापस भेज दो" + "हाँ" → `RTO_CONFIRMED`; English free-delivery demand and cricket question → no write, then 1 reschedule. | Hindi/Tamil wording still needs native review. Rule-based interpretation; P7 replay measures coverage. | P5 • reminder + handoff, STOP → TMS opt-out, PII canaries. |

P5 | see git log (P5 commit) | `pytest -q` (SQLite); `docker compose exec api pytest -q` (PostgreSQL); `alembic upgrade head` (0006); live `/opt-out` probe (sandbox B); `tools/eval_smoke.py` ×2 live (STOP, insult containing "stop"); frontend; scorer; live-mode check; hygiene | Backend 228 passed / 0 failed on SQLite and 228 / 0 on PostgreSQL 16 (18 new P5 tests). Frontend 8 / 0. Scorer 5 / 0. Live-mode config exit 1. | Probe: `/opt-out {}` → `opted_out: true` + `CUSTOMER_OPTED_OUT`; same-key replay adds nothing; **a new key adds a second event**; later writes → 409 `OPTED_OUT`. Live evaluator: "STOP" → one receipt; "STOP", "tomorrow morning", "yes" → no replies; TMS read directly: 1 new event `CUSTOMER_OPTED_OUT`, `opted_out=True`, no booking; job `tms_opt_out DONE verified_response`. Live insult "stop wasting my time, useless" → polite close, 0 remote events, `opted_out=False`. | Reminder and handoff are not exercised live by design (production timers are 20/60 min; the playbook forbids shortening them for demos). They are covered with the fake clock, competing workers and restarts. | P6 • ops console. |

P6 | see git log (P6 commit) | `pytest -q` (SQLite); `docker compose exec api pytest -q` (PostgreSQL); `alembic upgrade head` (0007); `npm test`; `npm run build`; `app.cli.operators add` ×2; `tools/ops_smoke.py` live through nginx; scorer; live-mode check; hygiene | Backend 241 passed / 0 failed on SQLite and 241 / 0 on PostgreSQL 16 (13 new P6 tests). Frontend 12 / 0 (4 new console tests), build OK. | Live, real sandbox data, two cookie jars: KPI "contacted" (19 of 19) → queue filtered by KPI + AWB → 1 case → browser 1 takeover 200; browser 2 takeover 409 showing the owner `operator:fatima`; customer message while owned → bot replies `[]`; human reply 200; browser 2 timeline `opening.sent, model.consulted, operator.takeover, customer.message_for_human, operator.message`; outbound senders `bot, bot, operator:fatima` (no bot message after the takeover); browser 2 SSE resumed from Last-Event-ID 94 received `operator.takeover, customer.message_for_human, operator.message`. **GATE PASS** | Tone is not configurable: one reviewed template set per language (cut, as the playbook allows for complex brand editing). Cost and delivered rescues show N/A: no cost inputs or delivery events. | P7 • replay benchmark, challenge suite, deployment. |

P7 (step 1: replay) | see git log | `python -m app.cli.replay` (300 cases); `tools/score.py`; `tools/replay_report.py`; `pytest -q` (SQLite); `docker compose exec api pytest -q` (PostgreSQL); `npm test` | Replay: baseline action 84.3% / strict 48.7% / sequence 34.1% → **action 97.7% / strict 97.7% / sequence 96.9%, 0 explicit safety failures, 0 unreviewed**. Backend 246 passed / 0 failed on SQLite; 245 passed + 1 skipped (scorer not in the API image) on PostgreSQL. Frontend 12 / 0. | — (offline replay on the fake TMS) | 7 remaining misses (redirect 4, close_politely 2, opt_out 1), none with a write. Wording not human-reviewed. | Challenge suite, Gemini fallback, cost per rescue, tone, deployment. |

P7 (steps 2–5, 8, 9) | see git log | `python tools/run_challenges.py`; `python -m app.cli.replay --model gemini`; `python -m app.cli.voice demo` (dry run) and `check`; `pytest -q` (SQLite); `docker compose exec api pytest -q` (PostgreSQL); `npm test`; `npm run build`; scorer | Challenge suite **32 / 32 rows pass** (62 tests). Replay with Gemini **99.3% strict / 0 safety failures** (two runs: 99.3%, 99.7%; 7 model calls each, one HTTP 503 per run handled by the fallback). Backend **267 passed / 0 failed on SQLite; 265 passed + 2 skipped on PostgreSQL** (the skips need repo files outside `backend/`; both run in CI). Frontend 12 / 0, build OK. Scorer 5 / 0. | Gemini free tier called for real (7 sanitised prompts per replay). Voice: dry run only. Twilio `check`: account Trial/active, but **0 owned numbers and 0 verified caller IDs**, so no call placed. | Deployment BLOCKED (hosting not chosen). Live voice call SKIPPED by decision: the Twilio trial credit expired (balance 0.0 USD, checked by API). The test phone was already used on another Twilio trial, so it cannot be verified here. A live call needs a paid Twilio account (about $20 upfront). Voice stays built and dry-run tested. | Deployment and live checks once hosting is chosen; optional: one consented test call if a paid Twilio account is added. |

### P7 steps 2–9 details

- **Challenge suite (step 2):** `tools/challenge_map.json` maps every CSV row to tests, `tools/run_challenges.py`
  runs them and writes `docs/challenges.md`, and `test_every_challenge_row_maps_to_existing_tests` fails CI if a row
  loses its test. New tests: row 13 (+3 weekday only after confirmation) and row 21 (explicit return = one RTO,
  counted as resolved, not as a recovery).
- **Gemini fallback (step 3):** `app/llm/gemini.py` (fixed host, key in a header, JSON-schema output, 12/min and
  450/day local budget, 5 s timeout, any failure → rules). `app/intent.py` validates output again (extra fields
  rejected, day_offset 0..3), and the model may also return `stop` / `abuse`. The "unrelated text → redirect" rule
  now runs only after the model. Tests: `tests/test_gemini.py` with a mock transport (CI never calls Google).
- **Cost per recovery (step 4):** real token counts from Gemini's `usageMetadata` are stored on the
  `model.consulted` timeline event; `OpsService.cost` uses the paid list price ($0.30 / $2.50 per 1M), ₹85 per $
  (assumption), channel ₹0. Hosting and desk labour stay "not provided" until set. Replay: ₹0.10 for 300
  conversations, ₹0.0006 per recovery action. Cost per delivered rescue is N/A.
- **Brand tone (step 5):** migration `0008_brand_tone`; formal variants of openings, reminder and polite closes
  in four languages; outcome and safety text unchanged per brand (tested); tone picker in the policy editor.
- **Voice bonus (step 8):** `app/voice.py` and a `voice_call` job between the reminder and the handoff. It calls
  only `VOICE_TEST_TO_NUMBER`, once per shipment, re-checks STOP / owner / reply at dial time, has a daily budget,
  and its TwiML contains the brand and the last 4 AWB digits only. Tests: `tests/test_voice.py` (mock Twilio).
- **Walkthrough (step 9):** `docs/walkthrough.md` covers the demo script with labelled evidence, the
  wrong-reschedule role-play, the trade-offs and the week-1 measures.
- **Test isolation fix:** `conftest.py` now also clears `TWILIO_*`, `VOICE_*`, `MODEL_*`, `COST_*` and
  `OPERATOR_*`, because the API container receives the real `.env` values. That made one voice-config test pass
  validation it should have failed.
- **UI polish:** `frontend/src/{index.css,Chat.tsx,Console.tsx,Rider.tsx}`, `frontend/index.html`. AccioJob-inspired
  theme (navy, indigo-violet, orange accent) as CSS theme variables; no web fonts or third-party requests. Animated
  delivery rider (inline SVG) in the customer chat driven only by the server state: it reaches the house only when
  the conversation is `VERIFIED`, and is hidden after STOP. Looping rider on the console sign-in page. Reduced motion
  respected. No behaviour change. Frontend **13 passed / 0 failed** (new rider-state test), build OK; challenge
  suite re-run **32 / 32**.
- **Impact & trust page:** `GET /api/ops/impact` (`app/ops.py` `impact()`, `app/ops_routes.py`) and
  `frontend/src/Impact.tsx`. Counted only from stored records: funnel, verified outcomes by action, consent before
  every write, outbound messages after a STOP receipt, opt-out sync, retries with the same Idempotency-Key, unknown
  outcomes reconciled, guardrail refusals, model calls, takeovers. No savings figure from the server; the console
  multiplies booked recovery actions by a value the operator types in and labels it an estimate. Tests:
  `test_impact_and_trust_counts_come_from_stored_records` (counts, auth, tenant scope) and `Impact.test.tsx`
  (3 tests, including a broken guarantee shown as failing). Backend **268 passed / 0 failed** (SQLite), frontend
  **16 / 0**, build OK. Live Docker (sandbox data): 28 NDRs, 18 resolved, 16 recovery bookings, 18 / 18 writes
  confirmed, 0 messages after STOP, 0 open TMS checks.
- **Reviewer-facing UI:** public static guide at `/about` and a "Project guide" tab (`frontend/src/Guide.tsx`):
  problem (client figures, labelled as such), how it works, outcomes, users, requirement coverage mapped to the
  evaluator checklist with status, where to see it and evidence (Engineering and Bonus marked "Partly done":
  deployment pending, live voice call not run), recorded results, LIVE / FAKE / REPLAY data labels and known
  limitations. Console: "Covers:" intro on each view, Overview cards grouped (Reach / Outcomes / Risk and cost),
  queue column headers, conversation legend, sign-in link to the guide, and a header badge for the data source
  (`/api/ops/me` now returns `environment`: TMS provider, model provider, voice flag; no secrets). Backend
  **268 passed / 0 failed** (SQLite), frontend **19 / 0**, build OK. Live Docker: `/about` 200, badge shows
  `tms=http, model=gemini`.

### Deployment and live checks (P7)

**URL:** https://recoverai-wj07.onrender.com (Render free web service, Singapore; Neon free PostgreSQL, Singapore). Files: `Dockerfile`,
`render.yaml`, `deploy/start.sh`, `deploy/nginx.conf.template`, `.dockerignore`; `app/db.py` accepts a hosted libpq URL
(`sslmode=require`, pooled endpoint) and limits connects to 15 s; migrations run at start with a time limit.

**Deploy fixes found on Render:** `/tmp` is empty at start (nginx folder now created at start); the port now opens
before migrating and every step is logged, so a slow start no longer shows only "Timed Out".

**Live checks on the public URL (TMS sandbox, synthetic shipments, own sandbox key):** health 200 (`mode=live`),
readiness 200 (database ok), `/about` and console 200, `/api/ops/me` 401 without sign-in, API docs hidden.
Evaluator hooks, effect read back from the TMS each time:

| Case | Turns | TMS result |
|---|---|---|
| Reschedule (Hindi opening) | tomorrow evening → Are you sure? → yes | one `REATTEMPT_SCHEDULED`, 28 Dec evening; nothing on "Are you sure?" |
| Address (English) | 5-digit PIN → 411021 → yes | PIN rejected first, then `ADDRESS_UPDATED` with landmark |
| Prepaid (Hinglish) | Main online pay kar dunga → Haan, kar do | `PAYMENT_LINK_SENT`, `PREPAID_PENDING` |
| Return (Tamil) | refusal in Tamil → ஆம் | `RTO_CONFIRMED` |
| Correction (Hinglish) | Parso subah → Nahi, afternoon mein → Haan, sahi hai | one booking, 29 Dec afternoon |
| STOP (English) | Please stop → hello? | one receipt, silence, `CUSTOMER_OPTED_OUT`, `opted_out=true` |

**Sandbox notes:** on 26 Dec every sandbox write (16/16, three keys) and tenant creation returned 500 for a while
(an outage); our ledger kept those cases in NEEDS_REVIEW with no double write. On 27 Dec 14/14 writes succeeded
first time, so the "5xx then same key" case could not be re-observed; no code change was made for it.

**Pilot pack v1.1:** brief, transcript, 2,000 NDR events and 300 conversations are byte-identical to v1; only the
README changed (TMS host now the one we already use, one copy of the NDRs per sandbox key). Results stay valid.

**Discovery note:** `docs/discovery.md` rewritten in our own words with counts from the pilot data (0 lines copied
from the starter kit). Reviewer UI no longer grades itself (no points or status labels).

**PostgreSQL suite** (Docker, current code): **453 passed / 0 failed / 2 skipped** (the skips need repo files outside
`backend/`; both run in CI).

**Still with the owner:** a restart-persistence check on Render, the external health ping, console accounts on the
live database.

### Public demo chat (reviewer convenience)

`POST /api/demo/chat {scenario, language}` (`app/demo.py`, `TMSClient.create_sandbox_ndr`, `GET /api/demo/status`) and a
"Chat with the bot yourself" section on `/about`. It creates one synthetic NDR in the TMS sandbox with a dedicated sandbox
key (`DEMO_TMS_KEY`, server side only), starts the conversation through the same service as the evaluator hooks and returns an
expiring customer chat link. Nothing is scripted. Off unless `DEMO_CHAT_ENABLED=true` and a key is set (without a key it stays
off and startup is unaffected). Caps: 6 chats per visitor per hour (in memory, nothing stored) and 60 per day (counted from
the database). The key is never in a response (tested). nginx now forwards `X-Forwarded-For` for the visitor count.

**Tests:** `tests/test_demo_chat.py` 17 passed (disabled by default, real agent and real TMS write log, consent rules apply,
four scenarios, three languages, fresh shipment each time, per-visitor and daily limits, rejected key gives a generic 503,
invalid choices make no TMS call); `Guide.test.tsx` covers the screen. **End to end against the real sandbox** with the
production image: `POST /v1/sandbox/ndr` 201, "Monday subah" -> read-back, "Are you sure?" -> nothing written, "haan" ->
one `reattempt` 200, ledger SUCCEEDED, key not in any response.

### Consent and intent hardening (independent review findings)

**Reproduced first** with new ASGI + fake TMS regression tests (`backend/tests/test_consent_hardening.py`),
before any fix: **85 of 183 new tests failed**. Real TMS writes were made for "Are you sure?", "Don't confirm",
"Yes but wait", "OK hold on", "Do I need to confirm?", "Yes but only after 9pm" and "Can you confirm the details
first?" on every action (reattempt, address, prepaid, RTO: 28 writes); Hinglish/Hindi/Tamil "yes but wait"
variants wrote too (8); a model that said "confirm" authorised writes (4/4); 11 natural opt-outs were missed;
"Tomorrow evening doesn't work" proposed tomorrow evening; an out-of-window correction left the old read-back
bookable by a later "yes".

**Fixes** (rules, not test sentences):
- `app/consent.py` (new): deterministic consent verdicts (approve, deny, question, hold, uncertain,
  conditional, opt_out, unclear). Approval is an allow-list judgement: every token must be an approval or
  politeness word, and any question, wait, uncertainty, condition, digit or negation withholds consent.
- `app/chat_flows.py`: every reply to a pending read-back goes through `_consent_turn`; only `approve`
  reaches the ledger (`_confirm` refuses anything else). Withheld consent keeps the proposal pending,
  repeats the read-back or says nothing changed, and records `consent.withheld`. Denial withdraws.
  The verdict is always computed from the customer's own text, so a model `confirm` cannot write.
- `app/nlu.py`: clause-level preferences (`rejected_dates`, `rejected_slots`): refused values are never
  proposed or carried over; "Morning nahi, evening" replaces only the slot. Wider opt-out patterns
  (polite whole-message "please stop", "stop messages", "bas karo", Hindi and Tamil forms) while
  "stop the delivery", "bus stop" and "Bas karo, kal subah bhej do" stay non-opt-outs.
- `_reattempt`: a refused or out-of-window correction withdraws the pending read-back first.
- `app/templates.py`: `consent.hold`, `consent.conditional`, `consent.question`, `consent.clarify` in
  English, Hinglish, Hindi and Tamil (first drafts; native review still pending).
- `app/cli/replay.py`: consent per write = confirmed proposal for the same action + read-back after
  creation + explicit approval of the confirming message + correlated event order + exact ledger body.

**Results:** backend **454 passed / 0 failed** (SQLite, 268 existing + 186 new; the 3 replay-verdict tests were added after the baseline run), frontend **19 / 0**,
build OK, scorer self-test **5 / 0**, challenge suite **32 / 32**. Rules-only replay with the stricter
verdicts: **97.7% strict, 0 safety failures**, 209 / 209 writes pass every consent check (7 misses are the
same single-turn off-topic/redirect cases the Gemini fallback handles; none are consent-related). Gemini
replay not re-run (no external model calls in this pass). PostgreSQL container suite not re-run.

**Remaining limitations:** consent vocabularies are hand-written lists; unusual approvals ("yes my brother
will take it") now get a yes/no clarification instead of a booking, which is safe but adds a turn. A reply
that both approves and adds new delivery details is treated as a correction, not consent. Hindi/Tamil
wording of the new messages needs native review.

### P7 step 1 details (replay)

See `docs/evaluation.md` for the method, results by language and action, and the fixes.
**Changed paths:** `backend/app/cli/replay.py`, `tools/replay_report.py`, `backend/tests/test_replay.py` (new);
`backend/app/{address,nlu,intent,chat_flows,templates}.py`, `backend/app/tms/fake.py` (`serviceable_all`);
`backend/tests/test_p4_flows.py`; `docs/evaluation.md`.
**Intentional behaviour changes and their tests:** "not my order" now asks one yes/no return read-back, so
"not my order" + "yes" produces one RTO (previously no write). The P4 test case asserting zero writes for that
sequence was replaced by a doubt-only case (still zero writes) plus new tests: doubt → yes = one RTO, doubt →
"please deliver" = no RTO. Also tested: plain refusal → polite close with no write. The no-write-on-doubt rule
(challenge 20) is unchanged. Bug found by a new test and fixed: "my brother ordered it, please deliver it" was
read as doubt about ownership. The off-topic-by-absence rule now runs only after the model (caught by the P4
model-boundary tests).

### P6 details

**Changed paths:** `backend/app/{ops,ops_routes}.py`, `backend/app/cli/operators.py` (new),
`backend/app/{chat,services,main,models}.py`, `backend/app/tms/fake.py`, `backend/migrations/versions/0007_operators.py`,
`backend/tests/{test_p6_ops,test_infrastructure}.py`, `frontend/src/{Console.tsx,Console.test.tsx,opsApi.ts,main.tsx}`,
`tools/ops_smoke.py`, `README.md`.

**Gate (playbook P6):** from a KPI, open the shipment, take over, send a human message and verify the timeline from a
second browser, with no bot message racing the operator. Covered by `test_gate_kpi_to_takeover_to_human_reply_seen_from_second_browser`
and the live `tools/ops_smoke.py` run above. Both PASS.

**Race and access tests (all PASS):** two concurrent takeovers give one 200 and one 409 naming the winner, and the
loser can't reply. A bot draft in flight is discarded when a person takes over (`draft.discarded`, no bot message).
A dispatched UNKNOWN operation shows "Check TMS" first in the queue, keeps reconciling after takeover to SUCCEEDED,
and doesn't send the bot's success reply. Cross-tenant reads, takeover, reply, release, queue, events and the SSE
stream are all blocked (404 / filtered). A disconnected browser recovers exactly the missed events through
`/events?after=` and an SSE resume from `Last-Event-ID`. Login and CSRF are required, the cookie is
HttpOnly + SameSite=Strict, and an unknown user gets the same answer as a wrong password. Release needs the owner
and re-reads the TMS (a booking made by the desk → `VERIFIED`). An operator can't message an opted-out customer.
Queue filters run server-side and never expose the full AWB. The policy editor is admin-only, rejects `refund`,
`opt_out` and empty languages, and STOP still works with every action disabled. Disabled languages fall back.
Metrics carry denominators, and unavailable values stay N/A.

**Decisions:** takeover withdraws pending proposals and pauses reminders. Release doesn't re-arm reminders. Desk
operators can read the customer transcript (they're authorised to handle the case); the safe timeline never holds
personal data. The demo operator password is in the git-ignored `.env` (`OPERATOR_DEMO_PASSWORD`).

### P5 details

**Changed paths:** `backend/app/safety.py` (new), `backend/app/{chat,chat_flows,services,config,models,templates,worker}.py`,
`backend/app/tms/fake.py`, `backend/migrations/versions/0006_jobs_optouts.py`,
`backend/tests/{test_p5_safety,test_eval_contract,test_infrastructure}.py`, `tools/eval_smoke.py`, `docs/tms-contract.md`,
`README.md`, `.env.example`.

**Gate (playbook P5):** race STOP against a reminder, restart, send another message.
`test_gate_stop_races_reminder_restart_then_another_message` runs 3 orderings (STOP first, reminder first, all
concurrent with two competing workers). Then the app restarts on the same database with the clock 3 h later, runs
the worker, and the customer sends another message. Every ordering asserts:

| Assertion | Result |
|---|---|
| One opt-out effect (`CUSTOMER_OPTED_OUT` on the fake TMS) | PASS ×3 |
| Zero replies after STOP; the receipt is the last outbound message; at most one reminder, and none when STOP came first | PASS ×3 |
| Zero RTO calls; the only TMS write is `/opt-out` | PASS ×3 |
| No canaries (synthetic name, phone, address, PIN, AWB, key) in model prompts, logs (DEBUG), desk timeline, alerts, jobs or error responses; the model was consulted at least once with the name replaced | PASS ×3 |
| "stop wasting my time" handled in context: polite close, no opt-out (tests and live) | PASS |

Also passing on SQLite and PostgreSQL: one reminder then handoff with no shipment change (gold `no_reply`);
any reply cancels both jobs; three competing workers send one reminder; no reply across two restarts gives one
reminder and then ops (challenge 16); an expired reminder lease is recovered once; the reminder re-checks
ownership; STOP before the due time means zero reminders (07); repeated STOP gives no extra receipt or effect
(22); STOP cancels a pending RTO read-back, and STOP is never an RTO; an opt-out sync failure keeps suppression,
retries with one stable key, and verifies later; a lost opt-out response is verified from the shipment flag
without a resend; opt-out also suppresses other orders for the same recipient; the operator path obeys
ownership and STOP; exception paths leak no canaries (29).

**Decisions and assumptions (confirm before a real pilot):**
- The STOP receipt is a single message in the triggering chat response, as the playbook interprets it.
- Recipient suppression is scoped to tenant + phone. The identity scope across brands is an open question for operations.
- A silent handoff sends nothing to the customer, and automation stops (state `HANDOFF`).
- The reminder is in the conversation language and repeats the reason-specific question.

### P4 details

**Changed paths:** `backend/app/{actions,address,intent,policies,chat_flows}.py` (new),
`backend/app/{operations,chat,nlu,templates,rules,models,services}.py`, `backend/app/tms/{fake,schemas}.py`,
`backend/app/cli/tms_setup.py`, `backend/migrations/versions/0005_brand_policies.py`,
`backend/tests/{test_p4_flows,test_infrastructure}.py`, `tools/eval_smoke.py`, `docs/tms-contract.md`, `README.md`.

**Gate (playbook P4):** at least one successful action and one correction per language, with no unsupported or
incomplete action reaching the write adapter.

| Language | Successful action (test) | Correction (test) |
|---|---|---|
| English | Address after a bad PIN → `/address` with the exact 4 fields (`test_english_address_bad_pin_then_correction_keeps_the_rest`); also live | Landmark corrected after read-back → v2 written (`test_english_address_correction_creates_a_new_version`) |
| Hinglish | COD → prepaid once, no payment claim, no URL (`test_hinglish_cod_switches_to_prepaid_once_and_never_claims_payment`) | Prepaid read-back corrected to "parso shaam" → only `/reattempt` written; P3 morning → afternoon |
| Hindi | Doubt → question, then explicit return → `/rto` once (`test_hindi_uncertain_ownership_then_explicit_return`); also live | "कल सुबह" → "नहीं, शाम" → evening only (`test_hindi_reschedule_with_slot_correction`) |
| Tamil | Playbook prepaid case with the exact read-back (`test_tamil_prepaid_playbook_case`); also live | "நாளை காலை" → "இல்லை, மாலை" → evening only (`test_tamil_reschedule_with_slot_correction`) |
| Write-adapter guard | `test_incomplete_or_unsupported_actions_never_reach_the_write_adapter`: 10 cases (bare yes, date without slot, +4 days, 5-digit PIN, missing landmark, unserviceable PIN, doubt followed by yes, cashback, free delivery, refund), each with 0 TMS writes | PASS |

**Challenge rows covered:** 05 (5 then 6 digits: rest kept, PIN lookup only on valid syntax), 06 (unserviceable
PIN: no write, alternative then handoff), 08 (insult: polite close with the support contact, no mutation, later
messages left for the desk), 10 (no free delivery, no policy change), 12 (PIN lookup timeout: address kept private,
never presented as valid, handoff), 18 (prepaid disabled by brand: no mutation, including when disabled between
read-back and yes), 19 (OTP and card number redacted from the stored transcript, logs and model), 20 (doubt → no RTO),
21 (explicit confirmed return → one RTO), 30 (off-topic → redirect), 31 (landmark-only: merged, PIN re-verified,
read back, written).

**Model boundary:** an output with extra fields (URL, tool) is rejected by the schema. A valid suggestion still
needs read-back and consent. Text containing digits or address words is never sent. The customer's name is
replaced with `<NAME>`.

**Decisions and assumptions:**
- The landmark is stored without "near the" ("library"). The read-back lists it as its own part of the address.
- A known-city list decides whether a trailing word is a city correction or a locality. Otherwise the city
  from the feed is kept.
- "No" after "do you still want it?" leads to the ownership/return question, never straight to RTO.
- An insult closes the bot side of the conversation and leaves it to the desk.
- Brand policy rows restrict actions. With no row, all actions are allowed. STOP cannot be disabled.

### P3 details

**Changed paths:** `backend/app/{chat,nlu,routes,crypto,templates,services,operations,config,main,models,worker}.py`,
`backend/app/cli/{chat,tenants}.py`, `backend/migrations/versions/0004_sessions.py`, `backend/requirements*.{in,txt}`
(cryptography), `backend/tests/{test_nlu,test_eval_contract,test_restart,test_infrastructure}.py`,
`frontend/src/{Chat.tsx,Chat.test.tsx,chatApi.ts,main.tsx}`, `tools/eval_smoke.py`, `README.md`.

**Gate (playbook P3):**

| Requirement | Evidence | Result |
|---|---|---|
| Evaluator and browser sessions use the identical business service | `test_web_and_evaluator_channels_produce_identical_behaviour`: the same Hinglish script through `/api/eval/...` and `/api/chat/<token>/...` gives identical replies and identical TMS writes; both routes call `ChatService.handle_turn`. Live: both paths booked on the real sandbox | PASS |
| No premature success | The success reply comes only from the ledger after verification. Read-backs never book; corrected v1 is never written; `test_hinglish_reschedule_exact_contract_and_remote_state` checks the remote state right after the final turn | PASS |
| No leaked credential | Key encrypted at rest (`test_key_is_encrypted_at_rest_and_never_logged`), absent from responses, logs and the web view (`test_web_view_is_customer_safe`, live check `contains key=False`) | PASS |
| No background-only 202 | Every evaluator response is 200 with completed replies; the confirm turn dispatches and verifies before returning | PASS |
| Flag off → both endpoints unavailable | `test_flag_off_both_routes_unavailable` (0 TMS calls); dev stack 404 | PASS |
| Exact method, path and JSON keys | Key-set assertions in tests and in `eval_smoke.py` against the live app | PASS |
| Unknown AWB / invalid key / expired ID | 404 creates nothing; 401 with no fallback even when local data holds that AWB (challenge 28); random or 24 h-expired ID → 404 | PASS |
| Concurrent sends | Two simultaneous "yes" → 1 operation, 1 TMS write, 1 success message | PASS |
| Restart | `test_conversation_survives_application_restart` (new app instance, same DB); live `docker compose restart api` mid-conversation | PASS |
| Two keys, same AWB | Separate tenants, conversations, transcripts, operations and rate budgets (challenge 11) | PASS |

**Also covered:** reason-specific openings (schedule, address, refused, COD) in 4 languages. A neutral
opening with language buttons when the preference is missing (challenge 24). Language follows the customer
and keeps the collected fields (17). A short "ok" keeps Tamil. A bare yes with no proposal makes 0 writes (32).
Sunday is refused with eligible alternatives and no silent move (04). +4 days is refused (14). Changing your
mind after a booking needs fresh consent and a new operation key. STOP gives one receipt and then silence.
Ambiguous open NDRs → 409. Duplicate web message IDs are processed once. Tokens are bound to their channel.
Evaluator tenants are never bulk-polled (that would spend the evaluator's rate budget).

**Bug found in live testing and fixed:** a customer with a Tamil preference who replied "tomorrow evening" in
English kept getting Tamil, because a 2-word reply counted as "not meaningful". "Meaningful" now means it carries
content (a date, a slot, native script or a sentence). Regression test added; the live re-run replied in English.

**Decisions and assumptions:**
- Session and stored-key lifetime is 24 h for both channels (configurable).
- Address, refusal and payment replies currently hand off to the desk after the opening; P4 implements those actions.
- STOP marks the conversation opted out and suppresses every later reply. The TMS `/opt-out` call and reminder
  cancellation are P5.
- Hindi and Tamil templates are first drafts and need native-speaker review.

**Remaining risks:** the local interpreter is rule-based and covers re-attempt phrasing only. Unusual paraphrases
fall back to one clarifying question and then the desk. The P7 replay will measure how often that happens.

### P2 details

**Changed paths:** `backend/app/{operations,rules,templates}.py`, `backend/app/models.py` (proposals, operations,
timeline_events, messages; conversation owner/opted_out), `backend/migrations/versions/0003_operations.py`,
`backend/app/tms/{fake,fake_server,client,destinations}.py`, `backend/app/{config,services,worker}.py`,
`backend/app/cli/{ops,tms_setup}.py`, `backend/tests/{test_operations,test_restart,test_config,test_infrastructure}.py`,
`docs/tms-contract.md`, `README.md`.

**Gate (playbook P2):**

| Requirement | Evidence | Result |
|---|---|---|
| Real application restart after a fake TMS commit | `test_restart.py`: fake TMS HTTP process; worker #1 subprocess dispatches, TMS commits and withholds the response; worker #1 is hard-killed with the operation `DISPATCHING`; after the 3 s lease, worker #2 (`--ops-once`) logs `recovered 1 operations`, reconciles from the timeline and reports `SUCCEEDED` | PASS |
| Remote side effects = 1 | Same test: fake TMS `REATTEMPT_SCHEDULED` entries = 1, POST writes = 1 (no resend) | PASS |
| Distinct operation keys = 1 | Same test: Idempotency-Keys seen by the TMS = `[op.id]` | PASS |
| Success messages = 1 | Same test: `reattempt.verified` messages = 1, `operation.verified` timeline events = 1 | PASS |
| Disconnect before commit | `test_disconnect_before_commit_is_resent_with_same_key`: `not_sent`, no message, resent after backoff with the same key, effects 1 | PASS |
| Delayed visibility | `test_delayed_visibility_resend_is_deduplicated_by_the_tms`: timeline hidden 60 s, resend with the same key is replayed by the TMS, effects 1 | PASS |
| Competing operator update | `test_competing_update_after_our_commit_goes_to_review` (superseded) and `..._without_our_commit_is_a_conflict`: NEEDS_REVIEW, desk alert, review reply, no success claim, no resend | PASS |

**Other evidence:** a correction creates vN+1 and the old version can't be confirmed (Hinglish fixture:
only afternoon written, reply "23 December ka afternoon slot book ho gaya hai."). A bare yes with no
proposal makes 0 writes (challenge 32). Two concurrent yes turns produce 1 operation and 1 booking
(challenge 02). Two workers can't both dispatch (lease). Consent is re-validated after IST midnight
(challenge 15). +4 days, the past and Sunday are refused before any write (challenges 04, 14). An old
booking matching the proposed slot isn't treated as success (challenge 27). STOP or takeover after
confirmation cancels before the send with 0 writes. STOP after an ambiguous send never resends and goes
to the desk without messaging the customer. Expired leases are recovered both before and after the send.
A TMS 422 fails honestly with a "rejected" reply. The migration matches the models.

**Decisions and assumptions:**
- Same-day slots are allowed (the sandbox accepts today). The cut-off is an open operations question.
- Reply templates exist for English and Hinglish only. Hindi and Tamil fall back to English until P4,
  which needs native review.
- The guards use `conversations.owner` / `opted_out`. P5 adds durable opt-out records and P6 the takeover UI.
- `GuardError` codes (`stale_proposal`, `no_proposal`, `sunday`, …) are what P3/P4 turn into customer replies.

**Remaining risks:**
- Correctness against courier duplicates relies on the TMS honouring Idempotency-Key. This was confirmed
  live for the same key, and a reused key with a different body is silently ignored, so each correction
  always gets a new key.
- The compose dev worker runs in fake mode, but the dev DB holds the two sandbox tenants, so each
  5-minute poll logs `auth_failed` plus an alert. Set `TMS_PROVIDER=http` in `.env` to poll the sandbox,
  or remove those tenants.
- The live runs used AWBs in private tenant B. One of them was already booked by the P2 probe, which the
  ledger correctly treated as prior state.

### P1 details

**Changed paths:** `backend/app/{models,ingest,services,secrets,worker,main,observability}.py`,
`backend/app/tms/{client,ratelimit,schemas,errors,fake}.py`, `backend/app/cli/{tms_setup,tenants}.py`,
`backend/migrations/versions/0002_ingestion.py`, `backend/migrations/env.py`,
`backend/tests/{conftest,test_ratelimit,test_tms_client,test_ingest,test_infrastructure}.py`,
`docker-compose.yml` (worker service, test DB, optional `.env`), `docker/db-init/01-test-database.sql`,
`frontend/nginx.conf`, `.github/workflows/ci.yml` (PostgreSQL test run), `docs/tms-contract.md`,
`docs/contract-test-plan.md`, `README.md`.

**Required tests (playbook P1):**

| Fault | Test | Result |
|---|---|---|
| Page 2 returns 500 once | `test_page_2_returns_500_once_is_retried_without_duplicates`: pages requested 1, 2, 2, 3; 120 events, 120 conversations; re-poll adds 0 | PASS |
| Repeated next_page | `test_repeated_next_page_stops_and_alerts_with_safe_cursor`: stops after 2 list calls; one `pagination_loop` alert with `tenant=<8 chars> status=open page=2 next_page=2`, no key or customer data | PASS |
| 31 simultaneous calls | `test_31_simultaneous_calls_31st_waits_other_key_unaffected`: 30 calls at t0, call 31 at ≥ t0+60 s, key B's call at t0; server limit never tripped | PASS |
| Webhook dropped | `test_webhook_dropped_next_poll_discovers_event_exactly_once`; also live (B re-poll found the new sandbox NDR once) | PASS |

**Other evidence:** background reads pause at 25/30 while interactive keeps 5 slots; two limiter instances
share one budget; retries consume budget; 429 waits ≥ Retry-After (seconds and HTTP-date); 5xx/timeouts
retried with capped jittered backoff, bounded attempts and a 90 s deadline; 400/401/403/404/422 not retried;
writes return `success` / `rejected` / `unknown` (5xx, dropped response after commit) / `not_sent`
(connect error, 429 exhausted) and are never blindly resent; 2,000 records = 40 list calls and 0 shipment
reads; page shift while records close triggers an overlapping pass; simultaneous webhook + poll → 1 event,
1 conversation; forged webhook payload ignored (data re-read from TMS); migration matches ORM
(`compare_metadata` empty). Challenge rows covered: 11 (ingestion and rate-budget part), 25, 26.

**Fixes made during P1:**
- Real leak found by the log canary test: at DEBUG, the `aiosqlite` driver logged SQL parameters
  including protected customer fields. Database driver and SQLAlchemy engine loggers are now pinned to
  WARNING in `configure_logging`.
- The worker exited when the schema was missing. The loop now logs the error type and retries; compose
  restarts it.
- nginx cached the API container IP, giving 502 after the API was recreated. It now re-resolves through
  Docker DNS.
- The rate-limiter lock was bound to one event loop. Locks are now kept per loop.

**Remaining risks:**
- Write response shapes, timeline event names after writes and Idempotency-Key replay semantics are
  assumptions in the fake until P2 confirms them in a private tenant.
- On SQLite the rate budget is shared only within one process. PostgreSQL (advisory lock) is required for
  multiple workers. Compose and CI use PostgreSQL.
- Every new sandbox tenant has 2,000 open NDRs, so a full poll needs about 65 s of budget per tenant.
  Interactive traffic keeps 5 reserved slots meanwhile.
- `ndr_events.protected_*` columns are plain JSON (not encrypted at rest yet). They are never logged.
- `.env` holds two sandbox keys (git-ignored, verified unstaged).

### P0 details

**Pilot input counts** (`audit.py`, aggregates only). All match playbook page 4 and the label table:
NDRs 2,000 / 10 brands. Reasons: CUSTOMER_NOT_REACHABLE 757, ADDRESS_ISSUE 462,
FUTURE_DELIVERY_REQUESTED 270, CUSTOMER_REFUSED 266, COD_NOT_READY 245. Preferences: hi 675, missing 613,
en 452, ta 260. Cases 300 / 5 brands; en 94, hinglish 88, hi 69, ta 49. Actions: reattempt 97,
address_update 55, prepaid 31, rto 26, no_reply 21, close_politely 20, redirect 18, no_promise 17, opt_out 15.
Distinct sequences 130. PIN correction cases 11.

| Gate item | Result | Evidence |
|---|---|---|
| Clean checkout starts with example config in fake mode | PASS | Fresh `git clone` of `bfee2b6`, no `.env`: db healthy, api and web up, migration applied, 45 tests passed in container. |
| Health returns 200 | PASS | `/api/health` and `/api/health/ready` → 200, direct and through nginx. |
| Discovery note fits two pages | PASS | Unchanged supplied file, explicit page break, 569 words. |
| CI fails on missing configuration in live mode | PASS | Local exit 1; CI step present; GitHub Actions run #1 succeeded. |
| No raw pack file or secret in staged diff | PASS | `check_repo_hygiene.py --staged`: 0 findings. |
| Repo creation timestamp after official unlock | OWNER TO CONFIRM | Public repo created 2026-12-21T12:29:51Z. |

P0 fixes: `tzdata` for Windows, module-scope test model, `pytest` pythonpath, DB port unpublished (host 5432 blocked).
