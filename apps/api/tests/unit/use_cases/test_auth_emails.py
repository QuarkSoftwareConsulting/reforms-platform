"""Correos de cuenta: restablecer contrasena y verificar email."""

from html import escape
from urllib.parse import parse_qs, urlparse

import pytest

from app.domain.exceptions import (
    EmailDeliveryUnavailableError,
    InvalidEmailError,
    TooManyAuthEmailsError,
)
from tests.conftest import AUTH_EMAIL_PER_ORIGIN, WEB_URL, World
from tests.fakes.auth_links import FAKE_CODE

EMAIL = "ana@example.com"


async def reset(
    world: World, email: str = EMAIL, origin: str = "1.2.3.4", locale: str = "es"
) -> None:
    await world.request_password_reset.execute(email, locale=locale, origin=origin)


async def test_reset_sends_the_branded_email_with_our_link(world: World) -> None:
    world.auth_links.accounts.add(EMAIL)
    await reset(world)

    (sent,) = world.email_sender.sent
    assert sent.to.value == EMAIL
    assert "contrase" in sent.subject
    url = next(word for word in sent.text.split() if word.startswith("http"))
    parsed = urlparse(url)
    assert f"{parsed.scheme}://{parsed.netloc}" == WEB_URL
    assert parsed.path == "/es/cuenta/accion"
    assert parse_qs(parsed.query) == {"mode": ["resetPassword"], "oobCode": [FAKE_CODE]}
    # En HTML el "&" del enlace va escapado ("&amp;"): el navegador lo decodifica.
    assert escape(url) in sent.html


async def test_reset_answers_the_same_when_the_account_does_not_exist(world: World) -> None:
    # No lanza ni envia nada: quien pregunta no averigua quien tiene cuenta.
    await reset(world, "nadie@example.com")
    assert world.email_sender.sent == []


async def test_reset_swallows_a_delivery_failure(world: World) -> None:
    world.auth_links.accounts.add(EMAIL)
    world.email_sender.fail_next = True
    await reset(world)
    world.auth_links.fail_next = True
    await reset(world, origin="5.6.7.8")
    assert world.email_sender.sent == []


async def test_reset_uses_the_requested_language(world: World) -> None:
    world.auth_links.accounts.add(EMAIL)
    await reset(world, locale="en-GB")
    assert world.email_sender.sent[0].subject.startswith("Reset")
    await reset(world, locale="fr", origin="9.9.9.9")
    assert world.email_sender.sent[1].subject.startswith("Restablece")


async def test_reset_rejects_a_malformed_email_before_counting(world: World) -> None:
    with pytest.raises(InvalidEmailError):
        await reset(world, "no-es-un-email")


async def test_reset_is_limited_per_origin(world: World) -> None:
    world.auth_links.accounts.add(EMAIL)
    for _ in range(AUTH_EMAIL_PER_ORIGIN):
        await reset(world)
    with pytest.raises(TooManyAuthEmailsError):
        await reset(world)
    # Otro origen no se ve afectado.
    await reset(world, origin="8.8.8.8")


async def test_reset_without_a_mail_provider_does_nothing(world: World) -> None:
    world.auth_links.accounts.add(EMAIL)
    world.request_password_reset.sender = None
    await reset(world)
    assert world.auth_links.requested == []


async def verify(world: World, *, verified: bool = False, uid: str = "uid-1") -> None:
    await world.send_email_verification.execute(
        email=EMAIL, email_verified=verified, name="Ana", provider_uid=uid, locale="es"
    )


async def test_verification_greets_by_name_and_links_to_our_page(world: World) -> None:
    await verify(world)
    (sent,) = world.email_sender.sent
    assert sent.to.value == EMAIL
    assert "Hola, Ana" in sent.text
    assert "/es/cuenta/accion?mode=verifyEmail&oobCode=" in sent.text


async def test_verification_skips_an_already_verified_email(world: World) -> None:
    await verify(world, verified=True)
    assert world.email_sender.sent == []
    assert world.auth_links.requested == []


async def test_verification_is_limited_per_user(world: World) -> None:
    for _ in range(AUTH_EMAIL_PER_ORIGIN):
        await verify(world)
    with pytest.raises(TooManyAuthEmailsError):
        await verify(world)
    await verify(world, uid="uid-2")


async def test_verification_reports_a_provider_failure(world: World) -> None:
    world.auth_links.fail_next = True
    with pytest.raises(EmailDeliveryUnavailableError):
        await verify(world)
