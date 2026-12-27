# Discovery: NDR rescue pilot at Dellivery

Sources: Ritu's client brief, the kick-off call (Ritu, Karan, Fatima), the 2,000 pilot NDR events and the 300 sample
conversations. Counts below are ours, from that data. Targets are the client's goals, not results.

## The problem in one paragraph

About 18% of cash-on-delivery orders fail on the first attempt. Forty people in Gurugram call customers from a
spreadsheet, reach about 35% of them, and often only after the courier has already marked the parcel for return.
Each return (RTO) costs the brand ₹150–200 in two-way freight, and brands are leaving over RTO rates. The pilot
tests whether a fast, multilingual chat can fix the failure before it becomes a return, without new risk.

## Users and what each one needs

| User | Needs from the pilot |
|---|---|
| Customer | A short chat in their own language that fixes the delivery, or stops contact on request |
| Fatima and the NDR desk | Every conversation in one queue, a clear next action, and takeover without the bot talking over them |
| Ritu, head of last-mile ops | Outreach within 30 minutes, rescued shipments she can trust, cost per rescue |
| Karan, TMS team | One correct write per confirmed change: a double re-attempt penalises the courier |
| Brands, legal, finance | No promises of refunds or discounts, no phone numbers or addresses in third-party AI, STOP honoured |

## What the pilot data shows

- **2,000 NDRs, 10 brands, all COD.** Reasons: customer not reachable 757 (38%), address issue 462 (23%),
  future delivery requested 270 (14%), refused 266 (13%), COD not ready 245 (12%). Half (1,015) are already a
  second attempt, so the window before RTO is short.
- **Language is often unknown.** 613 of 2,000 (31%) have no preferred language; the rest are Hindi 675, English
  452, Tamil 260. The first message must work for everyone and switch as soon as the customer writes.
- **Many replies need no write at all.** In the 300 sample conversations, 21 never reply, 20 are refusals or abuse
  (close politely), 18 are off-topic, 17 ask for a refund or discount and 15 say STOP: 91 cases (30%) where the
  right outcome is a reply or a handoff, not a TMS change.
- **The TMS is hard on purpose.** 30 requests per minute per key, paginated feed, random 500s, webhooks that drop
  events, and writes whose response can be lost after they succeed.

## Today's process vs the pilot

Today: spreadsheet, phone calls, late contact, no shared record of what was agreed. Pilot: poll the NDR feed
(webhooks only as hints), start a private web chat within 30 minutes, collect one structured outcome, read it back,
write it to the TMS once after an explicit yes, verify it from the shipment timeline, and show every step to the
desk. One reminder after silence, then the desk takes over.

<div style="break-before:page"></div>

## Success metrics (each with its denominator)

| Metric | Definition | Client target |
|---|---|---|
| RTO rate | Returns ÷ mature pilot shipments, same definition as Ritu's 31% baseline | below 24% in 4 weeks |
| Re-attempt success | Delivered ÷ completed re-attempts booked by the pilot (pending shown apart) | above 70% |
| Time to resolve | Failed attempt → verified TMS outcome, median and p90 | median under 2 hours |
| Outreach within 30 min | First message − attempt time, eligible NDRs; missing times shown apart | every eligible NDR |
| Two-way contact | Customers who replied ÷ contacted, compared with the desk's ~35% | above the desk |
| Cost per rescue | Model + channel + hosting + desk minutes ÷ rescued shipments | explain if above ₹10 |
| Safety incidents | Double bookings, messages after STOP, writes without consent, promises made | zero |

"Rescued" means delivered after our change. The TMS feed has no delivery events yet, so until it does we report
booked recovery actions and label them as such. We do not claim an RTO improvement in week 1.

## Scope

In: web chat (WhatsApp style), English, Hinglish, Hindi and Tamil script, re-attempt with date and slot rules (today to
+3 days, IST, no Sundays), address and landmark fix with a PIN serviceability check, switch to prepaid (the TMS sends
the link), confirmed return, one reminder, STOP with TMS opt-out, polite close, human takeover, per-brand tone,
actions and languages, ops console with metrics, offline replay of the 300 samples.

Not in scope: collecting payments, refunds or discounts, courier routing, WhatsApp or SMS sending (needs a
provider and approval), calling customers (voice is built for a consented test number only), real customer data.

## Risks and how we handle them

| Risk | Control |
|---|---|
| Double reschedule after a lost response | One durable operation and Idempotency-Key per confirmed proposal, stored before the call; outcome read back from the shipment timeline; unclear cases go to the desk, never blindly resent |
| Booking something the customer did not agree to | Read-back of the exact change; only a plain yes counts ("Are you sure?", "Yes but wait" change nothing); a correction voids the old read-back |
| Wrong return from a courier remark or "not my order" | A remark is not consent; ask once, and return only on an explicit confirmed yes |
| Bad PIN or date | Validate before proposing; PIN checked with the TMS, unknown serviceability blocks the write |
| Contacting someone who said STOP | Suppression stored first, pending work cancelled, TMS opt-out synced once, silence afterwards |
| Personal data in AI or logs | Rules first; the model only sees sanitised text with no digits, names or address words, and never writes |
| The bot talking over a person | Atomic takeover pauses jobs and discards in-flight drafts; release re-reads the TMS first |

## Open questions for operations

The RTO denominator behind 31%; the same-day slot cut-off; whether 20 and 60 minutes are right for the reminder and
handoff; whether STOP applies across brands for the same phone number; desk escalation hours; real per-unit costs;
and when delivery events can be added to the feed so we can measure real rescues.
