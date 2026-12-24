# Walkthrough: demo script, role-play, trade-offs and week-1 measures

Every number below comes from a command in this repository (see `PROGRESS.md`, `docs/evaluation.md`,
`docs/challenges.md`). Evidence sources are labelled on screen: **LIVE** = private sandbox tenant,
**FAKE** = in-process fake TMS (fault injection), **REPLAY** = offline benchmark.

## Three-minute demo

| Time | Show | Say |
|---|---|---|
| 0:00–0:20 | Console → Overview. Point at "Contacted", "Not contacted within 30 minutes" and the queue sorted by next action | "The desk reaches about 35% by phone, often after the parcel is marked for return. We test whether fast, multilingual chat can save deliveries safely, and every number here opens its records." |
| 0:20–0:55 | **LIVE.** Customer chat link (`py tools/eval_smoke.py --web --turn hi --skip N`). Type "Parso subah bhej do." → the read-back shows **the date two days from today (IST), morning**. Type "Nahi, afternoon mein." → a new read-back. "Haan, sahi hai." | "A correction creates a new proposal version. The morning proposal can never be booked. Only the confirmed version reaches the courier." Open the conversation: proposals v1 superseded, v2 confirmed, one operation, verified at the TMS. |
| 0:55–1:30 | **FAKE**, labelled. `pytest -q tests/test_restart.py -s` (worker killed after the TMS commits; a new worker recovers it) or `docker compose exec -e TMS_PROVIDER=http api python -m app.cli.ops reattempt --tenant <t> --simulate-lost-response` | "The courier system committed and the response was lost. We stored the operation and its key before calling, then read the shipment history after restart: one new matching event, so one booking, one success message, no second write." |
| 1:30–1:55 | **LIVE.** Address case: "Flat 8, Lake Road, near the library, Pune 41102." → asks only for the PIN. "411021" → real serviceability check, private read-back with the landmark kept | "We never write an address the courier can't serve. Unknown serviceability blocks the write." |
| 1:55–2:20 | Console: take over a waiting chat from a second browser (the other operator sees the owner). The customer writes and the bot stays silent. Then a separate case: "STOP" → one receipt, nothing after, TMS `opted_out=true` | "No bot message can race the operator. STOP wins over everything and also tells the courier." |
| 2:20–3:00 | `docs/evaluation.md`: 300-case replay **99.3% strict with the Gemini fallback (97.7% rules only), 0 safety failures**; `docs/challenges.md` 32/32 | One real failure fixed: "my brother ordered it, please deliver it" was read as doubt and offered a return; now delivery wins. One limitation: the benchmark was tuned on the same 300 cases, and hidden phrasings will differ. Booked ≠ delivered ≠ avoided return: delivered and incremental impact are **N/A** until delivery events and a control group exist. |

Fallback if the sandbox is down: the FAKE restart test and the replay are self-contained. Keep a recording
of the fault-injection demo, clearly labelled "recorded".

## Role-play: "Ritu, a customer says we booked the wrong slot"

> "Ritu, thanks for flagging it. First I'll pause the affected flow so no new bookings go out, and ask the
> desk to check with the courier whether the instruction has already reached the rider.
>
> Then I'll pull this shipment's record. The console shows the customer's last confirmed proposal version,
> the exact fields we sent, when the customer said yes, and what the TMS timeline returned. If the customer
> corrected the time and we booked the older version, that's our bug. If the TMS shows a booking we didn't
> send, it's another source, and I'll show you the evidence either way.
>
> If the customer still wants a different slot, the desk takes the conversation over, confirms the slot
> with them and books it through the normal confirmed path, never a silent fix.
>
> Next I'll check every shipment processed by the same rule since the change. You'll get an affected count
> and a next update time today. We'll reproduce the failure as a test, ship the fix, verify it with the
> desk, and restart on a small cohort. I won't call it fixed until the courier system confirms the
> corrected bookings."

What makes this answerable here: the read-back binds consent to proposal vN, a correction creates vN+1,
an operation stores its exact bytes and key, and the "Why was this changed?" panel shows approved fields,
confirmation time, rule checks, attempts and remote evidence for each change.

## Scoping trade-offs

- **Web chat, not WhatsApp/voice first.** Same handler for customers and the evaluator; no channel
  approval needed for a 5-day pilot. Voice is built as a guarded bonus (one call, test number only).
- **Rules first, model second.** Local rules handle 97.7% of the replay; Gemini only sees sanitised text
  for the few turns the rules can't place (7 of 300 conversations), behind a fixed schema, and never
  writes. This keeps PII out of third-party AI and keeps behaviour explainable.
- **Correctness over coverage on writes.** One durable operation per confirmed proposal, stored before
  the call, reconciled from TMS history; ambiguous outcomes go to the desk instead of being retried blindly.
- **Polling plus webhook hints.** Polling with dedup survives dropped webhooks; webhook payloads are
  untrusted and re-read from the TMS.
- **Cut on purpose:** WhatsApp channel, payment collection, refunds, courier routing and unrestricted
  calls (out of scope per the brief); complex tone editing (two tones: friendly / formal).

## What we'd measure in week 1 of a real rollout

| Measure | Definition | Why it matters in week 1 |
|---|---|---|
| Outreach within 30 min | First opening time − `attempted_at`, eligible NDRs; suppressed and missing times shown separately | The client's first target; shows if polling, rate budget and worker keep up |
| Two-way contact | Unique NDRs with a customer reply ÷ contacted | Compares with the desk's ~35% reach on like terms |
| Recovery actions | Verified re-attempts, address changes, prepaid switches ÷ eligible (once per NDR) | Leading indicator; not yet a delivery |
| Handoff rate and reasons | Silence, unclear, unserviceable PIN, abuse, UNKNOWN writes | Sizes desk load and the next fixes |
| Safety incidents | Duplicate bookings, messages after STOP, writes without a read-back, promises made | Must be **zero**; any one pauses the affected automation |
| Unknown-write backlog | Operations in UNKNOWN / NEEDS_REVIEW and their age | Measures the lost-response path in reality |
| Cost per recovery action | Model tokens × price + channel + hosting + desk minutes, ÷ recovery actions | Finance check against ₹150–₹200 per avoided RTO |
| **Later, not week 1:** RTO rate and delivered-rescue % | Matched pilot vs control cohort, mature shipments only | Needs comparable delivery windows; we won't claim RTO improvement early |

Week-1 method: a small matched cohort by brand, region and reason, with the manual desk as comparison;
daily review of misbookings, suppression breaches and duplicates; confirm the open questions in
`docs/discovery.md` (RTO denominator, same-day cut-off, reminder delay, identity scope across brands,
escalation hours, real unit costs).
