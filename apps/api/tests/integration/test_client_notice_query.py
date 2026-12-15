"""Consulta del job de avisos al cliente contra Postgres (issue #83)."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ports import EmailMessage
from app.application.use_cases import EmailOutbox
from app.application.use_cases.lead_completed_notice import OUTBOX_KIND
from app.domain.models import Category, Professional, PurchaseStatus
from app.domain.value_objects import Email
from app.infrastructure.adapters.clock import Uuid4Generator
from app.infrastructure.adapters.db.repositories import (
    SqlAlchemyLeadRepository,
    SqlAlchemyOutboundEmailRepository,
    SqlAlchemyPurchaseRepository,
)
from tests.factories import NOW, make_contact, make_lead, make_purchase
from tests.fakes import FakeClock

pytestmark = pytest.mark.integration

UNTIL = NOW + timedelta(hours=1)


async def lead_with(
    session: AsyncSession,
    category: Category,
    professional: Professional,
    *,
    status: PurchaseStatus | None = PurchaseStatus.PAID,
    paid_at: datetime = NOW,
    **kwargs: object,
) -> UUID:
    lead = await SqlAlchemyLeadRepository(session).add(
        make_lead(category_id=category.id, max_purchases=5, **kwargs)
    )
    if status is not None:
        await SqlAlchemyPurchaseRepository(session).add(
            make_purchase(
                lead_id=lead.id, professional_id=professional.id, status=status, paid_at=paid_at
            )
        )
    await session.commit()
    return lead.id


async def awaiting(session: AsyncSession) -> list[UUID]:
    return [
        lead_id
        for _, lead_id in await SqlAlchemyLeadRepository(session).list_awaiting_client_notice(
            published_until=UNTIL, notice_kind=OUTBOX_KIND, limit=50
        )
    ]


async def test_lists_only_leads_that_still_await_the_notice(
    session: AsyncSession, carpentry: Category, madrid_carpenter: Professional
) -> None:
    due = await lead_with(session, carpentry, madrid_carpenter)
    on_the_edge = await lead_with(
        session, carpentry, madrid_carpenter, published_at=UNTIL, paid_at=UNTIL
    )
    too_recent = await lead_with(
        session, carpentry, madrid_carpenter, published_at=UNTIL + timedelta(seconds=1)
    )
    at_cutoff = await lead_with(
        session, carpentry, madrid_carpenter, paid_at=NOW + timedelta(hours=24)
    )
    refunded_only = await lead_with(
        session, carpentry, madrid_carpenter, status=PurchaseStatus.REFUNDED
    )
    no_purchase = await lead_with(session, carpentry, madrid_carpenter, status=None)
    no_email = await lead_with(
        session, carpentry, madrid_carpenter, contact=make_contact(email=None)
    )
    noticed = await lead_with(session, carpentry, madrid_carpenter)
    await EmailOutbox(
        emails=SqlAlchemyOutboundEmailRepository(session),
        clock=FakeClock(NOW),
        ids=Uuid4Generator(),
    ).enqueue(
        kind=OUTBOX_KIND,
        business_key=str(noticed),
        message=EmailMessage(to=Email("ana@example.com"), subject="Aviso", text="Hola"),
    )
    # Otro tipo de correo con la misma clave no cuenta como aviso al cliente.
    await EmailOutbox(
        emails=SqlAlchemyOutboundEmailRepository(session),
        clock=FakeClock(NOW),
        ids=Uuid4Generator(),
    ).enqueue(
        kind="daily_digest",
        business_key=str(due),
        message=EmailMessage(to=Email("pro@example.com"), subject="Resumen", text="Hola"),
    )
    await session.commit()

    found = await awaiting(session)

    assert due in found
    assert on_the_edge in found
    for excluded in (too_recent, at_cutoff, refunded_only, no_purchase, no_email, noticed):
        assert excluded not in found


async def test_respects_the_limit_oldest_first(
    session: AsyncSession, carpentry: Category, madrid_carpenter: Professional
) -> None:
    older = await lead_with(
        session, carpentry, madrid_carpenter, published_at=NOW - timedelta(hours=2)
    )
    newer = await lead_with(session, carpentry, madrid_carpenter, published_at=NOW)
    repo = SqlAlchemyLeadRepository(session)

    found = await repo.list_awaiting_client_notice(
        published_until=UNTIL, notice_kind=OUTBOX_KIND, limit=1
    )
    assert found == [(NOW - timedelta(hours=2), older)]
    assert await repo.list_awaiting_client_notice(
        published_until=UNTIL, notice_kind=OUTBOX_KIND, limit=1, after=found[0]
    ) == [(NOW, newer)]


async def test_summary_keeps_paid_purchase_behind_closed_reservations(
    session: AsyncSession, carpentry: Category, madrid_carpenter: Professional
) -> None:
    lead_id = await lead_with(session, carpentry, madrid_carpenter)
    repo = SqlAlchemyPurchaseRepository(session)
    for _ in range(100):
        await repo.add(
            make_purchase(
                lead_id=lead_id,
                professional_id=madrid_carpenter.id,
                status=PurchaseStatus.EXPIRED,
                created_at=NOW + timedelta(hours=1),
            )
        )

    [paid] = await repo.list_paid_for_lead_before(lead_id, paid_before=NOW + timedelta(hours=24))
    assert paid.paid_at == NOW
