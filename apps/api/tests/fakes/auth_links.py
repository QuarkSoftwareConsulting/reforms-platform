"""Enlaces de cuenta falsos: un codigo por email y una lista de cuentas que existen."""

from __future__ import annotations

from app.application.ports import AuthActionLink, AuthActionLinkPort
from app.domain.exceptions import EmailDeliveryUnavailableError
from tests.fakes.repositories import _round_trip

FAKE_CODE = "oob-code-123"


class FakeAuthActionLinks(AuthActionLinkPort):
    def __init__(self, accounts: set[str] | None = None) -> None:
        self.accounts = accounts if accounts is not None else set()
        self.requested: list[tuple[str, str]] = []
        self.fail_next = False

    async def password_reset_link(self, email: str) -> AuthActionLink | None:
        await _round_trip()
        self._maybe_fail()
        self.requested.append(("resetPassword", email))
        return AuthActionLink("resetPassword", FAKE_CODE) if email in self.accounts else None

    async def email_verification_link(self, email: str) -> AuthActionLink:
        await _round_trip()
        self._maybe_fail()
        self.requested.append(("verifyEmail", email))
        return AuthActionLink("verifyEmail", FAKE_CODE)

    def _maybe_fail(self) -> None:
        if self.fail_next:
            self.fail_next = False
            raise EmailDeliveryUnavailableError()
