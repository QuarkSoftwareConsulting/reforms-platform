"""Cola de correos contra Postgres: clave unica y entrega concurrente (issue #78)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.application.ports import EmailMessage, EmailPort
from app.application.use_cases import DeliverPendingEmails, EmailOutbox
from app.domain.models import OutboundEmailStatus
from app.domain.value_objects import Email
from app.infrastructure.adapters.clock import Uuid4Generator
from app.infrastructure.adapters.db.models import OutboundEmailRow
from app.infrastructure.adapters.db.repositories import SqlAlchemyOutboundEmailRepository
from app.infrastructure.adapters.db.session import SqlAlchemyUnitOfWork
from tests.fakes import FakeClock

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def message(n: int = 0) -> EmailMessage:
    return EmailMessage(
        to=Email(f"pro{n}@example.com"), subject="Tus solicitudes", text="Hola", html="<p>Hola</p>"
    )


async def enqueue(session: AsyncSession, key: str, n: int = 0) -> bool:
    outbox = EmailOutbox(
        emails=SqlAlchemyOutboundEmailRepository(session),
        clock=FakeClock(NOW),
        ids=Uuid4Generator(),
    )
    created = await outbox.enqueue(kind="daily_digest", business_key=key, message=message(n))
    await session.commit()
    return created


async def test_enqueue_twice_the_same_fact_leaves_a_single_row(session: AsyncSession) -> None:
    assert await enqueue(session, "pro-1:2026-12-12")
    assert not await enqueue(session, "pro-1:2026-12-12", n=9)
    assert await enqueue(session, "pro-2:2026-12-12")

    rows = (await session.execute(select(OutboundEmailRow))).scalars().all()
    assert len(rows) == 2
    first = next(r for r in rows if r.business_key == "pro-1:2026-12-12")
    # El duplicado no pisa el original.
    assert first.recipient == "pro0@example.com"
    assert first.status is OutboundEmailStatus.PENDING


async def test_headers_survive_the_round_trip(session: AsyncSession) -> None:
    headers = {"List-Unsubscribe": "<https://api.example.com/baja?token=t>"}
    outbox = EmailOutbox(
        emails=SqlAlchemyOutboundEmailRepository(session),
        clock=FakeClock(NOW),
        ids=Uuid4Generator(),
    )
    await outbox.enqueue(
        kind="daily_digest",
        business_key="pro-1:2026-12-12",
        message=EmailMessage(to=Email("pro@example.com"), subject="s", text="t", headers=headers),
    )
    await enqueue(session, "sin-cabeceras")

    await session.commit()

    rows = (await session.execute(select(OutboundEmailRow))).scalars().all()
    assert {r.business_key: r.headers for r in rows} == {
        "pro-1:2026-12-12": headers,
        "sin-cabeceras": {},
    }


async def test_simultaneous_enqueue_of_the_same_fact_keeps_one(
    engine: AsyncEngine,
    session: AsyncSession,  # vacia las tablas antes del test
) -> None:
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    async def attempt() -> bool:
        async with factory() as own:
            return await enqueue(own, "lead-7:buyers")

    results = await asyncio.wait_for(asyncio.gather(*(attempt() for _ in range(5))), timeout=20)
    assert sorted(results) == [False] * 4 + [True]


async def test_claim_skips_future_and_closed_emails(session: AsyncSession) -> None:
    await enqueue(session, "a")
    repo = SqlAlchemyOutboundEmailRepository(session)

    claimed = await repo.claim_next_due(now=NOW)
    assert claimed is not None
    claimed.record_failure(NOW, reason="EMAIL_DELIVERY_UNAVAILABLE")
    await repo.update(claimed)
    await session.commit()

    assert await repo.claim_next_due(now=NOW + timedelta(minutes=4)) is None
    again = await repo.claim_next_due(now=NOW + timedelta(minutes=5))
    assert again is not None
    assert again.attempts == 1
    again.mark_sent(NOW + timedelta(minutes=5))
    await repo.update(again)
    await session.commit()

    assert await repo.claim_next_due(now=NOW + timedelta(days=1)) is None
    row = (await session.execute(select(OutboundEmailRow))).scalar_one()
    await session.refresh(row)
    assert row.status is OutboundEmailStatus.SENT
    assert row.sent_at == NOW + timedelta(minutes=5)
    assert row.next_attempt_at is None


class SlowSender(EmailPort):
    """Tarda en enviar: da tiempo a que la otra ejecucion intente coger el mismo correo."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, message: EmailMessage) -> None:
        await asyncio.sleep(0.05)
        self.sent.append(message.to.value)


async def test_two_simultaneous_runs_never_send_the_same_email(
    engine: AsyncEngine,
    session: AsyncSession,  # vacia las tablas antes del test
) -> None:
    """Dos ejecuciones del job en sesiones distintas, como dos instancias de cron.

    Validado quitando `with_for_update(skip_locked=True)` del repositorio: las dos
    leen el mismo pendiente y salen correos duplicados.
    """
    for n in range(6):
        await enqueue(session, f"lead-{n}", n=n)

    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    sender = SlowSender()

    async def run() -> int:
        async with factory() as own:
            job = DeliverPendingEmails(
                emails=SqlAlchemyOutboundEmailRepository(own),
                sender=sender,
                clock=FakeClock(NOW),
                uow=SqlAlchemyUnitOfWork(own),
            )
            return (await job.execute()).sent

    totals = await asyncio.wait_for(asyncio.gather(run(), run()), timeout=30)

    assert sorted(sender.sent) == sorted(f"pro{n}@example.com" for n in range(6))
    assert sum(totals) == 6
    # Las dos trabajaron: si una esperase a la otra, SKIP LOCKED no estaria actuando.
    assert all(t > 0 for t in totals)
    statuses = (await session.execute(select(OutboundEmailRow.status))).scalars().all()
    assert statuses == [OutboundEmailStatus.SENT] * 6
