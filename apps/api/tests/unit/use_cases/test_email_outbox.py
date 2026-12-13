"""Cola de correos: encolar sin duplicar y entregar con reintentos (issue #78)."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import pytest

from app.application.ports import EmailMessage, EmailPort
from app.application.use_cases import DeliverPendingEmails
from app.domain.exceptions import EmailRejectedError
from app.domain.models import MAX_DELIVERY_ATTEMPTS, OutboundEmailStatus
from app.domain.value_objects import Email
from app.infrastructure.adapters.email import ConsoleEmailSender
from tests.conftest import NOW, World
from tests.fakes import FakeEmailSender, InMemoryUnitOfWork

CLIENT_NAME = "Lucia Fernandez"
CLIENT_PHONE = "+34611223344"
RECIPIENT = "lucia.fernandez@example.com"


def message(to: str = RECIPIENT) -> EmailMessage:
    return EmailMessage(
        to=Email(to),
        subject=f"{CLIENT_NAME}, ya tienes profesionales",
        text=f"Hola {CLIENT_NAME}. Te llamaran al {CLIENT_PHONE}.",
        html=f"<p>Hola {CLIENT_NAME}</p>",
    )


async def enqueue(world: World, key: str = "lead-1", to: str = RECIPIENT) -> bool:
    async with world.uow:
        return await world.email_outbox.enqueue(
            kind="lead_buyers", business_key=key, message=message(to)
        )


class AlwaysDown(EmailPort):
    async def send(self, message: EmailMessage) -> None:
        raise RuntimeError(f"no pude enviar a {message.to.value}")


class Rejects(EmailPort):
    """Como SendGrid ante un 400: el mensaje esta mal y reintentarlo no sirve."""

    def __init__(self) -> None:
        self.calls = 0

    async def send(self, message: EmailMessage) -> None:
        self.calls += 1
        raise EmailRejectedError()


# ------------------------------------------------------------------ encolar


async def test_enqueue_stores_a_pending_email_due_now(world: World) -> None:
    assert await enqueue(world)

    (email,) = world.outbound_emails.items.values()
    assert email.status is OutboundEmailStatus.PENDING
    assert email.created_at == NOW
    assert email.next_attempt_at == NOW
    assert email.recipient.value == RECIPIENT
    assert world.email_sender.sent == []  # encolar no envia


async def test_enqueue_twice_the_same_fact_keeps_a_single_email(world: World) -> None:
    assert await enqueue(world)
    assert not await enqueue(world)
    assert await enqueue(world, key="lead-2")

    assert len(world.outbound_emails.items) == 2


# ------------------------------------------------------------------ entregar


async def test_delivers_pending_emails_and_marks_them_sent_with_clock_time(world: World) -> None:
    await enqueue(world, "lead-1")
    await enqueue(world, "lead-2")

    report = await world.deliver_emails.execute()

    assert report.sent == 2
    assert [m.to.value for m in world.email_sender.sent] == [RECIPIENT, RECIPIENT]
    assert world.email_sender.sent[0].html == f"<p>Hola {CLIENT_NAME}</p>"
    for email in world.outbound_emails.items.values():
        assert email.status is OutboundEmailStatus.SENT
        assert email.sent_at == NOW
    # Una segunda pasada no reenvia nada.
    assert (await world.deliver_emails.execute()).processed == 0
    assert len(world.email_sender.sent) == 2


async def test_failure_is_retried_later_with_growing_wait(world: World) -> None:
    await enqueue(world)
    world.email_sender.fail_next = True

    report = await world.deliver_emails.execute()

    assert report.retrying == 1
    (email,) = world.outbound_emails.items.values()
    assert email.status is OutboundEmailStatus.PENDING
    assert email.attempts == 1
    assert email.next_attempt_at == NOW + timedelta(minutes=5)

    # Antes de la espera no se reintenta; despues, si, y sale.
    world.clock.advance(minutes=4)
    assert (await world.deliver_emails.execute()).processed == 0
    world.clock.advance(minutes=1)
    assert (await world.deliver_emails.execute()).sent == 1
    assert world.outbound_emails.items[email.id].status is OutboundEmailStatus.SENT


async def test_gives_up_after_five_attempts(world: World) -> None:
    await enqueue(world)
    job = DeliverPendingEmails(
        emails=world.outbound_emails, sender=AlwaysDown(), clock=world.clock, uow=world.uow
    )

    for _ in range(MAX_DELIVERY_ATTEMPTS):
        await job.execute()
        world.clock.advance(hours=2)

    (email,) = world.outbound_emails.items.values()
    assert email.status is OutboundEmailStatus.FAILED
    assert email.attempts == MAX_DELIVERY_ATTEMPTS
    assert email.last_error == "RuntimeError"
    # Fallido es definitivo: ninguna pasada posterior lo vuelve a intentar.
    world.clock.advance(days=1)
    assert (await job.execute()).processed == 0


async def test_rejected_email_fails_at_once_without_retry(world: World) -> None:
    """Issue #79: un 4xx de datos se marca fallido al primer intento."""
    await enqueue(world)
    sender = Rejects()
    job = DeliverPendingEmails(
        emails=world.outbound_emails, sender=sender, clock=world.clock, uow=world.uow
    )

    report = await job.execute()

    assert report.failed == 1
    (email,) = world.outbound_emails.items.values()
    assert email.status is OutboundEmailStatus.FAILED
    assert email.attempts == 1
    assert email.last_error == "EMAIL_REJECTED"
    world.clock.advance(days=1)
    assert (await job.execute()).processed == 0
    assert sender.calls == 1


async def test_without_email_backend_the_queue_waits(world: World) -> None:
    await enqueue(world)
    job = DeliverPendingEmails(
        emails=world.outbound_emails, sender=None, clock=world.clock, uow=world.uow
    )

    assert (await job.execute()).processed == 0
    (email,) = world.outbound_emails.items.values()
    assert email.status is OutboundEmailStatus.PENDING
    assert email.attempts == 0


async def test_batch_size_limits_one_run(world: World) -> None:
    for n in range(3):
        await enqueue(world, f"lead-{n}")

    assert (await world.deliver_emails.execute(batch_size=2)).sent == 2
    assert (await world.deliver_emails.execute(batch_size=2)).sent == 1


# ------------------------------------------------------------------ concurrencia


async def run_two_jobs_at_once(world: World) -> FakeEmailSender:
    """Dos ejecuciones del job a la vez, cada una con su transaccion (su sesion)."""
    sender = FakeEmailSender()

    def job() -> DeliverPendingEmails:
        uow = InMemoryUnitOfWork()
        return DeliverPendingEmails(
            emails=world.outbound_emails.bound_to(uow), sender=sender, clock=world.clock, uow=uow
        )

    await asyncio.gather(job().execute(), job().execute())
    return sender


async def test_two_simultaneous_runs_never_send_the_same_email(world: World) -> None:
    for n in range(6):
        await enqueue(world, f"lead-{n}")

    sender = await run_two_jobs_at_once(world)

    assert len(sender.sent) == 6
    assert len(world.outbound_emails.by_status(OutboundEmailStatus.SENT)) == 6


async def test_without_the_lock_two_runs_send_duplicates(world: World) -> None:
    """Contraprueba (AGENTS.md 7.2): sin SKIP LOCKED el test de arriba fallaria."""
    for n in range(6):
        await enqueue(world, f"lead-{n}")
    world.outbound_emails.locking_enabled = False

    sender = await run_two_jobs_at_once(world)

    assert len(sender.sent) > 6


# ------------------------------------------------------------------ logs sin PII


@pytest.mark.parametrize("sender_kind", ["console", "fake", "down"])
async def test_logs_never_contain_recipient_name_or_phone(
    world: World, caplog: pytest.LogCaptureFixture, sender_kind: str
) -> None:
    sender: EmailPort = {
        "console": ConsoleEmailSender(),
        "fake": world.email_sender,
        "down": AlwaysDown(),
    }[sender_kind]
    job = DeliverPendingEmails(
        emails=world.outbound_emails, sender=sender, clock=world.clock, uow=world.uow
    )

    with caplog.at_level(logging.DEBUG):
        await enqueue(world)
        await enqueue(world)  # duplicado: tambien deja rastro en el log
        for _ in range(MAX_DELIVERY_ATTEMPTS):
            await job.execute()
            world.clock.advance(hours=2)

    assert caplog.records, "el job deberia dejar rastro de lo que hace"
    for secret in (RECIPIENT, CLIENT_NAME, "Lucia", CLIENT_PHONE, "611223344"):
        assert secret not in caplog.text
