"""Job diario: envia el resumen de solicitudes nuevas a los profesionales con el aviso activo.

Pensado para correr una vez al dia (cron). Es seguro repetirlo: cada profesional avanza su
propio "ultimo envio", asi que una segunda pasada el mismo dia no repite ni un correo.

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
    infra = build_infrastructure(settings)

    try:
        async with infra.session_factory() as session:
            container = RequestContainer.build(infra, session)
            report = await container.send_daily_digest.execute()
        logger.info(
            "resumen_diario_enviado", sent=report.sent, skipped=report.skipped, failed=report.failed
        )
        print(
            f"Resumen diario: {report.sent} enviados, "
            f"{report.skipped} omitidos, {report.failed} fallidos"
        )
    finally:
        await infra.engine.dispose()
    # Un fallo parcial no es un error del job: el siguiente envio recupera lo que se quedo.
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
