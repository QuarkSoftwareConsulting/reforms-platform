"""Puerto que convierte "esta plantilla con estos datos" en un correo listo para enviar.

Separado de `EmailPort` a proposito: renderizar no sale a la red y se prueba sin
proveedor, y cambiar de SendGrid a otro no toca las plantillas (ni al reves).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RenderedEmail:
    subject: str
    text: str
    html: str


class EmailTemplatePort(ABC):
    @abstractmethod
    def render(self, template: str, locale: str, context: Mapping[str, object]) -> RenderedEmail:
        """Renderiza `template` en `locale` (cae a `es` si no existe en ese idioma).

        Falla con `LookupError` si la plantilla no existe y con `ValueError` si falta un
        dato del `context`: ambos son errores de programacion, no de usuario, y deben
        saltar en los tests y no al enviar el correo al primer cliente.
        """
