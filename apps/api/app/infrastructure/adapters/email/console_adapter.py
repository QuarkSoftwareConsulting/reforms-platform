"""Correo de desarrollo: el "envio" es una linea en el log del API.

Permite recorrer los flujos con notificaciones mientras no haya cuenta de SendGrid.
`Settings` impide usarlo fuera de development y test. No registra el destinatario (ni
enmascarado) ni el asunto ni el cuerpo (AGENTS.md 4.4): el asunto puede llevar el
nombre del cliente. Lo enviado se consulta en la tabla `outbound_emails`.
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
            "email_dev: asunto_caracteres=%d caracteres=%d html=%s",
            len(message.subject),
            len(message.text),
            message.html is not None,
        )
