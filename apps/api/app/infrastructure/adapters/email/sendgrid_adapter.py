"""Envio de correo con SendGrid (API v3 `mail/send`).

HTTP directo (httpx) en vez del SDK de SendGrid: el SDK es sincrono y bloquearia el
event loop, y asi el adaptador real se prueba sin credenciales con un transporte
simulado (AGENTS.md 7.3).

La API key debe tener permiso solo de *Mail Send*. SendGrid responde 202 al aceptar el
mensaje: eso es "aceptado para entrega", no "entregado".

Que hacer con cada respuesta lo decide la cola de envios a partir del error:
- 2xx: enviado.
- 400 y 413: el mensaje esta mal (direccion invalida, demasiado grande). Reintentarlo
  daria lo mismo: `EmailRejectedError`, la cola lo marca fallido al primer intento.
- Todo lo demas (429, 5xx, red) es temporal: `EmailDeliveryUnavailableError`.
- 401 y 403 tambien se tratan como temporales: dicen que la API key no vale, no el
  mensaje. Marcarlos como definitivos tiraria toda la cola mientras alguien arregla la
  clave; se reintentan y dejan un error propio en el log para que se vea.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from app.application.ports import EmailMessage, EmailPort
from app.domain.exceptions import EmailDeliveryUnavailableError, EmailRejectedError

logger = logging.getLogger(__name__)

SEND_URL = "https://api.sendgrid.com/v3/mail/send"
TIMEOUT_SECONDS = 10.0
REJECTED_STATUSES = frozenset({400, 413})
CREDENTIAL_STATUSES = frozenset({401, 403})


def _first_error(response: httpx.Response) -> str | None:
    """Mensaje del primer error de SendGrid, sin el cuerpo entero (puede citar datos)."""
    try:
        body = response.json()
    except ValueError:
        return None
    errors = body.get("errors") if isinstance(body, dict) else None
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        message = errors[0].get("message")
        return message if isinstance(message, str) else None
    return None


@dataclass(slots=True)
class SendGridEmailSender(EmailPort):
    api_key: str
    from_email: str
    from_name: str = ""
    reply_to: str = ""
    # Solo para tests: un `httpx.MockTransport` en lugar de la red.
    transport: httpx.AsyncBaseTransport | None = None

    def build_payload(self, message: EmailMessage) -> dict[str, object]:
        # text/plain debe ir primero: SendGrid rechaza el orden inverso.
        content = [{"type": "text/plain", "value": message.text}]
        if message.html:
            content.append({"type": "text/html", "value": message.html})
        sender: dict[str, str] = {"email": self.from_email}
        if self.from_name:
            sender["name"] = self.from_name
        payload: dict[str, object] = {
            "personalizations": [{"to": [{"email": message.to.value}]}],
            "from": sender,
            "subject": message.subject,
            "content": content,
        }
        if self.reply_to:
            payload["reply_to"] = {"email": self.reply_to}
        return payload

    async def send(self, message: EmailMessage) -> None:
        try:
            # Un cliente por llamada: pocas peticiones y nada que cerrar al apagar.
            async with httpx.AsyncClient(
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=TIMEOUT_SECONDS,
                transport=self.transport,
            ) as client:
                response = await client.post(SEND_URL, json=self.build_payload(message))
        except httpx.HTTPError as exc:
            logger.error("sendgrid_sin_respuesta: %s", type(exc).__name__)
            raise EmailDeliveryUnavailableError() from exc
        if response.is_success:
            return
        status = response.status_code
        # Nunca el destinatario en el log (AGENTS.md 4.4), ni siquiera enmascarado: el
        # job de la cola ya registra el id del correo, que basta para encontrarlo.
        if status in CREDENTIAL_STATUSES:
            logger.error(
                "sendgrid_credenciales_rechazadas: status=%s revisa SENDGRID_API_KEY", status
            )
            raise EmailDeliveryUnavailableError()
        logger.error("sendgrid_envio_fallido: status=%s detalle=%s", status, _first_error(response))
        if status in REJECTED_STATUSES:
            raise EmailRejectedError()
        raise EmailDeliveryUnavailableError()
