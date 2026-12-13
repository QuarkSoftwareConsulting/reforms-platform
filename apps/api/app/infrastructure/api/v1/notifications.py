"""Avisos por correo: la baja del resumen diario, sin iniciar sesion.

Dos clientes distintos usan el mismo endpoint: la pagina de confirmacion de la web y el
propio cliente de correo (baja de un clic, RFC 8058), que hace un POST a la URL de la
cabecera `List-Unsubscribe` con el cuerpo `List-Unsubscribe=One-Click`. Por eso el token va
en la URL y el cuerpo se ignora.

Es POST y no GET a proposito: los escaneres de enlaces de los correos abren los GET, y
darian de baja a todo el mundo sin que nadie pulsara nada.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.infrastructure.api.dependencies import ContainerDep

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.post(
    "/daily-digest/unsubscribe",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Darse de baja del resumen diario con el token firmado del correo",
)
async def unsubscribe_daily_digest(
    container: ContainerDep,
    token: Annotated[str, Query(min_length=1, max_length=200)],
) -> Response:
    await container.unsubscribe_daily_digest.execute(token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
