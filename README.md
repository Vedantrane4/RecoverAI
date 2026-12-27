# RecoverAI

Multilingual NDR (failed-delivery) recovery agent and operations desk for the Dellivery pilot.
Specification: [docs/playbook.md](docs/playbook.md). Discovery note: [docs/discovery.md](docs/discovery.md).
Phase status and evidence: [PROGRESS.md](PROGRESS.md).

Current state: **P0–P7 complete and deployed** (replay benchmark, challenge suite, Gemini fallback, cost per recovery, brand tone, voice bonus built but not called live, walkthrough).

## Live deployment

- App and operations console: https://recoverai-wj07.onrender.com (sign-in credentials are in the submission, not in this repository)
- Reviewer start page (no sign-in): https://recoverai-wj07.onrender.com/about — a 3-minute route and copy-paste commands for the hooks
- Evaluator hooks (enabled with `ENABLE_EVAL_ENDPOINTS=true`): `POST https://recoverai-wj07.onrender.com/api/eval/conversations` with `{"awb", "tms_api_key"}` and `POST {URL}/api/eval/conversations/{id}/messages` with `{"text"}`
- Health: `https://recoverai-wj07.onrender.com/api/health`, readiness with database: `https://recoverai-wj07.onrender.com/api/health/ready`
- Hosting: Render free web service in Singapore (one container: nginx + API + worker, `Dockerfile`, `render.yaml`),
  Neon free PostgreSQL in Singapore. Migrations run at every start. Each push to `main` redeploys.
- Free hosting sleeps after 15 idle minutes; an external health ping every 10 minutes keeps it awake. The first
  request after a long idle period can still take up to a minute.
- Rollback: redeploy the previous commit in Render. The operation ledger keeps uncertain writes in UNKNOWN /
  NEEDS_REVIEW and reconciles them from the TMS timeline before anything is resent.

Typed async TMS client with a shared
per-key rate budget, retries and terminal-error handling; deduplicated NDR ingestion (poll + webhook
hints) that opens one conversation per event; controllable fake TMS with fault injection; worker.
Confirmed re-attempts are written through a durable operation ledger with lost-response recovery.
P3 adds the exact evaluator routes and the customer web chat on one shared service (re-attempts in
four languages). P4 adds address, prepaid, refusal and the no-write outcomes. Reminders, STOP
opt-out and the ops console follow in P5–P6.

## TMS ingestion (P1)

| Piece | Path |
|---|---|
| Client (retries, Retry-After, write outcomes) | `backend/app/tms/client.py` |
| Shared rate budget (30 / rolling 60 s per key, 5 slots reserved for interactive) | `backend/app/tms/ratelimit.py` |
| Ingestion (upsert on tenant + ndr_id, one conversation per event, page guards) | `backend/app/ingest.py` |
| Fake TMS (sandbox shapes, faults, lost write responses, server dedup) | `backend/app/tms/fake.py` |
| Confirmed sandbox contract | `docs/tms-contract.md` |
| Worker | `backend/app/worker.py` (compose service `worker`) |

Live setup against the sandbox (explicit, never at app start). Keys go to the git-ignored `.env`
and are never printed:

```
cd backend
.venv/Scripts/python -m app.cli.tms_setup create-tenant --name <unique-name> --env-var TMS_KEY_DEMO
.venv/Scripts/python -m app.cli.tms_setup inspect --env-var TMS_KEY_DEMO          # redacted shapes
cd ..
docker compose up -d --force-recreate api worker                                 # reload .env
docker compose exec api python -m app.cli.tenants add --name sandbox-a --key-ref TMS_KEY_DEMO
docker compose exec -e TMS_PROVIDER=http api python -m app.worker --once         # one live poll
docker compose exec api python -m app.cli.tenants stats
```

The compose `worker` service polls every `POLL_INTERVAL_SECONDS` (default 300). It uses the fake
TMS unless `TMS_PROVIDER=http` is set in `.env`.

## Customer flow and evaluator routes (P3)

One business service (`backend/app/chat.py`) handles every turn for both channels:
store inbound → suppression/ownership → STOP → local interpretation (`app/nlu.py`, no external
model) → deterministic state machine → P2 ledger → reviewed templates (`app/templates.py`, English,
Hinglish, Hindi, Tamil). A turn returns only that turn's replies and only after any confirmed write
has been verified (or honestly reported as pending or under review). There is never a 202 or job ID.

Evaluator routes (only when `ENABLE_EVAL_ENDPOINTS=true`), exact shapes:

```
POST /api/eval/conversations                  {"awb":"<awb>","tms_api_key":"<key>"}
  -> 200 {"conversation_id":"<opaque>","messages":[{"text":"..."}]}
POST /api/eval/conversations/{id}/messages    {"text":"<customer turn>"}
  -> 200 {"messages":[{"text":"..."}]}
Errors: 401 invalid_tms_key · 404 no_open_ndr / conversation_not_found · 409 ambiguous_ndr · 503 tms_unavailable
```

The open NDR is looked up with the caller's own key (no local or default tenant fallback). The key is
stored encrypted (Fernet, derived from `SESSION_SECRET`) against an evaluator tenant and expires with
the session (`EVAL_SESSION_HOURS`, default 24). Evaluator tenants are never bulk-polled.

Customer web chat: `http://127.0.0.1:8080/c/<token>` (mobile, WhatsApp-style: brand, masked AWB,
history, language, day and time buttons, text box). Links expire (`WEB_SESSION_HOURS`, default 24) and
the browser only ever sees the opaque token.

```
docker compose exec api python -m app.cli.chat link --conversation <id-prefix>
docker compose exec api python -m app.cli.chat link --eval-session <evaluator conversation_id>
# Live smoke from outside the app (private sandbox key in .env), evaluator and browser paths:
TMS_PROVIDER=http ENABLE_EVAL_ENDPOINTS=true docker compose up -d api
python tools/eval_smoke.py --api http://127.0.0.1:8080
python tools/eval_smoke.py --api http://127.0.0.1:8080 --reason FUTURE_DELIVERY_REQUESTED --web --turn "tomorrow evening" --turn yes
```

Each tenant records its `data_source` (fake, fake_http, http). A process only touches tenants and
operations from its own `TMS_PROVIDER`, so synthetic and live data never mix.

## Multilingual outcomes (P4)

| Outcome | How it works | Write |
|---|---|---|
| Re-attempt | Day words in 4 languages (kal, parso, परसों, நாளை, weekdays, dates) resolved in IST; today..+3, no Sunday; eligible alternatives offered, never a silent move | `/reattempt` after read-back + yes |
| Address | Local parser (`app/address.py`): house/flat + street, landmark, city (kept unless a known city is named), PIN of exactly 6 ASCII digits (native digits normalised). A 5-digit PIN asks only for the PIN and keeps the rest. Serviceability checked with `/v1/pincodes`; unknown or unserviceable blocks the write. Landmark-only merges into the current address after re-checking its PIN | `/address` after private read-back + yes |
| COD not ready | Offers online payment if the brand allows it (`brand_policies`), otherwise a later attempt. Never asks for card or OTP, never claims payment received, never shows a URL (the TMS sends the link) | `/payment-mode {"mode":"prepaid"}` |
| Refusal | Doubt ("not my order", "my brother ordered it") only gets a question. An explicit return request is read back and confirmed | `/rto` once |
| Other | Refund / discount / free-delivery requests declined; off-topic redirected; insults closed politely with the brand support contact; OTPs and card numbers redacted from the transcript | none |

`app/intent.py` is the model boundary: local rules decide first; a model is only asked when rules say
"other", only with sanitised text (skipped when it contains digits, address words, the customer's name
or AWB), and only through an enumerated schema. Its output is still subject to read-back and consent.
The default model is the local fake; no paid provider is called.

## Reviewer guide in the app

Open `/about` (no sign-in) for how it works, requirement coverage with evidence, results and limitations. The same
guide is the "Project guide" tab in the console. The console header shows whether the data is the LIVE sandbox
TMS or the FAKE TMS.

## Evaluation, AI fallback, cost, tone and voice (P7)

| Item | Result / how | Docs |
|---|---|---|
| Replay of the 300 labelled conversations through the real evaluator routes (labels never reach the app; predictions from the fake TMS write log) | **99.3% strict with the Gemini fallback, 97.7% rules only, 0 safety failures** (baseline 48.7%) | `docs/evaluation.md` |
| Challenge suite (`tests/challenges.csv`) | **32 / 32 rows pass** (62 tests asserting the TMS write log); CI fails if a row loses its test | `docs/challenges.md` |
| Gemini fallback (`MODEL_PROVIDER=gemini`, `gemini-3.5-flash-lite`) | Asked only when the rules say "other", only with sanitised text; JSON-schema output; 12/min and 450/day budget; any failure falls back to the rules | `backend/app/llm/gemini.py`, `app/intent.py` |
| Cost per recovery (G1) | From recorded token counts × paid list price; channel ₹0; hosting and desk labour shown as "not provided" until set. Replay: ₹0.10 model cost for 300 conversations. Cost per *delivered* rescue N/A (no delivery events) | `docs/evaluation.md` |
| Brand tone (G2) | friendly / formal for greetings, reminders and polite closes in four languages; outcome and safety text is the same for every brand | policy editor |
| Voice call (bonus) | Off by default. One call per silent shipment, **only to `VOICE_TEST_TO_NUMBER`**, re-checks STOP / owner / reply at dial time, daily budget. `python -m app.cli.voice demo` is a dry run | `backend/app/voice.py` |
| Demo, role-play, trade-offs, week-1 measures | Three-minute script with labelled evidence sources | `docs/walkthrough.md` |

```
cd backend
.venv/Scripts/python -m app.cli.replay --cases ../../private/sample_conversations.jsonl --out ../../private/predictions.jsonl [--model gemini]
cd .. && python tools/score.py ../private/sample_conversations.jsonl ../private/predictions.jsonl
python tools/run_challenges.py
```

## Operations console (P6)

Open **http://127.0.0.1:8080** and sign in. Create operators first (the password comes from
`OPERATOR_PASSWORD` or a prompt and is never printed):

```
docker compose exec -e OPERATOR_PASSWORD=<choose one> api python -m app.cli.operators add --username fatima --name Fatima --role admin --tenants "*"
docker compose exec -e OPERATOR_PASSWORD=<choose one> api python -m app.cli.operators add --username karan --name Karan --tenants <tenant-id>
```

| View | What it does |
|---|---|
| Overview | Contacted, replied, resolved, recovery actions, verified rescues, median and p90 resolution time, nearing / breached 30-minute outreach, writes needing a TMS check, RTO, backlog age. Every rate shows its denominator. Delivered rescues and cost per recovery show **N/A** because the data to compute them doesn't exist yet. Each card opens its underlying records |
| Shipment queue | Server-side search by AWB suffix and filters for brand, reason, language, status, owner and age. Unknown writes sort first, then outreach breaches. Each row shows the next action and its due time |
| Conversation | Desktop: queue, thread and evidence side by side. Mobile: tabs. Shows proposals with versions, the "Why was this changed?" panel (approved fields, confirmation time, rule checks, masked operation ref, attempts, remote evidence), and the timeline. An UNKNOWN write shows **Check TMS** with no write button |
| Controls | Atomic takeover (one winner; the other operator sees who owns it), which pauses reminders and withdraws pending proposals. Human reply works only for the owner and never after STOP. An explicit release re-reads the TMS before the bot resumes. A bot reply drafted during a takeover is discarded |
| Analytics & policy | Breakdowns by language, brand and reason. Admins set allowed actions and enabled languages per brand. STOP, consent, date and PIN rules are locked |

Live updates use SSE (`/api/ops/stream`), with the timeline sequence as the event ID. A reconnecting
browser resumes from `Last-Event-ID` and reloads authoritative state. Sessions use an HttpOnly,
SameSite=Strict cookie (Secure in live mode), and mutating calls need `X-Requested-With: recoverai`.
Operators only see their own tenants; other tenants' records answer 404.

Live check from outside the app: `py tools/ops_smoke.py --api http://127.0.0.1:8080 --skip <n>`.

## Silence and safety (P5)

`backend/app/safety.py`.
- **One reminder, then handoff.** When the opening is sent, a `reminder` job (default 20 min,
  `REMINDER_MINUTES`) and a `handoff` job (default 60 min, `HANDOFF_MINUTES`) are stored, unique per
  conversation. Any customer reply cancels both. At dispatch the worker re-checks silence, ownership,
  opt-out and state under the same conversation lock as the chat handler; the reminder message has a
  unique send ID, so competing workers or restarts can't send a second one. Handoff moves the case to
  the desk (`HANDOFF` + alert) and sends nothing to the customer. Demos use the fake clock, never
  shortened production timers.
- **STOP** (or "stop messaging me", in four languages) is checked before every other intent. It stores
  suppression first (conversation flag + a tenant-scoped HMAC recipient token, so other orders for the
  same phone are suppressed too), cancels jobs and pending proposals, returns one receipt in that same
  response, then syncs `POST /opt-out {}` with one stable key. If the TMS is down, a job retries and
  alerts the desk; contact is never reopened. Repeated STOP adds nothing. STOP is never an RTO.
  "stop wasting my time" is an insult: polite close, no opt-out.
- **One send check** (`assert_can_send`) covers bot, worker and operator messages.
- **Privacy:** canary tests scan model prompts, logs, the desk timeline, alerts, jobs and error
  responses for synthetic names, phones, addresses, PINs, AWBs and keys.

`docker compose exec api python -m app.worker --ops-once` runs due operations and jobs once.

## Operation ledger (P2)

`backend/app/operations.py`. A confirmed proposal version becomes exactly one durable operation
(unique tenant + NDR + version) whose random UUID is the `Idempotency-Key`. The worker claims a
lease, re-checks STOP / takeover / consent, persists a pre-write shipment snapshot, then sends the
stored bytes. Uncertain outcomes (timeout, dropped response, 5xx) are reconciled against the
shipment timeline: a new matching `REATTEMPT_SCHEDULED` event proves success; no new event means a
resend with the same key (the TMS deduplicates); anyone else's new event goes to the desk. A
success reply is written only after verification. Expired leases are recovered on restart.

```
# Real restart test: fake TMS process + worker killed after commit + recovery worker
cd backend && .venv/Scripts/python -m pytest -q tests/test_restart.py
# Live sandbox demo (private tenant): correction, then a labelled client-side lost response
docker compose exec -e TMS_PROVIDER=http api python -m app.cli.ops reattempt --tenant sandbox-b --slot morning --correct-to afternoon
docker compose exec -e TMS_PROVIDER=http api python -m app.cli.ops reattempt --tenant sandbox-b --pick FUTURE_DELIVERY_REQUESTED --simulate-lost-response
# Fake TMS as an HTTP server for demos (fake mode only, 127.0.0.1)
.venv/Scripts/python -m app.tms.fake_server --port 9100   # then TMS_PROVIDER=fake_http TMS_FAKE_URL=http://127.0.0.1:9100
```

## Layout

| Path | Contents |
|---|---|
| `backend/app` | FastAPI app (`main.py` factory, `config.py`, `clock.py`, `observability.py`, `db.py`, `tms/`, `llm/`) |
| `backend/migrations` | Alembic migrations (async, PostgreSQL in compose, SQLite in unit tests) |
| `backend/tests` | Backend pytest suite (fake mode, no network, no paid services) |
| `frontend/src` | React + TypeScript + Tailwind (Vite), Vitest tests |
| `docs/` | Playbook, discovery note, scoring contract, redacted contract test plan |
| `tools/` | `audit.py` (pilot aggregate counts), `score.py` (scorer), `check_repo_hygiene.py` |
| `tests/` | Scorer self-tests and `challenges.csv` |
| `private/` | Pilot pack (git-ignored, never committed or indexed) |

## Quick start (Docker, fake mode)

A clean checkout needs no `.env`; compose falls back to fake-mode defaults.

```
docker compose up -d --build
docker compose exec api alembic upgrade head
docker compose exec api pytest -q
```

| Service | URL | Notes |
|---|---|---|
| web (nginx, single origin) | http://127.0.0.1:8080 | Serves the UI and proxies `/api/*` to the API |
| api (FastAPI / uvicorn) | http://127.0.0.1:8000 | `/api/health`, `/api/health/ready`, `/api/docs` (fake mode only) |
| db (PostgreSQL 16) | not published | `docker compose exec db psql -U recoverai`; tests use `recoverai_test` |
| worker | none | NDR polling loop |

Ports bind to 127.0.0.1 only.

## Local development without Docker

```
cd backend
py -3.13 -m venv .venv            # or python3.13 -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # .venv/bin/python on Linux/macOS
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m uvicorn --factory app.main:app_factory --port 8000
```

Without `DATABASE_URL` the API uses a local SQLite file (fake mode only).

```
cd frontend
npm ci
npm run dev      # http://localhost:5173, proxies /api to :8000
npm test
npm run build
```

## Pilot data audit

Extract the five pack files under `private/` (git-ignored), then from the repo root:

```
python tools/audit.py private
```

It prints aggregate counts only. See `docs/contract-test-plan.md` §7 for the reproduced counts.

## Configuration

Validated by `backend/app/config.py`. Check any environment without starting the server:
`python -m app.config` (exit 1 on invalid configuration; values are never echoed).

| Variable | Default | Live mode |
|---|---|---|
| `APP_MODE` | `fake` | `live` |
| `LOG_LEVEL` | `INFO` | |
| `DATABASE_URL` | SQLite file (compose: PostgreSQL) | Required, must be PostgreSQL |
| `TMS_PROVIDER` | `fake` | Must be `http` |
| `TMS_BASE_URL` | `https://d2fx6o52qv8n2b.cloudfront.net` | Only this task-statement host is allowed, https, no credentials |
| `TMS_TIMEOUT_SECONDS` | `10` | 0–60 |
| `MODEL_PROVIDER` | `fake` | `MODEL_API_KEY` required if not `fake` |
| `MODEL_API_KEY` | empty | |
| `SESSION_SECRET` | empty | Required, ≥ 32 characters |
| `ALLOWED_ORIGINS` | empty (same origin) | Required, explicit `https://` origins, no wildcards |
| `ENABLE_EVAL_ENDPOINTS` | `false` | Enable only on the judging deployment |
| `TMS_KEY_<NAME>` | none | Per-tenant TMS keys, referenced by name from the `tenants` table. Put them in `.env` or a secret store, never in code |
| `TEST_DATABASE_URL` | unset (SQLite) | Set to run the backend tests against PostgreSQL (compose and CI do this) |
| `POLL_INTERVAL_SECONDS` | `300` | Worker poll interval |
| `TMS_FAKE_URL` | unset | Local fake TMS server for `TMS_PROVIDER=fake_http` (fake mode only; 127.0.0.1, localhost or `fake-tms`) |
| `OPERATION_LEASE_SECONDS` | `30` | Worker lease on an operation before restart recovery may take it over |
| `EVAL_SESSION_HOURS` | `24` | Evaluator conversation ID and stored-key lifetime |
| `WEB_SESSION_HOURS` | `24` | Customer chat link lifetime |
| `REMINDER_MINUTES` / `HANDOFF_MINUTES` | `20` / `60` | Silence reminder and desk handoff after the opening (pilot assumptions) |
| `MODEL_PROVIDER` / `MODEL_API_KEY` / `MODEL_NAME` | `fake` / – / `gemini-3.5-flash-lite` | `gemini` enables the AI fallback (Google AI Studio key). Free-tier prompts may be used by Google; only sanitised text is sent |
| `MODEL_PER_MINUTE` / `MODEL_PER_DAY` | `12` / `450` | Local model call budget (free-tier friendly) |
| `COST_*` | see `.env.example` | Cost-per-recovery inputs; infra and labour unset = "not provided" |
| `VOICE_ENABLED`, `TWILIO_*`, `VOICE_TEST_TO_NUMBER` | off | Bonus voice call to the configured test number only |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `recoverai` | Compose database service |

TMS keys are per tenant and never belong in configuration files. `.env` is git-ignored; only
`.env.example` is committed.

## Safety defaults in the baseline

- Every response carries `X-Request-ID` (a safe inbound value is reused, otherwise generated).
- Errors return `{"error": {"code", "message", "request_id"}}`. Unhandled exceptions log only the
  exception type and route; validation errors list field locations, never submitted values.
- Access logs, HTTP client logs and database driver logs are held at WARNING so query strings,
  headers, bodies and SQL parameters (protected customer fields) are not logged, even at DEBUG.
- TMS URLs are built only from the configured base plus a relative `/v1/` path.
- Live mode refuses a fake clock or injected TMS transport.

## Tested runtime versions

Python 3.13.15 (local) / `python:3.13-slim` (container), Node 24.19.0, npm 12.0.2,
PostgreSQL 16 (`postgres:16-alpine`), Docker 29.9.2. Python dependencies are pinned in
`backend/requirements.txt` and `backend/requirements-dev.txt` (compiled with
`uv pip compile --universal` from the `.in` files); frontend in `frontend/package-lock.json`.

## Repository hygiene

`python tools/check_repo_hygiene.py --staged` lists staged files that look like raw pilot data,
local databases, env files, keys or secrets (paths and rule names only). CI runs it on tracked files.

Scorer self-test: `python -m unittest discover -s tests -v`
