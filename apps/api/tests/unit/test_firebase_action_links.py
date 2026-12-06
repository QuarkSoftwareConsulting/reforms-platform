"""Lo que se puede probar del adaptador de Firebase sin credenciales."""

import pytest
from firebase_admin import auth as firebase_auth

from app.domain.exceptions import EmailDeliveryUnavailableError
from app.infrastructure.adapters.auth.firebase_action_links import (
    FirebaseAuthActionLinks,
    parse_action_link,
)

FIREBASE_URL = (
    "https://reforma.firebaseapp.com/__/auth/action"
    "?mode=resetPassword&oobCode=AbC-123_x&apiKey=k&lang=es"
)


def test_extracts_mode_and_code_from_the_firebase_url() -> None:
    link = parse_action_link(FIREBASE_URL)
    assert link.mode == "resetPassword"
    assert link.code == "AbC-123_x"


def test_the_code_never_shows_in_the_repr() -> None:
    assert "AbC-123_x" not in repr(parse_action_link(FIREBASE_URL))


@pytest.mark.parametrize("url", ["https://x.test/action", "https://x.test/action?mode=verifyEmail"])
def test_a_url_without_mode_and_code_is_rejected(url: str) -> None:
    with pytest.raises(ValueError, match="modo y codigo"):
        parse_action_link(url)


# Regresion: el reset de una cuenta inexistente lanza `EmailNotFoundError` (no
# `UserNotFoundError`), y al principio caia en "proveedor caido". Visto contra el emulador.
@pytest.mark.parametrize(
    "error_type", [firebase_auth.EmailNotFoundError, firebase_auth.UserNotFoundError]
)
async def test_an_unknown_account_is_none_for_reset_and_unavailable_for_verification(
    monkeypatch: pytest.MonkeyPatch, error_type: type[Exception]
) -> None:
    def missing(*_: object, **__: object) -> str:
        raise error_type("no account", None, None)

    monkeypatch.setattr(firebase_auth, "generate_password_reset_link", missing)
    monkeypatch.setattr(firebase_auth, "generate_email_verification_link", missing)
    links = FirebaseAuthActionLinks(app=None)  # type: ignore[arg-type]

    assert await links.password_reset_link("nadie@example.com") is None
    with pytest.raises(EmailDeliveryUnavailableError):
        await links.email_verification_link("nadie@example.com")


async def test_a_provider_failure_is_unavailable_not_no_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_: object, **__: object) -> str:
        raise firebase_auth.ConfigurationNotFoundError("sin proyecto", None, None)

    monkeypatch.setattr(firebase_auth, "generate_password_reset_link", broken)
    links = FirebaseAuthActionLinks(app=None)  # type: ignore[arg-type]

    # Si se confundiera con "no hay cuenta", un proyecto mal configurado pasaria por exito.
    with pytest.raises(EmailDeliveryUnavailableError):
        await links.password_reset_link("ana@example.com")


class _Response:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


# Regresion: con la proteccion contra enumeracion de emails activada, una cuenta inexistente
# llega como 200 sin enlace (`UnexpectedResponseError`), no como "no encontrada".
async def test_a_200_without_a_link_means_no_account(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_link(*_: object, **__: object) -> str:
        raise firebase_auth.UnexpectedResponseError("sin enlace", None, _Response(200))

    monkeypatch.setattr(firebase_auth, "generate_password_reset_link", no_link)
    links = FirebaseAuthActionLinks(app=None)  # type: ignore[arg-type]

    assert await links.password_reset_link("nadie@example.com") is None


async def test_an_unexpected_error_status_is_a_provider_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_: object, **__: object) -> str:
        raise firebase_auth.UnexpectedResponseError("caido", None, _Response(500))

    monkeypatch.setattr(firebase_auth, "generate_password_reset_link", broken)
    links = FirebaseAuthActionLinks(app=None)  # type: ignore[arg-type]

    with pytest.raises(EmailDeliveryUnavailableError):
        await links.password_reset_link("ana@example.com")
