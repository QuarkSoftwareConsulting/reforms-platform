"""Puerto del token firmado del enlace de baja del resumen diario.

El enlace va en un correo y se abre sin sesion, asi que el token es lo unico que prueba
quien pide la baja. Solo sirve para un profesional y para esta baja, y no se puede
fabricar sin el secreto del servidor.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from uuid import UUID


class UnsubscribeTokenPort(ABC):
    @abstractmethod
    def issue(self, professional_id: UUID) -> str:
        """Token firmado para dar de baja a ese profesional (apto para una URL)."""

    @abstractmethod
    def verify(self, token: str) -> UUID:
        """Devuelve el profesional al que pertenece el token.

        Lanza `InvalidUnsubscribeTokenError` ante cualquier defecto (formato, firma,
        proposito), sin distinguir cual: no se le da pistas a quien lo manipula.
        """
