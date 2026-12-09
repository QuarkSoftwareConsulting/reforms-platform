"""Correos de cuenta (restablecer contrasena y verificar email) con nuestra plantilla."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Request, Response, status

from app.infrastructure.api.dependencies import ContainerDep, IdentityDep
from app.infrastructure.api.middlewares.request_context import client_ip, rate_limit_origin
from app.infrastructure.api.schemas.auth import EmailVerificationIn, PasswordResetIn

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/password-reset",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Enviar el correo para restablecer la contrasena",
)
async def request_password_reset(
    payload: PasswordResetIn,
    request: Request,
    background: BackgroundTasks,
    container: ContainerDep,
) -> Response:
    """Publico y con la misma respuesta, y en el mismo tiempo, exista o no la cuenta.

    Aqui solo se valida y se cuenta (igual de rapido para todos); pedir el codigo a
    Firebase, renderizar y enviar va en segundo plano. Si esa parte esperara dentro de la
    peticion, su duracion delataria que la cuenta existe. La IP sale del servidor, no del
    cuerpo (AGENTS.md 4.5).
    """
    ip = client_ip(request, container.infra.settings.trusted_proxy_hops)
    pending = await container.request_password_reset.execute(
        payload.email, locale=payload.locale, origin=rate_limit_origin(ip)
    )
    if pending is not None:
        background.add_task(container.deliver_password_reset.execute, pending)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/email-verification",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Enviar el correo que verifica el email de la cuenta",
)
async def send_email_verification(
    payload: EmailVerificationIn, identity: IdentityDep, container: ContainerDep
) -> Response:
    """Va siempre a la direccion del token, nunca a una que mande el cliente."""
    if identity.email:
        await container.send_email_verification.execute(
            email=identity.email,
            email_verified=identity.email_verified,
            name=identity.display_name,
            provider_uid=identity.provider_uid,
            locale=payload.locale,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
