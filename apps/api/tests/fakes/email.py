"""Correo falso: guarda los mensajes enviados para inspeccionarlos."""

from __future__ import annotations

from app.application.ports import EmailMessage, EmailPort
from app.domain.exceptions import EmailDeliveryUnavailableError
from tests.fakes.repositories import _round_trip


class FakeEmailSender(EmailPort):
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []
        self.fail_next = False

    async def send(self, message: EmailMessage) -> None:
        await _round_trip()
        if self.fail_next:
            self.fail_next = False
            raise EmailDeliveryUnavailableError()
        self.sent.append(message)
