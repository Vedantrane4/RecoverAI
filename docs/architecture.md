# Architecture

This page explains how RecoverAI is built, in plain language first and with file names second.

## The big picture

```mermaid
flowchart LR
    TMS[(Dellivery TMS<br/>sandbox API)]
    subgraph RecoverAI["RecoverAI (one service)"]
        W[Worker<br/>polls NDRs, reminders,<br/>re-checks writes]
        API[API<br/>agent brain + ledger]
        WEB[Web<br/>chat + ops console]
    end
    DB[(PostgreSQL<br/>conversations, ledger,<br/>timeline, logins)]
    C([Customer<br/>web chat])
    O([Desk operator<br/>console])
    E([Evaluator<br/>test hooks])
    M([AI model<br/>optional, sanitised text only])

    TMS -- NDR feed --> W
    W --> DB
    API <--> DB
    API -- one write per confirmed change --> TMS
    C <--> WEB
    O <--> WEB
    WEB <--> API
    E -- /api/eval/... --> API
    API -. unclear turns only .-> M
```

The same picture as text, if the diagram does not render:

```
 Dellivery TMS  --NDR feed-->  Worker --> Database <--> API --one write per yes--> Dellivery TMS
                                                        ^
                       Customer chat ----> Web -------->|
                       Desk console  ----> Web -------->|
                       Evaluator hooks ---------------->|
                       AI model (optional) <-- sanitised unclear turns only
```

It follows the shape asked for in the brief: NDR events from the TMS, an agent, a customer channel, write-back
to the TMS, and an ops console.

## What each part does

| Part | In plain words | Where in the code |
|---|---|---|
| **TMS client** | Talks to Dellivery's TMS. Waits when the 30-requests-per-minute limit is near, retries failed reads with backoff, walks through every page of the NDR feed, and sends each write with an Idempotency-Key | `backend/app/tms/` |
| **Ingestion** | Pulls new failed deliveries (NDRs), skips ones it has already seen, and opens one conversation per NDR. Webhooks are only treated as a hint to poll sooner | `backend/app/ingest.py` |
| **Agent** | Reads each customer message and decides the reply. Fixed rules handle most messages in English, Hinglish, Hindi and Tamil; an AI model is asked only when the rules do not understand, and only with personal data removed | `backend/app/chat.py`, `chat_flows.py`, `nlu.py`, `consent.py`, `intent.py`, `templates.py` |
| **Business rules** | Checks every change before it is offered: date today to +3 days in India time and not a Sunday, a complete address with a serviceable PIN, prepaid only if the brand allows it, return only on an explicit yes | `backend/app/rules.py`, `address.py`, `actions.py`, `policies.py` |
| **Operation ledger** | The safety net for TMS writes. Every confirmed change is saved in the database before it is sent, sent once with its own key, and then checked against the shipment's history. If the TMS answer is lost, it looks at the history instead of sending again | `backend/app/operations.py` |
| **Safety service** | STOP handling, the single reminder, handoff to the desk, and "who owns this chat" (bot or a person) | `backend/app/safety.py` |
| **Worker** | A background loop: polls for NDRs, sends the reminder after silence, hands silent chats to the desk, and re-checks writes whose result is unknown | `backend/app/worker.py` |
| **Ops console** | Sign-in, overview metrics, the shipment queue with filters, each conversation with its evidence and timeline, takeover and release, brand settings, the Impact & trust page. Updates arrive live | `backend/app/ops.py`, `ops_routes.py`, `frontend/src/Console.tsx`, `Impact.tsx` |
| **Customer chat** | A WhatsApp-style web chat opened from a private link, with quick-reply buttons | `frontend/src/Chat.tsx` |
| **Evaluator hooks** | The two exact routes the judges' tests call. They use the same agent as the customer chat | `backend/app/routes.py` |

## Following one customer message

1. The customer writes "kal shaam" ("tomorrow evening") in the chat, or the evaluator sends it to
   `POST /api/eval/conversations/{id}/messages`.
2. The message is stored. If the chat sends the same message twice (same message ID), the second copy is ignored.
3. The agent reads it: language Hinglish, day tomorrow, slot evening.
4. The business rules check the date. If it is allowed, the agent **reads the change back**: "Shall I book
   28 December, Monday, evening slot?" This read-back is saved as proposal version 1.
5. The customer replies. Only a plain approval counts ("yes", "haan", "ஆம்"). "Are you sure?", "Yes but wait"
   or "Let me check" change nothing; a correction such as "No, afternoon" becomes version 2 and cancels version 1.
6. On "yes", the ledger saves one operation with a fresh key, **then** sends the write to the TMS.
7. The ledger reads the shipment back from the TMS and looks for the matching new event. Only then does the
   customer get "Done, booked for 28 December evening".
8. Every step is added to the conversation's timeline, which the desk sees live.

If the TMS answer is lost (step 6), the operation is marked "unknown". The ledger then reads the shipment history:
if the booking is there, it is marked done; if not, the same request is sent again with the same key, which the
TMS treats as one request; if something else changed the shipment, it goes to the desk as "Check TMS". The
customer is never told "done" before the TMS confirms it.

## Where the data lives

All of it is in PostgreSQL, created by Alembic migrations (`backend/migrations/`).

| Table | Holds |
|---|---|
| `tenants` | One per TMS account; evaluator keys are stored encrypted and expire |
| `ndr_events`, `conversations` | The failed deliveries and the chat opened for each |
| `messages` | The chat itself |
| `proposals` | Each read-back and whether the customer confirmed it |
| `operations` | The write ledger: exact bytes sent, key, status, attempts, evidence from the TMS |
| `timeline_events` | The per-shipment history the desk sees (no personal data) |
| `jobs`, `opt_outs` | Reminders, handoffs, TMS opt-out syncs, and STOPped recipients |
| `brand_policies`, `operators`, `operator_sessions` | Brand settings and desk logins |

## How safety is enforced

These rules live in the backend, so no screen or model can skip them.

- **No double booking:** one operation and one Idempotency-Key per confirmed change, stored before sending;
  lost answers are reconciled from the shipment history.
- **Explicit consent:** a write needs a read-back and a plain yes to it (`consent.py`). A model's opinion can
  never approve a write.
- **STOP is final:** stored first, pending reminders and proposals cancelled, the TMS opt-out sent once, and no
  further automated message for that recipient.
- **Privacy:** the model only sees text with no digits, names, address words or AWB; logs never contain phone
  numbers, addresses or keys.
- **No false promises:** refund, discount and free-delivery requests get a fixed polite answer; there is no code
  path that offers them.
- **Humans first:** when an operator takes over, the bot stops, pending jobs are paused, and a bot reply being
  prepared at that moment is thrown away.

## How it runs

| Where | How |
|---|---|
| **Live** | Render free web service in Singapore runs one container (`Dockerfile`): nginx serves the web pages and forwards `/api` to the API; the worker runs next to it (`deploy/start.sh`). Database: Neon free PostgreSQL in Singapore. Settings in `render.yaml`; secrets are typed into Render, never stored in the repository |
| **On a laptop** | `docker compose up` starts the same parts as separate containers plus a local PostgreSQL (`docker-compose.yml`) |
| **In tests and CI** | A fake TMS with fault injection (lost responses, 500s, rate limits) and a fake clock, so every test is repeatable (`backend/app/tms/fake.py`, `.github/workflows/ci.yml`) |

## Main trade-offs

- **Rules first, AI second.** Explainable, cheap and keeps personal data out of third-party AI. The cost is hand-
  written language rules that need maintaining.
- **Web chat instead of WhatsApp.** No provider approval was needed for a 5-day pilot; the agent does not depend
  on the channel, so WhatsApp can be added later.
- **Polling plus webhook hints.** Slower than webhooks alone, but nothing is lost when a webhook is dropped.
- **One container on free hosting.** Zero cost for the pilot; a real rollout would split the worker out and use a
  paid always-on plan.
