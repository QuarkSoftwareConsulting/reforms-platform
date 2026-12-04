"""Caso de uso: el precio mas bajo al que hoy se vende un contacto (el "desde X" de la portada)."""

from __future__ import annotations

from dataclasses import dataclass

from app.application.ports import CategoryRepositoryPort, LeadRepositoryPort
from app.domain.models.lead import resolve_sale_price
from app.domain.value_objects import Money


@dataclass(slots=True)
class GetLowestLeadPrice:
    """Minimo de lo que pagaria hoy un profesional por una solicitud abierta.

    Se calcula con el mismo precio que cobra la compra (el fijado en la solicitud
    gana al sugerido del oficio), no con el catalogo: el catalogo solo sugiere.
    """

    leads: LeadRepositoryPort
    categories: CategoryRepositoryPort

    async def execute(self) -> Money | None:
        """`None` si no hay ninguna solicitud abierta que anunciar."""
        open_prices = await self.leads.open_prices()
        if not open_prices:
            return None

        suggested = {
            category.id: category.suggested_lead_price
            for category in await self.categories.list_all()
        }
        prices = [
            resolve_sale_price(item.price_override, suggested=suggested[item.category_id])
            for item in open_prices
            if item.price_override is not None or item.category_id in suggested
        ]
        return min(prices, key=lambda price: price.amount_cents, default=None)
