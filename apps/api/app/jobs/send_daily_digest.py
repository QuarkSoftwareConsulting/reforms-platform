"""Job diario: encola el resumen de solicitudes nuevas de los profesionales con el aviso activo.

Se programa a las 12:00 hora de Madrid (zona `Europe/Madrid`, no UTC). Es seguro repetirlo:
el resumen de cada profesional y dia tiene una clave unica en la cola de correos, asi que
una segunda pasada (o dos a la vez) no encola nada mas. Lo entrega `send_notifications`.

    uv run python -m app.jobs.send_daily_digest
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
    # Las mismas comprobaciones que el API al arrancar: con la configuracion incompleta los
    # enlaces de baja apuntarian a localhost o se podrian falsificar.
    settings.assert_production_ready()
    infra = build_infrastructure(settings)

    try:
        async with infra.session_factory() as session:
            container = RequestContainer.build(infra, session)
            report = await container.send_daily_digest.execute()
        logger.info(
            "resumen_diario_encolado",
            queued=report.queued,
            skipped=report.skipped,
            failed=report.failed,
        )
        print(
            f"Resumen diario: {report.queued} encolados, {report.skipped} omitidos, "
            f"{report.failed} fallidos"
        )
    finally:
        await infra.engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
