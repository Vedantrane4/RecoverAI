"""Per-brand policy. A brand can restrict which recovery actions the agent may offer and which
languages it uses. It can never weaken STOP, consent, ownership or the date and PIN rules:
those are enforced in code regardless of policy (P6 adds the editor)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import BrandPolicy
from app.rules import DEFAULT_ALLOWED_ACTIONS

SAFETY_ACTIONS = frozenset({"opt_out"})  # always allowed: a brand cannot disable STOP


async def brand_tone(session: AsyncSession, tenant_id: str, brand: str | None) -> str:
    row = (await session.execute(select(BrandPolicy.tone).where(
        BrandPolicy.tenant_id == tenant_id, BrandPolicy.brand == (brand or "")))).scalar_one_or_none()
    return row or "friendly"


async def allowed_actions(session: AsyncSession, tenant_id: str, brand: str | None) -> frozenset[str]:
    row = (await session.execute(select(BrandPolicy).where(
        BrandPolicy.tenant_id == tenant_id, BrandPolicy.brand == (brand or "")))).scalar_one_or_none()
    if row is None:
        return DEFAULT_ALLOWED_ACTIONS
    return frozenset(a for a in row.allowed_actions if a in DEFAULT_ALLOWED_ACTIONS) | SAFETY_ACTIONS
