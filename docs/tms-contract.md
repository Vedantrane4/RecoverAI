# TMS contract (confirmed against the sandbox, redacted)

Host: `https://d2fx6o52qv8n2b.cloudfront.net` (task statement). Captured 2026-12-21 with
`python -m app.cli.tms_setup inspect` against two private sandbox tenants. Values are replaced by
types; only non-personal enum values are shown. No customer value appears here.

## Root documentation (verbatim summary)

Auth `Authorization: Bearer <key>`. Key from `POST /v1/sandbox/tenants {"name"}`. Limit 30 requests
per minute per key (429 + Retry-After). "The service is flaky; retry 5xx." Writes accept an
`Idempotency-Key` header. Re-attempt dates: today to 3 days ahead (IST), not Sunday.

## Observed shapes

`POST /v1/sandbox/tenants` → 201
```
{"tenant_id": str, "api_key": str(40), "ndr_events": int}
```
A new tenant is seeded with 2,000 open NDRs.

`GET /v1/ndr?status=open&page=1&per_page=2` → 200
```
{"data": [{
   "ndr_id": str, "awb": str, "brand": "Wakefit", "reason_code": "CUSTOMER_NOT_REACHABLE",
   "courier_remark": str, "attempt_no": int, "attempted_at": "9999-99-99T99:99:99.999Z",
   "payment_mode": "COD", "cod_amount": int,
   "customer": {"name": str, "phone": str(10), "preferred_language": null | "hi" | ...},
   "address": {"line1": str, "city": str, "pincode": str(6)},
   "items": [{"sku": str, "name": str, "qty": int}]
 }],
 "page": 1, "per_page": 2, "total": 2000, "next_page": 2}
```
Paginated items have no `status` field. `status=closed` on a fresh tenant: `data: [], total: 0, next_page: null`.

`GET /v1/ndr?awb=<awb>` → 200, same envelope, items include `"status": "open"`. Another tenant's AWB
returns `data: []` (isolation confirmed live).

`GET /v1/shipments/{awb}` → 200
```
{"awb": str, "brand": str, "status": "NDR", "payment_mode": "COD", "cod_amount": int,
 "address": {"line1", "city", "pincode"}, "next_attempt": null, "opted_out": false,
 "timeline": [{"at": "9999-99-99T99:99:99.999Z", "event": "DELIVERY_FAILED", "detail": str}]}
```

`GET /v1/pincodes/{pin}` → 200 `{"pincode": str, "valid": bool, "serviceable": bool}`.
A 5-digit PIN returns 200 with `valid: false, serviceable: false` (not a 4xx).

Bad key → 401 `{"error": {"code": "UNAUTHORIZED", "message": str}}`.

`POST /v1/sandbox/ndr {"reason_code","language","customer_name"}` → 201 with one NDR object (same
fields as a list item). An `awb` field in the request is ignored, so two sandbox tenants cannot be
given the same AWB.

## Re-attempt write (confirmed in P2 with `tms_setup probe-write`, private tenant B)

`POST /v1/shipments/{awb}/reattempt` `{"date","slot","note"}` + `Idempotency-Key` → 200
```
{"awb": str, "status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-23", "slot": "afternoon"},
 "address": {...}, "payment_mode": "COD", "payment_link": null, "opted_out": false}
```
Shipment timeline gains one entry: `{"at": ISO-8601 ms Z, "event": "REATTEMPT_SCHEDULED",
"detail": "2026-12-23 afternoon: Customer confirmed"}`.

| Probe | Result |
|---|---|
| Same key, same body again | 200, identical body, **no new timeline entry** (server dedup) |
| Same key, different body (evening) | 200 with the **original** body (afternoon); change silently not applied |
| Today + 4 (new key) | 422 `{"error":{"code":"BAD_DATE"}}` |
| Sunday (new key) | 422 `BAD_DATE` |
| Slot `night` | 422 `BAD_SLOT` |

Consequence: a corrected proposal must use a new operation key; resending the same key is safe
after an ambiguous outcome. The fake TMS follows this behaviour.

## Address, payment-mode and RTO writes (confirmed in P4 with `tms_setup probe-actions`, private tenant B)

Each returns 200 with the same shipment summary as re-attempt. A same-key replay returns the same
body with no new timeline entry.

| Write | Body sent | Effect on shipment | Timeline event (detail) |
|---|---|---|---|
| `/address` | `{"line1","landmark","city","pincode"}` | `address` equals the four fields sent | `ADDRESS_UPDATED` (25 chars, consistent with "line1, pincode"; treated as personal data) |
| `/payment-mode` | `{"mode":"prepaid"}` | `payment_mode: "PREPAID_PENDING"`, `payment_link` set by the TMS | `PAYMENT_LINK_SENT` (detail = the TMS payment URL) |
| `/rto` | `{"reason":"Customer confirmed refusal"}` | `status: "RTO_CONFIRMED"` | `RTO_CONFIRMED` (detail = reason) |

Rejections: unserviceable PIN → 422 `NOT_SERVICEABLE`; missing address keys → 422 `BAD_ADDRESS`;
`{"mode":"cod"}` → 422 `BAD_MODE`. A second `/rto` with a new key on an RTO'd shipment returns 200.
The agent never shows or invents the payment URL; the TMS sends it.

## Opt-out (confirmed in P5, private tenant B)

`POST /v1/shipments/{awb}/opt-out {}` → 200 shipment summary with `"opted_out": true`; timeline
`CUSTOMER_OPTED_OUT` (empty detail). Same-key replay: no new event. **A new key on an already
opted-out shipment adds a second `CUSTOMER_OPTED_OUT` event**, so the sync uses one stable key and
checks `opted_out` before any resend. Any other write afterwards → 409 `OPTED_OUT`.

## Not yet confirmed

`POST /v1/webhooks` response / `ndr.created` payload (needs a public URL, P7).

## Observed reliability

Live polls (41–44 GET calls each) returned HTTP 500 on 2 and 5 calls respectively. All were retried
successfully within the budget. No 429 was received, because the client paces itself below the limit.
