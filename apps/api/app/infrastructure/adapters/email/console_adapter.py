"""Correo de desarrollo: el "envio" es una linea en el log del API.

Permite recorrer los flujos con notificaciones mientras no haya cuenta de SendGrid.
`Settings` impide usarlo fuera de development y test. Nunca registra el destinatario
completo ni el cuerpo (AGENTS.md 4.4): el cuerpo lleva datos del cliente.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.application.ports import EmailMessage, EmailPort

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ConsoleEmailSender(EmailPort):
    async def send(self, message: EmailMessage) -> None:
        logger.warning(
            "email_dev: para=%s asunto=%r caracteres=%d",
            message.to.masked,
            message.subject,
            len(message.text),
        )
