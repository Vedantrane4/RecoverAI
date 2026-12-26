"""Decision logic for one customer turn (P4: every outcome, four languages).

Kept separate from ChatService plumbing. Every action follows the same pattern: collect and
validate fields locally, read back proposal vN, write only after explicit consent through the P2
ledger, and say "done" only from a verified ledger outcome.
"""
from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update

from app.actions import format_address
from app.address import parse_address
from app.consent import Consent, assess
from app.intent import classify
from app.models import Conversation, NdrEvent, Operation, Proposal
from app.operations import GuardError
from app.policies import allowed_actions
from app.rules import eligible_dates, validate_reattempt
from app.templates import format_date, format_options, render
from app.tms.errors import TMSError

if TYPE_CHECKING:
    from app.chat import ChatService, _Turn

SCHEDULE_REASONS = {"CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED", "COD_NOT_READY", "CUSTOMER_REFUSED"}
GROUP = {"CUSTOMER_NOT_REACHABLE": "schedule", "FUTURE_DELIVERY_REQUESTED": "schedule",
         "ADDRESS_ISSUE": "address", "CUSTOMER_REFUSED": "refused", "COD_NOT_READY": "cod"}
QUESTION = {"schedule": "ask.day_slot", "address": "ask.address", "refused": "ask.refused", "cod": "ask.cod"}
MAX_UNCLEAR = 2
MAX_UNSERVICEABLE = 2
DATE_ERRORS = ("date_in_past", "beyond_horizon", "sunday", "bad_date")


class TurnContext:
    def __init__(self, svc: "ChatService", conv: Conversation, event: NdrEvent, turn: "_Turn") -> None:
        self.svc, self.conv, self.event, self.turn = svc, conv, event, turn
        self.lang = conv.language or "en"
        self.group = GROUP.get(event.reason_code, "schedule")

    tone: str = "friendly"

    def say(self, kind: str, **params: Any) -> None:
        params.setdefault("brand", self.event.brand or "your store")
        self.turn.replies.append((kind, render(kind, self.lang, tone=self.tone, **params)[1]))

    def say_joined(self, *kinds: str, **params: Any) -> None:
        params.setdefault("brand", self.event.brand or "your store")
        text = " ".join(render(k, self.lang, tone=self.tone, **params)[1] for k in kinds)
        self.turn.replies.append((kinds[0], text))

    @property
    def draft(self) -> dict[str, Any]:
        return dict(self.conv.draft or {})


async def decide(svc: "ChatService", conversation_id: str, text_in: str, turn: "_Turn") -> None:
    async with svc._sm() as session:
        conv = await session.get(Conversation, conversation_id)
        event = await session.get(NdrEvent, conv.ndr_event_id)
    async with svc._sm() as session:
        suppressed = svc.safety is not None and await svc.safety.is_suppressed(session, conv, event)
    if suppressed:
        return  # suppressed: no automated reply of any kind, repeated STOP included
    if conv.owner != "bot" or conv.state in {"HUMAN", "CLOSED", "HANDOFF"}:
        await svc._timeline(conv, "customer", "customer.message_for_human", {})
        return
    now = svc._clock.now()
    names = [str((event.protected_customer or {}).get("name") or ""), event.awb]
    pending_now = await svc._latest_proposal(conv.id)
    hint = {"failure_reason": event.reason_code,  # no personal data: reason code and what we last asked
            "pending_question": f"read-back of {pending_now.action}" if pending_now is not None
            and pending_now.status == "PENDING" else None}
    it, model_used = await classify(text_in, now, svc.model, protected_terms=names, context=hint)
    if model_used:
        usage = getattr(svc.model, "last_usage", None) or {}
        await svc._timeline(conv, "bot", "model.consulted",
                            {"intent": it.intent, "input_tokens": usage.get("input_tokens", 0),
                             "output_tokens": usage.get("output_tokens", 0)})
        if hasattr(svc.model, "last_usage"):
            svc.model.last_usage = None
    await svc._update_language(conv, it)
    ctx = TurnContext(svc, conv, event, turn)
    async with svc._sm() as session:
        from app.policies import brand_tone

        ctx.tone = await brand_tone(session, conv.tenant_id, event.brand)
    latest = await svc._latest_proposal(conv.id)

    if it.intent == "stop":
        # Priority interrupt: suppression is stored before anything else, then the TMS is told.
        job_id = await svc.safety.opt_out(conv.id)
        ctx.say("stop.receipt")
        try:
            await svc.safety.sync_now(job_id)  # the worker retries if the TMS is unavailable
        except Exception:  # noqa: BLE001 - local suppression already holds
            pass
        return
    if it.intent == "language":
        kind = QUESTION[ctx.group]
        ctx.say(kind if ctx.group != "schedule" else "ask.day_slot")
        return
    if conv.state == "APPLYING":
        await svc._finish_applying(conv, ctx.lang, turn)
        return
    if it.intent == "no_promise":
        await svc._timeline(conv, "bot", "policy.declined_promise", {})
        ctx.say_joined("no_promise", _question(ctx, latest))
        return
    if it.intent == "abuse":
        async with svc._sm() as session, session.begin():
            await session.execute(update(Conversation).where(Conversation.id == conv.id).values(state="CLOSED"))
        await svc._timeline(conv, "bot", "conversation.closed_politely", {"reason": "abuse"})
        ctx.say("close.polite")
        return
    if it.intent == "sensitive":
        await svc._timeline(conv, "bot", "sensitive.redacted", {})
        ctx.say_joined("sensitive.warn", _question(ctx, latest))
        return
    if it.intent == "offtopic":
        if latest is not None and latest.status == "PENDING":
            # "Don't do it" has no delivery words, but it is still an answer to the read-back.
            verdict = assess(text_in)
            if verdict.verdict in ("deny", "hold", "uncertain", "conditional"):
                await _consent_turn(ctx, latest, verdict)
                return
        ctx.say_joined("redirect", _question(ctx, latest))
        return

    pending = latest if latest is not None and latest.status == "PENDING" else None
    consent = assess(text_in)  # always judged on the customer's own words, never on a model's suggestion
    address_followup = it.intent == "other" and bool(ctx.draft.get("address")) and it.address_signal
    if pending is not None and not address_followup and (
            it.intent in ("confirm", "deny", "other")
            or (it.intent == "rto_request" and consent.verdict == "deny" and consent.bare)):
        # A reply to a read-back. Only an explicit approval of that read-back may write.
        await _consent_turn(ctx, pending, consent)
        return
    if it.intent == "prepaid":
        await _prepaid(ctx)
        return
    if it.intent == "not_mine":
        # Doubt is never consent: ask one clear yes/no return question (a read-back). Only an explicit
        # "yes" to it confirms the RTO; "someone at home ordered it" / "deliver it" withdraws it.
        await svc._timeline(conv, "customer", "refusal.ownership_uncertain", {})
        await _propose(ctx, "rto", {"reason": "customer_confirmed_refusal"}, "refused.not_mine")
        return
    if it.intent == "rto_request":
        await _propose(ctx, "rto", {"reason": "customer_confirmed_refusal"}, "rto.readback")
        return
    if it.intent == "address" or (it.intent == "other" and ctx.draft.get("address") and it.address_signal):
        await _address(ctx, text_in)
        return
    if it.intent == "reattempt":
        await _reattempt(ctx, latest, it, now)
        return
    if it.intent == "want_delivery":
        if pending is not None and pending.action == "rto":
            await svc._withdraw(conv)
        ctx.say("ask.day_slot")
        return
    if it.intent == "confirm":
        if conv.state in {"VERIFIED", "REVIEW"}:
            await _status(ctx, latest)
            return
        if ctx.group == "refused":  # "yes" to "do you still want it?"
            ctx.say("ask.day_slot")
            return
        ctx.say("clarify.no_proposal") if ctx.group == "schedule" else ctx.say(_question(ctx, latest))
        return
    if it.intent == "deny":
        if ctx.group == "cod":
            ctx.say("ask.cod")
            return
        # A plain refusal with nothing pending: close politely, keep the door open, change nothing.
        async with svc._sm() as session, session.begin():
            await session.execute(update(Conversation).where(Conversation.id == conv.id).values(state="CLOSED"))
        await svc._timeline(conv, "customer", "conversation.closed_politely", {"reason": "refusal"})
        ctx.say("close.refusal")
        return
    if conv.state in {"VERIFIED", "REVIEW"}:
        await _status(ctx, latest)
        return
    await _unclear(ctx, latest)


def _question(ctx: TurnContext, latest: Proposal | None) -> str:
    if ctx.draft.get("address"):
        return "ask.address"
    if ctx.conv.state in {"VERIFIED", "REVIEW"}:
        return "ask.day_slot"
    return QUESTION[ctx.group]


async def _propose(ctx: TurnContext, action: str, payload: dict[str, Any], readback: str, **params: Any) -> bool:
    try:
        await ctx.svc._ops.propose(ctx.conv.id, action, payload)
    except GuardError as exc:
        await ctx.svc._timeline(ctx.conv, "bot", "proposal.refused", {"action": action, "reason": exc.code})
        if exc.code == "action_not_allowed" and action == "prepaid":
            ctx.say("prepaid.unavailable")
        else:
            ctx.say("handoff")
        return False
    ctx.say(readback, **params)
    return True


async def _prepaid(ctx: TurnContext) -> None:
    async with ctx.svc._sm() as session:
        allowed = await allowed_actions(session, ctx.conv.tenant_id, ctx.event.brand)
    if "prepaid" not in allowed or (ctx.event.payment_mode or "").upper() not in ("COD", ""):
        await ctx.svc._timeline(ctx.conv, "bot", "proposal.refused", {"action": "prepaid", "reason": "not_allowed"})
        ctx.say("prepaid.unavailable")  # no prepaid mutation (challenge 18)
        return
    await _propose(ctx, "prepaid", {"mode": "prepaid"}, "prepaid.readback")


def _readback_of(proposal: Proposal) -> tuple[str, dict[str, Any]]:
    """The read-back kind and parameters for a pending proposal, to repeat it word for word."""
    if proposal.action == "reattempt":
        return "readback", {"booking_date": date.fromisoformat(proposal.payload["date"]), "slot": proposal.payload["slot"]}
    if proposal.action == "address":
        return "address.readback", {"address": format_address(proposal.payload)}
    if proposal.action == "prepaid":
        return "prepaid.readback", {}
    return "rto.readback", {}


async def _consent_turn(ctx: TurnContext, proposal: Proposal, consent: Consent) -> None:
    svc = ctx.svc
    if consent.authorises:
        await _confirm(ctx, proposal, consent)
        return
    if consent.verdict == "deny":
        await svc._withdraw(ctx.conv)
        ctx.say("deny.ask_again" if proposal.action == "reattempt" else _question(ctx, None))
        return
    # Consent withheld: the proposal stays pending and unchanged; nothing is written.
    await svc._timeline(ctx.conv, "bot", "consent.withheld",
                        {"verdict": consent.verdict, "action": proposal.action, "version": proposal.version})
    kind, params = _readback_of(proposal)
    if consent.verdict == "question":
        ctx.say_joined("consent.question", kind, **params)
    elif consent.verdict == "conditional":
        ctx.say("consent.conditional")
    elif consent.verdict in ("hold", "uncertain"):
        ctx.say("consent.hold")
    else:  # unclear: repeat the read-back and ask for a plain yes or no; hand off if it keeps failing
        draft = ctx.draft
        draft["unclear"] = int(draft.get("unclear", 0)) + 1
        await svc._save_draft(ctx.conv, draft)
        if draft["unclear"] >= MAX_UNCLEAR + 1:
            await svc._withdraw(ctx.conv)
            async with svc._sm() as session, session.begin():
                await session.execute(update(Conversation).where(Conversation.id == ctx.conv.id).values(state="HANDOFF"))
            await svc._timeline(ctx.conv, "bot", "handoff.requested", {"reason": "unclear"})
            ctx.say("handoff")
            return
        ctx.say_joined("consent.clarify", kind, **params)


async def _confirm(ctx: TurnContext, proposal: Proposal, consent: Consent) -> None:
    svc = ctx.svc
    if not consent.authorises:  # defence in depth: the ledger is never reached without explicit approval
        raise ValueError("confirmation without explicit approval")
    try:
        op = await svc._ops.confirm(ctx.conv.id, proposal.version)
    except GuardError as exc:
        if exc.code in DATE_ERRORS and proposal.action == "reattempt":
            await svc._withdraw(ctx.conv)
            options = eligible_dates(svc._clock.now())
            ctx.say("date.invalid", requested=format_date(date.fromisoformat(proposal.payload["date"]), ctx.lang),
                    options=format_options(options, ctx.lang))
            return
        if exc.code == "action_not_allowed" and proposal.action == "prepaid":
            await svc._withdraw(ctx.conv)
            ctx.say("prepaid.unavailable")
            return
        await svc._timeline(ctx.conv, "bot", "confirm.refused", {"reason": exc.code})
        ctx.say("handoff")
        return
    op = await svc._ops.process(op.id)
    if op.status in ("PENDING", "UNKNOWN", "DISPATCHING"):
        ctx.say("status.pending")


async def _status(ctx: TurnContext, latest: Proposal | None) -> None:
    if ctx.conv.state == "VERIFIED" and latest is not None and latest.status == "CONFIRMED":
        if latest.action == "reattempt":
            ctx.say("status.booked", booking_date=date.fromisoformat(latest.payload["date"]), slot=latest.payload["slot"])
        else:
            ctx.say("status.done")
        return
    ctx.say("status.review")


async def _unclear(ctx: TurnContext, latest: Proposal | None) -> None:
    draft = ctx.draft
    draft["unclear"] = int(draft.get("unclear", 0)) + 1
    await ctx.svc._save_draft(ctx.conv, draft)
    if draft["unclear"] >= MAX_UNCLEAR:
        async with ctx.svc._sm() as session, session.begin():
            await session.execute(update(Conversation).where(Conversation.id == ctx.conv.id).values(state="HANDOFF"))
        await ctx.svc._timeline(ctx.conv, "bot", "handoff.requested", {"reason": "unclear"})
        ctx.say("handoff")
        return
    if ctx.group == "schedule":
        ctx.say("clarify.other")
    else:
        ctx.say(_question(ctx, latest))


# ---- re-attempt ---------------------------------------------------------------------------
async def _reattempt(ctx: TurnContext, latest: Proposal | None, it: Any, now) -> None:
    svc = ctx.svc
    draft = ctx.draft
    base: dict[str, Any] = {k: draft.get(k) for k in ("date", "slot") if draft.get(k)}
    pending = latest if latest is not None and latest.action == "reattempt" and latest.status == "PENDING" else None
    if latest is not None and latest.action == "reattempt" and latest.status in ("PENDING", "CONFIRMED"):
        base = {**latest.payload, **base}
    rejected_dates, rejected_slots = set(it.rejected_dates), set(it.rejected_slots)
    if rejected_dates or rejected_slots:
        # "Tomorrow evening doesn't work": a refused value is never carried over or proposed again.
        await svc._timeline(ctx.conv, "customer", "preference.rejected",
                            {"dates": len(rejected_dates), "slots": sorted(rejected_slots)})
        if pending is not None and (pending.payload.get("date") in rejected_dates
                                    or pending.payload.get("slot") in rejected_slots):
            await svc._withdraw(ctx.conv)
            pending = None
        base = {k: v for k, v in base.items() if v not in rejected_dates and v not in rejected_slots}
    merged = {"date": it.date or base.get("date"), "slot": it.slot or base.get("slot")}
    if merged["date"] in rejected_dates:
        merged["date"] = None
    if merged["slot"] in rejected_slots:
        merged["slot"] = None
    options = [d for d in eligible_dates(now) if d.isoformat() not in rejected_dates]
    if merged["date"] is None:
        await svc._save_draft(ctx.conv, {**draft, "date": None, "slot": merged["slot"]})
        ctx.say("ask.day", options=format_options(options, ctx.lang))
        return
    problems = validate_reattempt({"date": merged["date"], "slot": merged["slot"] or "morning"}, now)
    if problems:
        # Never move the date silently: say why and offer eligible alternatives. The read-back the customer
        # just corrected is void, so a following "yes" cannot book it.
        if pending is not None:
            await svc._withdraw(ctx.conv)
        await svc._save_draft(ctx.conv, {**draft, "date": None, "slot": merged["slot"]})
        await svc._timeline(ctx.conv, "bot", "date.rejected", {"reason": problems[0]})
        ctx.say("date.invalid", requested=format_date(date.fromisoformat(merged["date"]), ctx.lang),
                options=format_options(options, ctx.lang))
        return
    booking = date.fromisoformat(merged["date"])
    if merged["slot"] is None:
        await svc._save_draft(ctx.conv, {**draft, **merged})
        ctx.say("ask.slot", booking_date=booking)
        return
    if latest is not None and latest.status == "PENDING" and latest.payload == merged:
        ctx.say("readback", booking_date=booking, slot=merged["slot"])
        return
    if await _propose(ctx, "reattempt", merged, "readback", booking_date=booking, slot=merged["slot"]):
        await svc._save_draft(ctx.conv, {k: v for k, v in draft.items() if k not in ("date", "slot")})


# ---- address ------------------------------------------------------------------------------
async def _address(ctx: TurnContext, text_in: str) -> None:
    svc = ctx.svc
    draft = ctx.draft
    feed = dict(ctx.event.protected_address or {})
    current: dict[str, Any] = dict(draft.get("address") or {})
    parsed = parse_address(text_in, known_city=current.get("city") or feed.get("city"))
    if parsed.empty:
        await _unclear(ctx, None)
        return
    if parsed.landmark_only and not current:
        # Landmark-only change: merge into the current verified address; other fields unchanged.
        current = {k: feed.get(k) for k in ("line1", "city", "pincode") if feed.get(k)}
    for key in ("line1", "landmark", "city", "pincode"):
        value = getattr(parsed, key)
        if value:
            current[key] = value
    current.setdefault("city", feed.get("city"))
    if parsed.bad_pincode:
        current.pop("pincode", None)
        current["rejected_pincode"] = parsed.bad_pincode  # protected draft; never logged or timelined
        await svc._save_draft(ctx.conv, {**draft, "address": current})
        await svc._timeline(ctx.conv, "bot", "address.pin_rejected", {"reason": "not_six_digits"})
        ctx.say("address.ask_pin")
        return
    if current.get("pincode") and current.get("checked_pin") != current["pincode"]:
        verdict = await _check_pin(ctx, current["pincode"])
        if verdict == "unknown":
            await svc._save_draft(ctx.conv, {**draft, "address": current})
            async with svc._sm() as session, session.begin():
                await session.execute(update(Conversation).where(Conversation.id == ctx.conv.id).values(state="HANDOFF"))
            await svc._timeline(ctx.conv, "bot", "address.pin_unverified", {})
            ctx.say("address.pin_unverified")  # keep it private, never present as valid (challenge 12)
            return
        if verdict != "serviceable":
            bad = current.pop("pincode")
            current["unserviceable"] = int(current.get("unserviceable", 0)) + 1
            await svc._save_draft(ctx.conv, {**draft, "address": current})
            await svc._timeline(ctx.conv, "bot", "address.pin_unserviceable", {"attempt": current["unserviceable"]})
            if verdict == "invalid":
                ctx.say("address.ask_pin")
            elif current["unserviceable"] >= MAX_UNSERVICEABLE:
                async with svc._sm() as session, session.begin():
                    await session.execute(update(Conversation).where(Conversation.id == ctx.conv.id)
                                          .values(state="HANDOFF"))
                ctx.say("handoff")
            else:
                ctx.say("address.pin_unserviceable", pin=bad)
            return
        current["checked_pin"] = current["pincode"]
    for field, ask in (("line1", "address.ask_line1"), ("pincode", "address.ask_pin"),
                       ("landmark", "address.ask_landmark")):
        if not current.get(field):
            await svc._save_draft(ctx.conv, {**draft, "address": current})
            ctx.say(ask)
            return
    payload = {k: current[k] for k in ("line1", "landmark", "city", "pincode")}
    payload["serviceable"] = True
    await svc._save_draft(ctx.conv, {**draft, "address": current})
    await _propose(ctx, "address", payload, "address.readback", address=format_address(payload))


async def _check_pin(ctx: TurnContext, pin: str) -> str:
    """serviceable | unserviceable | invalid | unknown (TMS unavailable: unknown blocks the write)."""
    async with ctx.svc._sm() as session:
        from app.models import Tenant

        tenant = await session.get(Tenant, ctx.conv.tenant_id)
    try:
        async with ctx.svc._client_for_tenant(tenant) as client:
            result = await client.get_pincode(pin, priority="interactive")
    except (TMSError, LookupError):
        return "unknown"
    if not result.valid:
        return "invalid"
    return "serviceable" if result.serviceable else "unserviceable"


async def latest_operation(svc: "ChatService", conversation_id: str) -> Operation | None:
    async with svc._sm() as session:
        return (await session.execute(select(Operation).where(Operation.conversation_id == conversation_id)
                                      .order_by(Operation.created_at.desc()))).scalars().first()
