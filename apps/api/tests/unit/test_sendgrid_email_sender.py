"""Adaptador REAL de SendGrid con la red simulada, y el de consola (AGENTS.md 7.3)."""

import json
import logging
from collections.abc import Callable

import httpx
import pytest

from app.application.ports import EmailMessage
from app.config import Settings
from app.domain.exceptions import EmailDeliveryUnavailableError, EmailRejectedError
from app.domain.value_objects import Email
from app.infrastructure.adapters.email import ConsoleEmailSender, SendGridEmailSender
from app.infrastructure.api.dependencies import create_email_sender

# THIS ARE TEST VALUES, DO NOT USE THEM IN PRODUCTION
API_KEY = "SG.test-key-not-real"
MESSAGE = EmailMessage(
    to=Email("cliente@example.com"), subject="Tu solicitud", text="Hola", html="<p>Hola</p>"
)

Handler = Callable[[httpx.Request], httpx.Response]


def sender(handler: Handler, requests: list[httpx.Request] | None = None) -> SendGridEmailSender:
    def record(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        return handler(request)

    return SendGridEmailSender(
        api_key=API_KEY,
        from_email="avisos@example.com",
        from_name="Voy a Reformar",
        reply_to="hola@example.com",
        transport=httpx.MockTransport(record),
    )


def accepted(_: httpx.Request) -> httpx.Response:
    return httpx.Response(202)


async def test_sends_the_documented_request() -> None:
    requests: list[httpx.Request] = []
    await sender(accepted, requests).send(MESSAGE)

    (request,) = requests
    assert request.method == "POST"
    assert str(request.url) == "https://api.sendgrid.com/v3/mail/send"
    assert request.headers["authorization"] == f"Bearer {API_KEY}"
    body = json.loads(request.content)
    assert body["personalizations"] == [{"to": [{"email": "cliente@example.com"}]}]
    assert body["from"] == {"email": "avisos@example.com", "name": "Voy a Reformar"}
    assert body["reply_to"] == {"email": "hola@example.com"}
    assert body["subject"] == "Tu solicitud"
    # text/plain primero: SendGrid rechaza el orden inverso.
    assert [part["type"] for part in body["content"]] == ["text/plain", "text/html"]


async def test_text_only_message_has_no_html_part() -> None:
    requests: list[httpx.Request] = []
    await sender(accepted, requests).send(EmailMessage(to=MESSAGE.to, subject="s", text="t"))
    assert [p["type"] for p in json.loads(requests[0].content)["content"]] == ["text/plain"]


def failing(status: int) -> Handler:
    def fail(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"errors": [{"message": "boom"}]})

    return fail


@pytest.mark.parametrize("status", [400, 413])
async def test_bad_message_is_rejected_for_good(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    """Direccion invalida o mensaje enorme: la cola no debe reintentarlo (issue #79)."""
    with caplog.at_level(logging.ERROR), pytest.raises(EmailRejectedError):
        await sender(failing(status)).send(MESSAGE)
    assert "sendgrid_envio_fallido" in caplog.text


@pytest.mark.parametrize("status", [401, 403, 429, 500, 502, 503])
async def test_temporary_or_credential_errors_are_retryable(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        caplog.at_level(logging.ERROR),
        pytest.raises(EmailDeliveryUnavailableError) as raised,
    ):
        await sender(failing(status)).send(MESSAGE)
    # Temporal: la cola lo reintentara. Un 401/403 es la clave, no el mensaje.
    assert not isinstance(raised.value, EmailRejectedError)


@pytest.mark.parametrize("status", [401, 403])
async def test_credential_errors_point_to_the_api_key(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR), pytest.raises(EmailDeliveryUnavailableError):
        await sender(failing(status)).send(MESSAGE)
    assert "sendgrid_credenciales_rechazadas" in caplog.text
    assert "SENDGRID_API_KEY" in caplog.text


@pytest.mark.parametrize("status", [400, 401, 403, 413, 429, 500, 503])
async def test_provider_errors_never_log_recipient_or_key(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG), pytest.raises(EmailDeliveryUnavailableError):
        await sender(failing(status)).send(MESSAGE)
    # Ni el destinatario (tampoco enmascarado) ni la clave en el log (AGENTS.md 4.4).
    assert caplog.records
    assert MESSAGE.to.value not in caplog.text
    assert MESSAGE.to.masked not in caplog.text
    assert API_KEY not in caplog.text


async def test_network_failure_becomes_a_domain_error() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin red", request=request)

    with pytest.raises(EmailDeliveryUnavailableError):
        await sender(down).send(MESSAGE)


async def test_console_sender_never_logs_recipient_subject_or_body(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        await ConsoleEmailSender().send(MESSAGE)
    assert MESSAGE.to.value not in caplog.text
    assert MESSAGE.text not in caplog.text
    assert MESSAGE.to.masked not in caplog.text
    assert MESSAGE.subject not in caplog.text
    assert "email_dev" in caplog.text


def test_factory_picks_the_backend() -> None:
    # Explicito: un `.env` local con SendGrid activo no puede cambiar lo que prueba este test.
    assert create_email_sender(Settings(email_backend="disabled")) is None
    assert isinstance(create_email_sender(Settings(email_backend="console")), ConsoleEmailSender)
    real = create_email_sender(
        Settings(
            email_backend="sendgrid", sendgrid_api_key=API_KEY, email_from_address="a@example.com"
        )
    )
    assert isinstance(real, SendGridEmailSender)


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_console_backend_is_refused_outside_development(environment: str) -> None:
    with pytest.raises(ValueError, match="EMAIL_BACKEND"):
        Settings(environment=environment, email_backend="console")


@pytest.mark.parametrize(
    ("key", "sender_address"),
    [
        ("", "a@example.com"),
        ("SG_xxx", "a@example.com"),
        ("sk_nope", "a@example.com"),
        (API_KEY, ""),
    ],
)
def test_sendgrid_backend_requires_key_and_sender(key: str, sender_address: str) -> None:
    with pytest.raises(ValueError, match=r"SENDGRID_API_KEY|EMAIL_FROM_ADDRESS"):
        Settings(email_backend="sendgrid", sendgrid_api_key=key, email_from_address=sender_address)
