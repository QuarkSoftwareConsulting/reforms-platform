"""Adaptadores de reloj, identificadores y secretos para produccion."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime

from app.application.ports import ClockPort, IdGeneratorPort, SecretGeneratorPort


class SystemClock(ClockPort):
    def now(self) -> datetime:
        return datetime.now(UTC)


class Uuid4Generator(IdGeneratorPort):
    def new_id(self) -> uuid.UUID:
        return uuid.uuid4()


class SecureRandomSecrets(SecretGeneratorPort):
    def new_secret(self) -> str:
        # 32 bytes del generador del sistema operativo: 256 bits, 43 caracteres URL-safe.
        return secrets.token_urlsafe(32)
