"""Durable records for P1: tenants, deduplicated NDR events, conversations, rate budget, alerts.

Columns named ``protected_*`` hold customer personal data (name, phone, address, courier
remark). They are never logged, never sent to a model and never exposed to the safe timeline.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (JSON, Boolean, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text,
                        UniqueConstraint, false)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def new_id() -> str:
    return uuid.uuid4().hex


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    # configured: key in a named secret (key_ref). evaluator: key supplied by an evaluator call,
    # stored encrypted (key_ciphertext) and usable only until credential_expires_at.
    kind: Mapped[str] = mapped_column(String(16), default="configured", server_default="configured")
    # Which TMS this tenant's data lives in (fake | fake_http | http). A process only touches
    # tenants whose data_source matches its own TMS_PROVIDER, so synthetic and live data never mix.
    data_source: Mapped[str] = mapped_column(String(16), default="fake", server_default="fake")
    # Name of the environment variable / secret holding the TMS key (configured tenants).
    key_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    key_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Non-reversible fingerprint used to scope the shared rate budget per key.
    key_fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    # SHA-256 of the unguessable webhook path token.
    webhook_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class NdrEvent(Base):
    __tablename__ = "ndr_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ndr_id", name="uq_ndr_events_tenant_ndr"),
        Index("ix_ndr_events_tenant_awb", "tenant_id", "awb"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    ndr_id: Mapped[str] = mapped_column(String(64))
    awb: Mapped[str] = mapped_column(String(64))
    brand: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reason_code: Mapped[str] = mapped_column(String(64))
    attempt_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    preferred_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open")
    first_source: Mapped[str] = mapped_column(String(16))  # poll | webhook
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    protected_customer: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    protected_address: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    protected_courier_remark: Mapped[str | None] = mapped_column(String(500), nullable=True)


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("ndr_event_id", name="uq_conversations_ndr_event"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    ndr_event_id: Mapped[str] = mapped_column(ForeignKey("ndr_events.id", ondelete="CASCADE"))
    state: Mapped[str] = mapped_column(String(32), default="OPEN")
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # "bot" or "operator:<id>". Automation acts only while the bot owns the conversation.
    owner: Mapped[str] = mapped_column(String(64), default="bot", server_default="bot")
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Normalised collected fields (e.g. {"date": ..., "slot": ...}) plus clarification counters.
    draft: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class BrandPolicy(Base):
    __tablename__ = "brand_policies"
    __table_args__ = (UniqueConstraint("tenant_id", "brand", name="uq_brand_policies_tenant_brand"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    brand: Mapped[str] = mapped_column(String(120))
    version: Mapped[int] = mapped_column(Integer, default=1)
    allowed_actions: Mapped[list[str]] = mapped_column(JSON)
    enabled_languages: Mapped[list[str]] = mapped_column(JSON)
    tone: Mapped[str] = mapped_column(String(16), default="friendly", server_default="friendly")
    support_contact: Mapped[str | None] = mapped_column(String(120), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Job(Base):
    """Durable scheduled work. Unique per (conversation, job_type): one reminder, one handoff,
    one TMS opt-out sync per conversation, whatever the number of workers or restarts."""

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("conversation_id", "job_type", name="uq_jobs_conversation_type"),
        Index("ix_jobs_status_due", "status", "due_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # also the Idempotency-Key for TMS jobs
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    job_type: Mapped[str] = mapped_column(String(32))  # reminder | handoff | tms_opt_out
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # PENDING | RUNNING | DONE | CANCELLED | FAILED
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(80), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OptOut(Base):
    """Recipient-level suppression. ``recipient_token`` is an HMAC of the phone number scoped to the
    tenant; the phone itself is not stored here. Any conversation for the same recipient is suppressed."""

    __tablename__ = "opt_outs"
    __table_args__ = (UniqueConstraint("tenant_id", "recipient_token", name="uq_opt_outs_tenant_recipient"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    recipient_token: Mapped[str] = mapped_column(String(64))
    source_conversation_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Operator(Base):
    """Desk user. ``tenant_ids`` limits which tenants they can read, stream or change ("*" = all)."""

    __tablename__ = "operators"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16))  # viewer (read-only) | operator | admin (may edit policy)
    tenant_ids: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OperatorSession(Base):
    __tablename__ = "operator_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha256 of the cookie value
    operator_id: Mapped[str] = mapped_column(ForeignKey("operators.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ChatSession(Base):
    """Opaque, expiring handle to a conversation. Evaluator conversation IDs and customer chat
    links are both sessions; the token is never derived from the conversation or the key."""

    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # secrets.token_urlsafe(32)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(16))  # eval | web
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Proposal(Base):
    """A versioned, read-back change the customer must explicitly confirm. A correction is vN+1."""

    __tablename__ = "proposals"
    __table_args__ = (UniqueConstraint("conversation_id", "version", name="uq_proposals_conversation_version"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    ndr_event_id: Mapped[str] = mapped_column(ForeignKey("ndr_events.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")  # PENDING|CONFIRMED|SUPERSEDED
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Operation(Base):
    """Durable ledger entry for one shipment mutation. ``id`` is sent as the Idempotency-Key."""

    __tablename__ = "operations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ndr_event_id", "proposal_version", name="uq_operations_tenant_ndr_version"),
        UniqueConstraint("proposal_id", name="uq_operations_proposal"),
        Index("ix_operations_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # random UUID4
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    ndr_event_id: Mapped[str] = mapped_column(ForeignKey("ndr_events.id", ondelete="CASCADE"))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    proposal_id: Mapped[str] = mapped_column(ForeignKey("proposals.id", ondelete="CASCADE"))
    proposal_version: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(32))
    awb: Mapped[str] = mapped_column(String(64))
    payload_bytes: Mapped[bytes] = mapped_column(LargeBinary)
    payload_hash: Mapped[str] = mapped_column(String(64))
    # PENDING|DISPATCHING|UNKNOWN|SUCCEEDED|FAILED|NEEDS_REVIEW|CANCELLED
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(80), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reconcile_checks: Mapped[int] = mapped_column(Integer, default=0)
    pre_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    remote_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(64), nullable=True)
    review_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TimelineEvent(Base):
    """Safe, append-only desk timeline. ``id`` is the monotonic sequence. No personal data."""

    __tablename__ = "timeline_events"
    __table_args__ = (
        UniqueConstraint("correlation_id", "event_type", name="uq_timeline_correlation_type"),
        Index("ix_timeline_events_conversation", "conversation_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"),
                                                        nullable=True)
    actor: Mapped[str] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(64))
    # Unique per (correlation_id, event_type) when set, e.g. one "operation.verified" per operation.
    correlation_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Message(Base):
    """Chat transcript. ``protected_text`` is customer-facing content and may contain personal data."""

    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "send_id", name="uq_messages_conversation_send"),
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    direction: Mapped[str] = mapped_column(String(8))  # in | out
    sender: Mapped[str] = mapped_column(String(64))  # customer | bot | operator:<id>
    send_id: Mapped[str] = mapped_column(String(120))  # idempotency for sends and inbound IDs
    kind: Mapped[str] = mapped_column(String(48))  # e.g. reattempt.verified, reattempt.review
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    protected_text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RateReservation(Base):
    """One row per TMS request attempt (reads, writes and retries), scoped by key fingerprint."""

    __tablename__ = "rate_reservations"
    __table_args__ = (Index("ix_rate_reservations_key_at", "key_fingerprint", "reserved_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key_fingerprint: Mapped[str] = mapped_column(String(64))
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    priority: Mapped[str] = mapped_column(String(16))


class OpsAlert(Base):
    __tablename__ = "ops_alerts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True)
    kind: Mapped[str] = mapped_column(String(64))
    # Safe, non-personal detail only (e.g. page numbers, cursor reference).
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
