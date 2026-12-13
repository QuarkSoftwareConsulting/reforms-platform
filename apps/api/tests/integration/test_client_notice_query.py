"""Consulta del job de avisos al cliente contra Postgres (issue #83)."""

from __future__ import annotations

from datetime import timedelta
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
FROM = NOW - timedelta(days=7)


async def lead_with(
    session: AsyncSession,
    category: Category,
    professional: Professional,
    *,
    status: PurchaseStatus | None = PurchaseStatus.PAID,
    **kwargs: object,
) -> UUID:
    lead = await SqlAlchemyLeadRepository(session).add(
        make_lead(category_id=category.id, max_purchases=5, **kwargs)
    )
    if status is not None:
        await SqlAlchemyPurchaseRepository(session).add(
            make_purchase(lead_id=lead.id, professional_id=professional.id, status=status)
        )
    await session.commit()
    return lead.id


async def awaiting(session: AsyncSession) -> list[UUID]:
    return await SqlAlchemyLeadRepository(session).list_awaiting_client_notice(
        published_from=FROM, published_until=UNTIL, notice_kind=OUTBOX_KIND, limit=50
    )


async def test_lists_only_leads_that_still_await_the_notice(
    session: AsyncSession, carpentry: Category, madrid_carpenter: Professional
) -> None:
    due = await lead_with(session, carpentry, madrid_carpenter)
    on_the_edge = await lead_with(session, carpentry, madrid_carpenter, published_at=UNTIL)
    too_recent = await lead_with(
        session, carpentry, madrid_carpenter, published_at=UNTIL + timedelta(seconds=1)
    )
    too_old = await lead_with(
        session, carpentry, madrid_carpenter, published_at=FROM - timedelta(seconds=1)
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
    for excluded in (too_recent, too_old, refunded_only, no_purchase, no_email, noticed):
        assert excluded not in found


async def test_respects_the_limit_oldest_first(
    session: AsyncSession, carpentry: Category, madrid_carpenter: Professional
) -> None:
    older = await lead_with(
        session, carpentry, madrid_carpenter, published_at=NOW - timedelta(hours=2)
    )
    await lead_with(session, carpentry, madrid_carpenter, published_at=NOW)

    found = await SqlAlchemyLeadRepository(session).list_awaiting_client_notice(
        published_from=FROM, published_until=UNTIL, notice_kind=OUTBOX_KIND, limit=1
    )

    assert found == [older]
