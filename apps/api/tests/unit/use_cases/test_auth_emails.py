"""Correos de cuenta: restablecer contrasena (en dos pasos) y verificar email."""

from html import escape
from urllib.parse import parse_qs, urlparse

import pytest

from app.application.use_cases import PasswordResetRequest
from app.domain.exceptions import (
    EmailDeliveryUnavailableError,
    InvalidEmailError,
    TooManyAuthEmailsError,
)
from tests.conftest import (
    AUTH_EMAIL_PER_ORIGIN,
    AUTH_EMAIL_PER_RECIPIENT,
    WEB_URL,
    World,
)
from tests.fakes.auth_links import FAKE_CODE

EMAIL = "ana@example.com"


async def ask(
    world: World, email: str = EMAIL, origin: str = "1.2.3.4", locale: str = "es"
) -> PasswordResetRequest | None:
    """Primer paso: lo que ocurre dentro de la peticion."""
    return await world.request_password_reset.execute(email, locale=locale, origin=origin)


async def reset(
    world: World, email: str = EMAIL, origin: str = "1.2.3.4", locale: str = "es"
) -> None:
    """Los dos pasos, como los encadena el endpoint (el segundo en segundo plano)."""
    pending = await ask(world, email, origin, locale)
    if pending is not None:
        await world.deliver_password_reset.execute(pending)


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


async def test_the_request_step_is_identical_whether_or_not_the_account_exists(
    world: World,
) -> None:
    # Es la garantia de que el tiempo de respuesta no delata la cuenta: este paso ni
    # llama a Firebase ni a SendGrid, y devuelve lo mismo en los dos casos.
    world.auth_links.accounts.add(EMAIL)
    known = await ask(world, EMAIL, origin="1.1.1.1")
    unknown = await ask(world, "nadie@example.com", origin="2.2.2.2")

    assert known is not None
    assert unknown is not None
    assert world.auth_links.requested == []
    assert world.email_sender.sent == []


async def test_reset_answers_the_same_when_the_account_does_not_exist(world: World) -> None:
    # No lanza ni envia nada: quien pregunta no averigua quien tiene cuenta.
    await reset(world, "nadie@example.com")
    assert world.email_sender.sent == []


async def test_delivery_never_raises_on_a_provider_or_template_failure(world: World) -> None:
    world.auth_links.accounts.add(EMAIL)
    pending = await ask(world)
    assert pending is not None

    world.email_sender.fail_next = True
    await world.deliver_password_reset.execute(pending)
    world.auth_links.fail_next = True
    await world.deliver_password_reset.execute(pending)

    class BrokenTemplates:
        def render(self, *_: object, **__: object) -> object:
            raise LookupError("falta la plantilla")

    world.deliver_password_reset.templates = BrokenTemplates()  # type: ignore[assignment]
    await world.deliver_password_reset.execute(pending)

    assert world.email_sender.sent == []


async def test_reset_uses_the_requested_language(world: World) -> None:
    world.auth_links.accounts.add(EMAIL)
    await reset(world, locale="en-GB")
    assert world.email_sender.sent[0].subject.startswith("Reset")
    await reset(world, "otra@example.com", origin="9.9.9.9", locale="fr")
    world.auth_links.accounts.add("otra@example.com")
    await reset(world, "otra@example.com", origin="8.8.8.8", locale="fr")
    assert world.email_sender.sent[1].subject.startswith("Restablece")


async def test_reset_rejects_a_malformed_email_before_counting(world: World) -> None:
    with pytest.raises(InvalidEmailError):
        await ask(world, "no-es-un-email")


async def test_reset_is_limited_per_origin(world: World) -> None:
    # Destinatarios distintos: asi el tope que salta es el del origen, no el del buzon.
    for i in range(AUTH_EMAIL_PER_ORIGIN):
        await ask(world, f"user{i}@example.com")
    with pytest.raises(TooManyAuthEmailsError):
        await ask(world, "otro@example.com")
    # Otro origen no se ve afectado.
    assert await ask(world, "otro@example.com", origin="8.8.8.8") is not None


async def test_reset_is_limited_per_recipient_even_when_the_origin_rotates(
    world: World,
) -> None:
    world.auth_links.accounts.add(EMAIL)
    for i in range(AUTH_EMAIL_PER_RECIPIENT):
        assert await ask(world, origin=f"10.0.0.{i}") is not None

    # Pasado el tope, otra IP no abre hueco. Y no hay error: se responde igual, sin enviar.
    assert await ask(world, origin="10.0.1.1") is None
    assert await ask(world, origin="10.0.1.2") is None
    # Otro destinatario no se ve afectado.
    assert await ask(world, "otra@example.com", origin="10.0.1.3") is not None


async def test_the_recipient_counter_does_not_store_the_address(world: World) -> None:
    await ask(world)
    keys = [key for key, _ in world.rate_limiter.hits]
    assert any(key.startswith("auth-email:reset-to:") for key in keys)
    assert all(EMAIL not in key for key in keys)


async def test_reset_without_a_mail_provider_does_nothing(world: World) -> None:
    world.auth_links.accounts.add(EMAIL)
    world.request_password_reset.sender = None
    assert await ask(world) is None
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
