"""TMS response models.

Read shapes were confirmed against a private sandbox tenant on 2026-12-21 with
``python -m app.cli.tms_setup inspect`` (redacted output in docs/tms-contract.md).
Write response shapes are not yet confirmed (P2).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class NdrCustomer(_Model):
    name: str | None = None
    phone: str | None = None
    preferred_language: str | None = None


class NdrAddress(_Model):
    line1: str | None = None
    landmark: str | None = None
    city: str | None = None
    pincode: str | None = None


class NdrRecord(_Model):
    ndr_id: str = Field(min_length=1, max_length=64)
    awb: str = Field(min_length=1, max_length=64)
    brand: str | None = None
    reason_code: str = Field(min_length=1, max_length=64)
    courier_remark: str | None = None
    attempt_no: int | None = None
    attempted_at: datetime | None = None
    payment_mode: str | None = None
    cod_amount: int | float | None = None
    customer: NdrCustomer = Field(default_factory=NdrCustomer)
    address: NdrAddress = Field(default_factory=NdrAddress)
    # Present on ?awb= lookups; absent on paginated listings (listing is filtered by status).
    status: str | None = None


class NdrPage(_Model):
    data: list[dict[str, Any]]
    page: int
    per_page: int
    total: int | None = None
    next_page: int | None = None


class TimelineEntry(_Model):
    at: datetime | None = None
    event: str
    detail: str | None = None


class Shipment(_Model):
    awb: str
    brand: str | None = None
    status: str | None = None
    payment_mode: str | None = None
    address: NdrAddress = Field(default_factory=NdrAddress)
    next_attempt: Any = None
    payment_link: str | None = None
    opted_out: bool | None = None
    timeline: list[TimelineEntry] = Field(default_factory=list)


class Pincode(_Model):
    pincode: str
    valid: bool
    serviceable: bool
