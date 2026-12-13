"""Token de baja firmado con HMAC-SHA256.

Formato: `<id del profesional en base64url>.<firma en base64url>`. La firma cubre un
prefijo de proposito ademas del id, para que un token emitido para otra cosa con el mismo
secreto nunca valga aqui.

No caduca a proposito: el enlace vive en correos viejos, y una baja no es una accion que
convenga negar por antigua. Rotar `UNSUBSCRIBE_TOKEN_SECRET` invalida todos los enlaces ya
enviados; los correos nuevos llevan el token de la clave vigente.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from dataclasses import dataclass
from uuid import UUID

from app.application.ports import UnsubscribeTokenPort
from app.domain.exceptions import InvalidUnsubscribeTokenError

PURPOSE = b"daily-digest-unsubscribe:v1:"
SIGNATURE_BYTES = hashlib.sha256().digest_size


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    # validate=True no existe para urlsafe: se comprueba el alfabeto a mano para no
    # aceptar un token con caracteres de relleno o ruido que decodificaria igual.
    if not text or any(c not in _ALPHABET for c in text):
        raise InvalidUnsubscribeTokenError()
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:
        raise InvalidUnsubscribeTokenError() from exc


_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


@dataclass(frozen=True, slots=True)
class HmacUnsubscribeTokens(UnsubscribeTokenPort):
    secret: str

    def __post_init__(self) -> None:
        if not self.secret:
            raise ValueError("El secreto del token de baja no puede estar vacio")

    def _sign(self, professional_id: UUID) -> bytes:
        return hmac.new(
            self.secret.encode("utf-8"), PURPOSE + professional_id.bytes, hashlib.sha256
        ).digest()

    def issue(self, professional_id: UUID) -> str:
        return f"{_b64encode(professional_id.bytes)}.{_b64encode(self._sign(professional_id))}"

    def verify(self, token: str) -> UUID:
        parts = token.split(".")
        if len(parts) != 2:
            raise InvalidUnsubscribeTokenError()
        raw_id, signature = _b64decode(parts[0]), _b64decode(parts[1])
        if len(raw_id) != 16 or len(signature) != SIGNATURE_BYTES:
            raise InvalidUnsubscribeTokenError()
        professional_id = UUID(bytes=raw_id)
        # Comparacion en tiempo constante: la firma es lo unico que protege el enlace.
        if not hmac.compare_digest(signature, self._sign(professional_id)):
            raise InvalidUnsubscribeTokenError()
        return professional_id
