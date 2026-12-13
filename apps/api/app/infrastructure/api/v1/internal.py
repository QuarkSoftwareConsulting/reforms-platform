"""Endpoints internos para un planificador externo (Cloud Scheduler, cron).

No son del producto ni los usa el frontend: los llama la infraestructura. Se
autentican con un secreto compartido en `X-Cron-Token`, no con un usuario.
"""

from __future__ import annotations

import hmac
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Header, HTTPException

from app.infrastructure.api.dependencies import ContainerDep, InfraDep
from app.infrastructure.api.schemas.purchases import (
    ClientNoticeReportOut,
    DailyDigestReportOut,
    DeliveredEmailsOut,
    ReleasedReservationsOut,
)

logger = structlog.get_logger(__name__)


async def require_cron_token(
    infra: InfraDep,
    x_cron_token: Annotated[str | None, Header(alias="X-Cron-Token")] = None,
) -> None:
    expected = infra.settings.cron_token
    # Sin token configurado el endpoint no existe: no hay valor por defecto que
    # alguien pueda adivinar, y 404 no delata que la ruta esta ahi.
    if not expected:
        raise HTTPException(status_code=404, detail="Not Found")
    # Comparacion en tiempo constante, sobre bytes: compare_digest con str no ASCII
    # lanzaria TypeError (500) ante una cabecera hostil.
    if x_cron_token is None:
        logger.warning("cron_token_rechazado", reason="missing")
        raise HTTPException(status_code=401, detail="Invalid cron token")
    if not hmac.compare_digest(x_cron_token.encode("utf-8"), expected.encode("utf-8")):
        # Sin el valor recibido: un token mal pegado es casi el real.
        logger.warning("cron_token_rechazado", reason="mismatch")
        raise HTTPException(status_code=401, detail="Invalid cron token")


router = APIRouter(
    prefix="/internal/jobs",
    tags=["internal"],
    dependencies=[Depends(require_cron_token)],
    include_in_schema=False,
)


@router.post("/release-reservations", response_model=ReleasedReservationsOut)
async def release_reservations(container: ContainerDep) -> ReleasedReservationsOut:
    """Mismo caso de uso que `python -m app.jobs.release_reservations`."""
    released = await container.release_reservations.execute()
    logger.info("reservas_liberadas", count=released, origin="http")
    # Solo el contador: ni ids de compra ni de profesional salen por aqui.
    return ReleasedReservationsOut(released=released)


@router.post("/send-daily-digest", response_model=DailyDigestReportOut)
async def send_daily_digest(container: ContainerDep) -> DailyDigestReportOut:
    """Mismo caso de uso que `python -m app.jobs.send_daily_digest`."""
    report = await container.send_daily_digest.execute()
    logger.info(
        "resumen_diario_encolado",
        queued=report.queued,
        skipped=report.skipped,
        failed=report.failed,
        origin="http",
    )
    # Solo contadores: ni destinatarios ni solicitudes salen por aqui.
    return DailyDigestReportOut(queued=report.queued, skipped=report.skipped, failed=report.failed)


@router.post("/send-client-notices", response_model=ClientNoticeReportOut)
async def send_client_notices(container: ContainerDep) -> ClientNoticeReportOut:
    """Mismo caso de uso que `python -m app.jobs.send_client_notices`."""
    report = await container.send_client_notices.execute()
    logger.info(
        "aviso_cliente_24h_encolado",
        queued=report.queued,
        skipped=report.skipped,
        failed=report.failed,
        origin="http",
    )
    # Solo contadores: ni leads ni clientes salen por aqui.
    return ClientNoticeReportOut(queued=report.queued, skipped=report.skipped, failed=report.failed)


@router.post("/send-notifications", response_model=DeliveredEmailsOut)
async def send_notifications(container: ContainerDep) -> DeliveredEmailsOut:
    """Mismo caso de uso que `python -m app.jobs.send_notifications`."""
    report = await container.deliver_pending_emails.execute()
    logger.info(
        "correos_procesados",
        sent=report.sent,
        retrying=report.retrying,
        failed=report.failed,
        origin="http",
    )
    return DeliveredEmailsOut(sent=report.sent, retrying=report.retrying, failed=report.failed)
