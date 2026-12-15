"""Job horario: encola el correo al cliente de las solicitudes que cumplen 24 h (issue #83).

Avisa con los profesionales que hayan comprado hasta ese momento, si hay al menos uno y
el cliente aun no recibio el aviso de plazas completas (#82). Se programa **cada hora**:
el aviso sale como mucho una hora tarde. Es seguro repetirlo: el aviso de cada lead tiene
una clave unica en la cola de correos. Lo entrega `send_notifications`.

    uv run python -m app.jobs.send_client_notices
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
    settings.assert_production_ready()
    infra = build_infrastructure(settings)

    try:
        async with infra.session_factory() as session:
            container = RequestContainer.build(infra, session)
            report = await container.send_client_notices.execute()
        logger.info(
            "aviso_cliente_24h_encolado",
            queued=report.queued,
            skipped=report.skipped,
            failed=report.failed,
        )
        print(
            f"Avisos al cliente: {report.queued} encolados, {report.skipped} omitidos, "
            f"{report.failed} fallidos"
        )
    finally:
        await infra.engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
