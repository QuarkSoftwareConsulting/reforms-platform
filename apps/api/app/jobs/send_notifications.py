"""Job periodico: entrega los correos pendientes de la cola (outbox).

Cada correo se bloquea con `FOR UPDATE SKIP LOCKED` mientras se envia, asi que se
puede lanzar desde varios sitios a la vez (cron y `/internal/jobs/send-notifications`)
sin que salga ninguno dos veces. Un fallo se reintenta con espera creciente hasta 5
intentos; despues el correo queda como fallido.

    uv run python -m app.jobs.send_notifications
"""

from __future__ import annotations

import asyncio
import sys

import structlog

from app.config import get_settings
from app.config.logging import configure_logging
from app.infrastructure.api.dependencies import RequestContainer
from app.main import build_infrastructure

logger = structlog.get_logger(__name__)


async def main() -> int:
    settings = get_settings()
    configure_logging(level=settings.log_level, json_output=settings.is_production)
    infra = build_infrastructure(settings)

    try:
        async with infra.session_factory() as session:
            container = RequestContainer.build(infra, session)
            report = await container.deliver_pending_emails.execute()
        logger.info(
            "correos_procesados",
            sent=report.sent,
            retrying=report.retrying,
            failed=report.failed,
        )
        print(
            f"Correos enviados: {report.sent}, reintento: {report.retrying}, "
            f"fallidos: {report.failed}"
        )
    finally:
        await infra.engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
