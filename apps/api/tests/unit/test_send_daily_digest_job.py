"""Job del resumen diario: no arranca con una configuracion de produccion incompleta."""

from __future__ import annotations

import pytest

from app.config import Settings
from app.jobs import send_daily_digest


async def test_refuses_to_run_without_production_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Sin secreto de baja ni URL publica, los enlaces de baja apuntarian a localhost.
    monkeypatch.setattr(send_daily_digest, "get_settings", lambda: Settings(environment="staging"))

    def never(*_: object) -> None:
        raise AssertionError("no debe tocar la base de datos ni encolar nada")

    monkeypatch.setattr(send_daily_digest, "build_infrastructure", never)

    with pytest.raises(RuntimeError):
        await send_daily_digest.main()
