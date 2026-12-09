"""Puerto que pide al proveedor de identidad los codigos de los correos de cuenta.

Firebase manda por defecto sus propios correos, sin nuestro diseno. En vez de eso le
pedimos el codigo de un solo uso y el correo lo enviamos nosotros (`EmailPort`) con la
plantilla de la marca. El nucleo solo ve "modo + codigo": la URL de Firebase no sale
del adaptador.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AuthActionLink:
    mode: str
    """`resetPassword` o `verifyEmail`: es el vocabulario del SDK del navegador."""
    code: str
    """Codigo de un solo uso. Es una credencial: nunca al log ni a la base de datos."""

    def __repr__(self) -> str:
        # Un repr con el codigo acabaria en un traceback o en un log.
        return f"AuthActionLink(mode={self.mode!r}, code=<oculto>)"


class AuthActionLinkPort(ABC):
    @abstractmethod
    async def password_reset_link(self, email: str) -> AuthActionLink | None:
        """Codigo para restablecer la contrasena, o `None` si no hay cuenta con ese email.

        Lanza `EmailDeliveryUnavailableError` si el proveedor falla.
        """

    @abstractmethod
    async def email_verification_link(self, email: str) -> AuthActionLink:
        """Codigo para verificar el email de una cuenta existente.

        Lanza `EmailDeliveryUnavailableError` si el proveedor falla o la cuenta no existe.
        """
