"""Puerto de envio de correo transaccional (Etapa 1, fase 5: notificaciones).

El proveedor real es SendGrid (adapters/email/sendgrid_adapter.py). El nucleo solo
dice "entrega este mensaje a esta persona"; remitente, autenticacion del dominio y
reintentos son cosa del adaptador y de la cuenta del proveedor.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.domain.value_objects import Email


@dataclass(frozen=True, slots=True)
class EmailMessage:
    to: Email
    subject: str
    text: str
    """Cuerpo en texto plano: obligatorio, es lo que lee quien bloquea el HTML."""
    html: str | None = None


class EmailPort(ABC):
    @abstractmethod
    async def send(self, message: EmailMessage) -> None:
        """Entrega el mensaje al proveedor (no garantiza que llegue a la bandeja).

        Lanza `EmailRejectedError` si el proveedor rechaza el mensaje por sus datos
        (reintentar no sirve) y `EmailDeliveryUnavailableError` si falla o no responde.
        Quien llama decide si reintentar: un fallo de correo nunca debe deshacer una
        compra ni una publicacion ya confirmadas.
        """
