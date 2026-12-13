"""Token personal de acceso para clientes de chat (MCP).

Lo genera un admin desde el panel, con su sesion de Firebase, y lo pega en su cliente
(Claude Code, Cursor...). Identifica a esa persona: lo que haga el chat queda a su
nombre y deja de funcionar en cuanto pierde el rol de admin, caduca o lo revoca.

Solo se guarda el SHA-256 del secreto. Un hash rapido basta porque el secreto es
aleatorio de 256 bits, no una contrasena elegida por alguien: no hay diccionario que
probar.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from app.domain.exceptions import ValidationError

ACCESS_TOKEN_PREFIX = "rh_pat_"
"""Hace reconocible el secreto: en un log, un commit o un escaner de secretos."""
VISIBLE_PREFIX_LENGTH = len(ACCESS_TOKEN_PREFIX) + 4
MAX_ACCESS_TOKEN_NAME = 60
MIN_ACCESS_TOKEN_DAYS = 1
MAX_ACCESS_TOKEN_DAYS = 365
DEFAULT_ACCESS_TOKEN_DAYS = 90
MAX_ACTIVE_ACCESS_TOKENS = 10
LAST_USED_RESOLUTION = timedelta(minutes=5)
"""Cada llamada del chat autentica: sin esta resolucion, cada una escribiria en la BD."""


def hash_access_token(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class PersonalAccessToken:
    id: UUID
    user_id: UUID
    name: str
    token_hash: str
    prefix: str
    """Los primeros caracteres del secreto, para reconocerlo en el panel."""
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None

    def __post_init__(self) -> None:
        self.name = self.name.strip()
        if not self.name or len(self.name) > MAX_ACCESS_TOKEN_NAME:
            raise ValidationError(
                f"El nombre debe tener entre 1 y {MAX_ACCESS_TOKEN_NAME} caracteres"
            )
        if self.expires_at <= self.created_at:
            raise ValidationError("El token debe caducar despues de crearse")

    @classmethod
    def issue(
        cls, *, token_id: UUID, user_id: UUID, name: str, secret: str, now: datetime, days: int
    ) -> PersonalAccessToken:
        if not MIN_ACCESS_TOKEN_DAYS <= days <= MAX_ACCESS_TOKEN_DAYS:
            raise ValidationError(
                f"La caducidad va de {MIN_ACCESS_TOKEN_DAYS} a {MAX_ACCESS_TOKEN_DAYS} dias"
            )
        if not secret.startswith(ACCESS_TOKEN_PREFIX):
            raise ValidationError("El secreto no tiene el prefijo de token de acceso")
        return cls(
            id=token_id,
            user_id=user_id,
            name=name,
            token_hash=hash_access_token(secret),
            prefix=secret[:VISIBLE_PREFIX_LENGTH],
            created_at=now,
            expires_at=now + timedelta(days=days),
        )

    def is_active(self, now: datetime) -> bool:
        return self.revoked_at is None and now < self.expires_at

    def revoke(self, now: datetime) -> bool:
        """Devuelve si cambio algo: revocar dos veces no es un error."""
        if self.revoked_at is not None:
            return False
        self.revoked_at = now
        return True

    def mark_used(self, now: datetime) -> bool:
        """Devuelve si hay que guardarlo: solo cuando el ultimo uso ya es viejo."""
        if self.last_used_at is not None and now - self.last_used_at < LAST_USED_RESOLUTION:
            return False
        self.last_used_at = now
        return True
