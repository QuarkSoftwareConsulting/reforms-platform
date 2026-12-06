"""Plantillas de correo con Jinja2: HTML con estilos en linea, mas version en texto.

Cada correo son tres archivos en `templates/<idioma>/`: `<nombre>.html`,
`<nombre>.txt` y `<nombre>.subject.txt`. Tres decisiones que conviene no deshacer:

- `autoescape` solo en HTML: el nombre del cliente es un dato suyo y no puede inyectar
  marcado. En texto plano escapar estropearia los `&` y los acentos.
- `StrictUndefined`: una variable que falta rompe el render en vez de enviar un correo
  con el hueco vacio ("Hola , tu solicitud...").
- El asunto es una sola linea: un salto de linea en una cabecera permitiria inyectar otras.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, TemplateNotFound
from jinja2.exceptions import UndefinedError

from app.application.ports import EmailTemplatePort, RenderedEmail

TEMPLATES_DIR = Path(__file__).parent / "templates"
DEFAULT_LOCALE = "es"
# Copia de 360 px del logo en `apps/web/public`: el original pesa mas de lo que un correo admite.
LOGO_PATH = "email-logo-voyareformar.png"
_WHITESPACE = re.compile(r"\s+")


def _build_environment(directory: Path) -> Environment:
    return Environment(
        loader=FileSystemLoader(directory),
        # El HTML y solo el HTML: los `.txt` y los asuntos se renderizan tal cual.
        autoescape=lambda name: bool(name and name.endswith(".html")),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


@dataclass(slots=True)
class JinjaEmailTemplates(EmailTemplatePort):
    directory: Path = TEMPLATES_DIR
    # URL publica del frontend: de ahi salen el logo y los enlaces del pie.
    public_web_url: str = "http://localhost:3010"
    _env: Environment = field(init=False)

    def __post_init__(self) -> None:
        self._env = _build_environment(self.directory)
        base = self.public_web_url.rstrip("/")
        # Datos de marca disponibles en todas las plantillas como `brand`. El logo debe ser
        # una URL publica: Gmail no muestra imagenes incrustadas en el correo.
        self._env.globals["brand"] = {
            "web_url": base,
            "logo_url": f"{base}/{LOGO_PATH}",
        }

    def render(self, template: str, locale: str, context: Mapping[str, object]) -> RenderedEmail:
        folder = self._folder_for(locale, template)
        data = dict(context)
        try:
            html = self._env.get_template(f"{folder}/{template}.html").render(data)
            text = self._env.get_template(f"{folder}/{template}.txt").render(data)
            subject = self._env.get_template(f"{folder}/{template}.subject.txt").render(data)
        except TemplateNotFound as exc:
            raise LookupError(f"Falta la plantilla de correo {exc.name}") from exc
        except UndefinedError as exc:
            raise ValueError(f"Falta un dato para la plantilla {template}: {exc.message}") from exc
        return RenderedEmail(
            subject=_WHITESPACE.sub(" ", subject).strip(), text=text.strip() + "\n", html=html
        )

    def _folder_for(self, locale: str, template: str) -> str:
        """El idioma pedido si tiene esa plantilla; si no, el de por defecto."""
        language = locale.split("-")[0].lower()
        if (self.directory / language / f"{template}.html").is_file():
            return language
        return DEFAULT_LOCALE
