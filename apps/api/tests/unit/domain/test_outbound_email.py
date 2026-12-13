"""Reglas de entrega de un correo en cola: reintentos con espera creciente y cierre."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.domain.models import (
    MAX_DELIVERY_ATTEMPTS,
    OutboundEmail,
    OutboundEmailStatus,
)
from app.domain.value_objects import Email

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def make(
    *, kind: str = "daily_digest", business_key: str = "pro-1:2026-12-12", text_body: str = "Hola"
) -> OutboundEmail:
    return OutboundEmail.new(
        id=uuid4(),
        kind=kind,
        business_key=business_key,
        recipient=Email("pro@example.com"),
        subject="Tus solicitudes",
        text_body=text_body,
        html_body=None,
        now=NOW,
    )


def test_new_email_is_pending_and_due_right_away() -> None:
    email = make()
    assert email.status is OutboundEmailStatus.PENDING
    assert email.attempts == 0
    assert email.is_due(NOW)
    assert not email.is_due(NOW - timedelta(seconds=1))


@pytest.mark.parametrize(
    "overrides",
    [{"kind": " "}, {"kind": "x" * 61}, {"business_key": ""}, {"text_body": "  "}],
)
def test_rejects_incomplete_email(overrides: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        make(**overrides)


def test_mark_sent_closes_the_email() -> None:
    email = make()
    email.mark_sent(NOW)
    assert email.status is OutboundEmailStatus.SENT
    assert email.sent_at == NOW
    assert email.attempts == 1
    assert not email.is_due(NOW + timedelta(days=1))


def test_failures_back_off_exponentially_then_fail_after_five_attempts() -> None:
    email = make()
    waits = []
    now = NOW
    for _ in range(MAX_DELIVERY_ATTEMPTS - 1):
        email.record_failure(now, reason="EMAIL_DELIVERY_UNAVAILABLE")
        assert email.status is OutboundEmailStatus.PENDING
        assert email.next_attempt_at is not None
        waits.append(email.next_attempt_at - now)
        now = email.next_attempt_at

    assert waits == [timedelta(minutes=m) for m in (5, 10, 20, 40)]

    email.record_failure(now, reason="EMAIL_DELIVERY_UNAVAILABLE")
    assert email.status is OutboundEmailStatus.FAILED
    assert email.attempts == MAX_DELIVERY_ATTEMPTS
    assert email.next_attempt_at is None
    assert email.last_error == "EMAIL_DELIVERY_UNAVAILABLE"


def test_closed_email_cannot_change_again() -> None:
    email = make()
    email.mark_sent(NOW)
    with pytest.raises(ValueError):
        email.record_failure(NOW, reason="X")
    with pytest.raises(ValueError):
        email.mark_sent(NOW)


def test_rejected_email_fails_at_once_without_retry() -> None:
    email = make()
    email.mark_rejected(NOW, reason="EMAIL_REJECTED")
    assert email.status is OutboundEmailStatus.FAILED
    assert email.attempts == 1
    assert email.next_attempt_at is None
    assert email.last_error == "EMAIL_REJECTED"
    with pytest.raises(ValueError):
        email.mark_rejected(NOW, reason="EMAIL_REJECTED")
