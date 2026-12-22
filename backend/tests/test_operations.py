"""Operation ledger: consent binding, lost responses, reconciliation, guards, restart recovery.

Every scenario asserts the remote side effects at the fake TMS (timeline entries), distinct
Idempotency-Keys and customer success messages, not only local state.
"""
from __future__ import annotations

import asyncio
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import func, select, update

from app.models import Conversation, Message, OpsAlert, Operation, Proposal, TimelineEvent
from app.operations import GuardError, OperationService
from app.tms.fake import Fault, synthetic_ndr
from tests.conftest import KEY_A, Env

WED = date(2026, 12, 23)  # fake clock: Monday 21 December 2026, 10:00 IST


async def _conversation(env: Env, *, language: str | None = None, i: int = 1) -> tuple[str, str]:
    ndr = synthetic_ndr(i, language=language)
    env.tms.tenant(KEY_A).ndrs.append(ndr)
    env.tms.seed_shipment_from_ndr(KEY_A, ndr)
    async with env.svc.tms_client(env.tenant_a) as c:
        await env.svc.ingestion.poll(env.tenant_a, c)
    async with env.svc.sessionmaker() as s:
        conv_id = (await s.execute(select(Conversation.id).order_by(Conversation.created_at.desc()))).scalars().first()
    return conv_id, ndr["awb"]


def _writes(env: Env, awb: str) -> list:
    return [c for c in env.tms.writes() if c.path == f"/v1/shipments/{awb}/reattempt"]


async def _messages(env: Env, conv_id: str, kind: str | None = None) -> list[Message]:
    async with env.svc.sessionmaker() as s:
        q = select(Message).where(Message.conversation_id == conv_id)
        if kind:
            q = q.where(Message.kind == kind)
        return list((await s.execute(q)).scalars())


async def _events(env: Env, conv_id: str, event_type: str) -> int:
    async with env.svc.sessionmaker() as s:
        return (await s.execute(select(func.count()).select_from(TimelineEvent).where(
            TimelineEvent.conversation_id == conv_id, TimelineEvent.event_type == event_type))).scalar_one()


async def _assert_exactly_once(env: Env, conv_id: str, awb: str, op: Operation) -> None:
    assert op.status == "SUCCEEDED"
    assert env.tms.committed_effects(KEY_A, awb) == 1, "remote side effects"
    assert {w.idempotency_key for w in _writes(env, awb)} == {op.id}, "distinct operation keys"
    assert len(await _messages(env, conv_id, "reattempt.verified")) == 1, "success messages"
    assert await _events(env, conv_id, "operation.verified") == 1


# ---- happy path and consent ---------------------------------------------------------
async def test_confirmed_reschedule_end_to_end(env: Env) -> None:
    conv, awb = await _conversation(env, language="en")
    p = await env.svc.operations.propose_reattempt(conv, WED, "afternoon")
    op = await env.svc.operations.confirm(conv, p.version)
    op = await env.svc.operations.process(op.id)
    await _assert_exactly_once(env, conv, awb, op)
    assert _writes(env, awb)[0].body == {"date": "2026-12-23", "slot": "afternoon", "note": "Customer confirmed"}
    assert env.tms.tenant(KEY_A).shipments[awb]["next_attempt"] == {"date": "2026-12-23", "slot": "afternoon"}
    [msg] = await _messages(env, conv, "reattempt.verified")
    assert msg.protected_text == "Done. Your delivery is booked for 23 December, Wednesday, afternoon slot."
    assert op.remote_evidence["source"] == "write_response"


async def test_hinglish_correction_invalidates_first_consent(env: Env) -> None:
    """Playbook page 15: 'Parso subah' then 'Nahi, afternoon mein' then 'Haan'."""
    conv, awb = await _conversation(env, language="hinglish")
    v1 = await env.svc.operations.propose_reattempt(conv, WED, "morning")
    v2 = await env.svc.operations.propose_reattempt(conv, WED, "afternoon")
    assert (v1.version, v2.version) == (1, 2)
    with pytest.raises(GuardError, match="stale_proposal"):
        await env.svc.operations.confirm(conv, v1.version)
    op = await env.svc.operations.process((await env.svc.operations.confirm(conv, v2.version)).id)
    await _assert_exactly_once(env, conv, awb, op)
    assert [w.body["slot"] for w in _writes(env, awb)] == ["afternoon"]  # morning never booked
    [msg] = await _messages(env, conv, "reattempt.verified")
    assert msg.protected_text == "23 December ka afternoon slot book ho gaya hai."
    async with env.svc.sessionmaker() as s:
        statuses = dict((await s.execute(select(Proposal.version, Proposal.status)
                                         .where(Proposal.conversation_id == conv))).all())
    assert statuses == {1: "SUPERSEDED", 2: "CONFIRMED"}


async def test_bare_yes_with_no_proposal_cannot_act(env: Env) -> None:
    """Challenge 32."""
    conv, awb = await _conversation(env)
    with pytest.raises(GuardError, match="no_proposal"):
        await env.svc.operations.confirm(conv, None)
    with pytest.raises(GuardError, match="no_proposal"):
        await env.svc.operations.confirm(conv, 1)
    assert _writes(env, awb) == []


async def test_two_concurrent_yes_turns_create_one_operation_and_one_booking(env: Env) -> None:
    """Challenge 02."""
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "evening")
    a, b = await asyncio.gather(env.svc.operations.confirm(conv, p.version), env.svc.operations.confirm(conv, p.version))
    assert a.id == b.id
    await asyncio.gather(env.svc.operations.process(a.id), env.svc.operations.process(b.id))
    await _assert_exactly_once(env, conv, awb, await env.svc.operations.get(a.id))
    async with env.svc.sessionmaker() as s:
        assert (await s.execute(select(func.count()).select_from(Operation))).scalar_one() == 1


async def test_consent_is_revalidated_at_confirmation_across_ist_midnight(env: Env) -> None:
    """Challenge 15: a proposal for today becomes invalid after IST midnight."""
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, date(2026, 12, 21), "evening")
    env.clock.advance(timedelta(hours=14))  # Tuesday 00:00 IST
    with pytest.raises(GuardError, match="date_in_past"):
        await env.svc.operations.confirm(conv, p.version)
    assert _writes(env, awb) == []


@pytest.mark.parametrize("bad, code", [(date(2026, 12, 25), "beyond_horizon"), (date(2026, 12, 27), "beyond_horizon"),
                                       (date(2026, 12, 20), "date_in_past")])
async def test_invalid_dates_never_become_proposals(env: Env, bad: date, code: str) -> None:
    conv, awb = await _conversation(env)
    with pytest.raises(GuardError, match=code):
        await env.svc.operations.propose_reattempt(conv, bad, "morning")
    assert _writes(env, awb) == []


async def test_sunday_inside_horizon_is_rejected(env: Env) -> None:
    """Challenge 04 rule part: Saturday customer asks for tomorrow (Sunday)."""
    env.clock.advance(timedelta(days=5))  # Saturday 26 December
    conv, awb = await _conversation(env)
    with pytest.raises(GuardError, match="sunday"):
        await env.svc.operations.propose_reattempt(conv, date(2026, 12, 27), "morning")
    assert _writes(env, awb) == []


# ---- lost responses and reconciliation ----------------------------------------------
async def test_commit_then_lost_response_is_reconciled_from_timeline(env: Env) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "afternoon")
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", commit_then_drop=True))
    op = await env.svc.operations.process((await env.svc.operations.confirm(conv, p.version)).id)
    await _assert_exactly_once(env, conv, awb, op)
    assert len(_writes(env, awb)) == 1  # no resend: the new remote event proved the commit
    assert op.remote_evidence["source"] == "timeline"
    assert op.remote_evidence["matched_event"]["event"] == "REATTEMPT_SCHEDULED"
    assert await _events(env, conv, "operation.unknown") == 1


async def test_disconnect_before_commit_is_resent_with_same_key(env: Env) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "morning")
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", raise_error=httpx.ConnectError))
    op = await env.svc.operations.process((await env.svc.operations.confirm(conv, p.version)).id)
    assert op.status == "PENDING" and op.next_check_at is not None
    assert env.tms.committed_effects(KEY_A, awb) == 0
    assert await _messages(env, conv) == []  # nothing claimed
    env.clock.advance(timedelta(seconds=10))
    [op] = await env.svc.operations.run_due()
    await _assert_exactly_once(env, conv, awb, op)
    assert len(_writes(env, awb)) == 2 and op.attempts == 2


async def test_ambiguous_5xx_without_commit_and_old_matching_slot_is_not_success(env: Env) -> None:
    """Challenge 27: the shipment already shows the proposed slot from an old booking."""
    conv, awb = await _conversation(env)
    env.tms.tenant(KEY_A).shipments[awb]["next_attempt"] = {"date": "2026-12-23", "slot": "afternoon"}
    p = await env.svc.operations.propose_reattempt(conv, WED, "afternoon")
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", status=503))
    op = await env.svc.operations.process((await env.svc.operations.confirm(conv, p.version)).id)
    # Reconcile found no new event, so it did not infer success; it resent the same bytes and key.
    await _assert_exactly_once(env, conv, awb, op)
    assert len(_writes(env, awb)) == 2
    assert op.remote_evidence["source"] == "write_response"


async def test_delayed_visibility_resend_is_deduplicated_by_the_tms(env: Env) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "evening")
    env.tms.timeline_lag = timedelta(seconds=60)
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", commit_then_drop=True))
    op = await env.svc.operations.process((await env.svc.operations.confirm(conv, p.version)).id)
    await _assert_exactly_once(env, conv, awb, op)
    assert [w.outcome for w in _writes(env, awb)] == ["committed_then_dropped", "replayed"]


async def test_competing_update_after_our_commit_goes_to_review(env: Env) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "afternoon")
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", commit_then_drop=True))
    env.tms.post_commit_hook = lambda key, a, action: env.tms.apply_direct_reattempt(
        key, a, "2026-12-24", "evening", "Changed by desk")
    op = await env.svc.operations.process((await env.svc.operations.confirm(conv, p.version)).id)
    assert op.status == "NEEDS_REVIEW" and op.review_reason == "superseded"
    assert len(_writes(env, awb)) == 1  # never resent over someone else's change
    assert await _messages(env, conv, "reattempt.verified") == []
    assert len(await _messages(env, conv, "reattempt.review")) == 1
    async with env.svc.sessionmaker() as s:
        kinds = set((await s.execute(select(OpsAlert.kind))).scalars())
        state = (await s.get(Conversation, conv)).state
    assert "operation_needs_review" in kinds and state == "REVIEW"


async def test_competing_update_without_our_commit_is_a_conflict(env: Env) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "afternoon")
    op = await env.svc.operations.confirm(conv, p.version)
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", status=502))

    def compete(request: httpx.Request, response: httpx.Response) -> None:
        # Right after our uncommitted POST fails, someone else books another slot at the TMS.
        if request.method == "POST" and response.status_code == 502:
            env.tms.apply_direct_reattempt(KEY_A, awb, "2026-12-22", "morning", "Changed by desk")

    env.tms.after_response_hook = compete
    op = await env.svc.operations.process(op.id)
    assert op.status == "NEEDS_REVIEW" and op.review_reason == "conflict"
    assert len(_writes(env, awb)) == 1
    assert env.tms.tenant(KEY_A).shipments[awb]["next_attempt"] == {"date": "2026-12-22", "slot": "morning"}
    assert await _messages(env, conv, "reattempt.verified") == []


async def test_tms_rejection_fails_honestly(env: Env) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "afternoon")
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", status=422))
    op = await env.svc.operations.process((await env.svc.operations.confirm(conv, p.version)).id)
    assert op.status == "FAILED"
    assert await _messages(env, conv, "reattempt.verified") == []
    assert len(await _messages(env, conv, "reattempt.rejected")) == 1


# ---- guards before dispatch ---------------------------------------------------------
@pytest.mark.parametrize("change, reason", [({"opted_out": True}, "opted_out"),
                                            ({"owner": "operator:fatima"}, "human_owner")])
async def test_stop_or_takeover_after_confirmation_cancels_before_send(env: Env, change: dict, reason: str) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "afternoon")
    op = await env.svc.operations.confirm(conv, p.version)
    async with env.svc.sessionmaker() as s, s.begin():
        await s.execute(update(Conversation).where(Conversation.id == conv).values(**change))
    op = await env.svc.operations.process(op.id)
    assert op.status == "CANCELLED" and op.review_reason == reason
    assert _writes(env, awb) == [] and await _messages(env, conv) == []


async def test_stop_after_ambiguous_send_never_resends(env: Env) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "afternoon")
    env.tms.add_fault(Fault(method="POST", path=f"/v1/shipments/{awb}/reattempt", status=503))

    def tms_reads_fail_after_post(request: httpx.Request, response: httpx.Response) -> None:
        if request.method == "POST" and response.status_code == 503:
            env.tms.add_fault(Fault(method="GET", path=f"/v1/shipments/{awb}", status=500, times=100))

    env.tms.after_response_hook = tms_reads_fail_after_post
    op = await env.svc.operations.process((await env.svc.operations.confirm(conv, p.version)).id)
    assert op.status == "UNKNOWN"  # sent ambiguously and could not read remote history yet
    env.tms.after_response_hook = None
    async with env.svc.sessionmaker() as s, s.begin():
        await s.execute(update(Conversation).where(Conversation.id == conv).values(opted_out=True))
    env.tms.faults.clear()
    env.clock.advance(timedelta(minutes=5))
    [op] = await env.svc.operations.run_due()
    assert op.status == "NEEDS_REVIEW" and op.review_reason == "unverified_opted_out"
    assert len(_writes(env, awb)) == 1 and env.tms.committed_effects(KEY_A, awb) == 0
    assert await _messages(env, conv) == []  # suppressed customer gets nothing


# ---- restart recovery (in-process) --------------------------------------------------
async def test_expired_lease_after_dispatch_is_recovered_and_reconciled(env: Env) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "afternoon")
    op = await env.svc.operations.confirm(conv, p.version)
    # A previous worker claimed it, snapshotted, sent it (TMS committed), then died.
    assert await env.svc.operations._claim(op.id, "PENDING", count_attempt=True)
    async with env.svc.tms_client(env.tenant_a) as c:
        shipment = await c.get_shipment(awb)
        from app.operations import _entry_fp

        await env.svc.operations._update(op.id, dispatched_at=env.clock.now(), pre_snapshot={
            "count": len(shipment.timeline), "seen": [_entry_fp(e) for e in shipment.timeline],
            "next_attempt": shipment.next_attempt})
        await c.write(awb, "reattempt", op.payload_bytes, op.id)
    assert (await env.svc.operations.run_due()) == []  # lease still held
    env.clock.advance(env.svc.operations.policy.lease + timedelta(seconds=1))
    [op] = await env.svc.operations.run_due()
    await _assert_exactly_once(env, conv, awb, op)
    assert len(_writes(env, awb)) == 1


async def test_expired_lease_before_send_is_dispatched(env: Env) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "morning")
    op = await env.svc.operations.confirm(conv, p.version)
    assert await env.svc.operations._claim(op.id, "PENDING", count_attempt=True)  # claimed, then crashed
    env.clock.advance(env.svc.operations.policy.lease + timedelta(seconds=1))
    [op] = await env.svc.operations.run_due()
    await _assert_exactly_once(env, conv, awb, op)


async def test_two_workers_cannot_both_dispatch(env: Env) -> None:
    conv, awb = await _conversation(env)
    p = await env.svc.operations.propose_reattempt(conv, WED, "evening")
    op = await env.svc.operations.confirm(conv, p.version)
    other = OperationService(env.svc.sessionmaker, env.clock, env.svc.tms_client, worker_id="worker-2")
    await asyncio.gather(env.svc.operations.process(op.id), other.process(op.id))
    await _assert_exactly_once(env, conv, awb, await env.svc.operations.get(op.id))
