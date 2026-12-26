"""Schemas de solicitudes (leads).

La separacion entre `LeadPublicOut` y `LeadContactOut` es deliberada: el schema de
listado no tiene campos donde quepan los datos personales, asi que un descuido en
un endpoint no puede filtrarlos.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field, field_validator

from app.domain.models import MAX_SERVICES_PER_LEAD, ProjectSchedule, PropertyType
from app.infrastructure.api.schemas.common import ApiModel, MoneyOut

MIN_DESCRIPTION = 20
MAX_DESCRIPTION = 4000


class ConsentIn(ApiModel):
    accepted: bool = Field(description="El cliente marco la casilla de politica de privacidad")
    policy_version: str | None = Field(
        default=None, description="Version aceptada; si falta se usa la vigente del servidor"
    )


class CreateLeadIn(ApiModel):
    category_id: UUID
    title: str = Field(min_length=3, max_length=140)
    description: str = Field(min_length=MIN_DESCRIPTION, max_length=MAX_DESCRIPTION)
    postal_code: str = Field(min_length=3, max_length=12)
    client_name: str = Field(min_length=2, max_length=200)
    client_phone: str = Field(min_length=6, max_length=20)
    client_email: str | None = Field(default=None, max_length=320)
    photo_keys: list[str] = Field(default_factory=list, max_length=8)
    consent: ConsentIn
    service_ids: list[UUID] = Field(
        default_factory=list,
        max_length=MAX_SERVICES_PER_LEAD,
        description="Servicios de la categoria que necesita el cliente (opcional)",
    )
    property_type: PropertyType = Field(description="Tipo de inmueble")
    schedule: ProjectSchedule = Field(
        description='Respuesta a "Cual es la programacion actual de tu proyecto?"'
    )
    phone_verification_code: str | None = Field(
        default=None,
        max_length=10,
        description="Codigo del SMS; obligatorio cuando la verificacion esta activa",
    )

    @field_validator("photo_keys")
    @classmethod
    def _reject_absolute_keys(cls, keys: list[str]) -> list[str]:
        """Solo se aceptan claves emitidas por nuestro endpoint de presign."""
        for key in keys:
            if not key.startswith("leads/") or ".." in key:
                raise ValueError(f"Clave de foto no valida: {key}")
        return keys


class CategoryOut(ApiModel):
    id: UUID
    slug: str
    name: str
    suggested_lead_price: MoneyOut
    """Precio de referencia del oficio. El de un lead concreto va en `price`."""


class ServiceOut(ApiModel):
    id: UUID
    slug: str
    name: str
    featured: bool = False
    """Sale como tarjeta en la landing; su foto en `/catalog/services/{id}/image`."""
    landing_name: str
    """Nombre de la tarjeta: el corto que fijo el admin o, si no hay, `name`."""


class PublicLowestLeadPriceOut(ApiModel):
    """El "desde X" de la portada: lo que paga hoy un profesional por la solicitud mas barata."""

    amount: MoneyOut | None
    """`null` si no hay ninguna solicitud abierta."""


class CatalogCategoryOut(CategoryOut):
    """Categoria con los servicios que hoy se ofrecen en el formulario."""

    services: list[ServiceOut]


class VatBreakdownOut(ApiModel):
    """Desglose de un precio con IVA incluido."""

    net: MoneyOut
    vat: MoneyOut
    rate_percent: int


class LeadPublicOut(ApiModel):
    """Vista del explorador: sin nombre completo, telefono ni email del cliente."""

    id: UUID
    title: str
    description: str
    city: str
    province: str
    postal_code_prefix: str
    postal_code: str | None = Field(
        default=None, description="CP completo; solo si el consentimiento del cliente lo cubre"
    )
    client_first_name: str | None = Field(
        default=None, description="Nombre de pila; solo si el consentimiento del cliente lo cubre"
    )
    category: CategoryOut
    services: list[ServiceOut] = Field(description="Servicios que eligio el cliente")
    property_type: PropertyType | None = None
    schedule: ProjectSchedule | None = None
    photo_urls: list[str]
    created_at: datetime
    remaining_slots: int
    purchases_count: int = Field(description="Profesionales que ya compraron el contacto")
    max_purchases: int
    is_closed: bool = Field(description="Agotado: se muestra como cerrado y no admite compras")
    distance_km: float | None = None
    masked_phone: str
    masked_email: str | None = None
    already_purchased: bool = False
    price: MoneyOut
    """Precio con IVA incluido."""
    price_breakdown: VatBreakdownOut


class LeadListOut(ApiModel):
    items: list[LeadPublicOut]
    total: int
    limit: int
    offset: int


class GuestLeadOut(ApiModel):
    """Resumen abierto: solo datos estructurados, sin texto libre ni fotos."""

    id: UUID
    category_name: str
    service_names: list[str]
    city: str
    price: MoneyOut


class GuestLeadListOut(ApiModel):
    items: list[GuestLeadOut]
    total: int
    limit: int
    offset: int


class ClientContactOut(ApiModel):
    """Datos personales del cliente. Solo se serializa tras una compra pagada."""

    name: str
    phone: str
    email: str | None = None


class PurchaseOut(ApiModel):
    id: UUID
    status: str
    amount: MoneyOut
    credit_applied: MoneyOut | None = None
    created_at: datetime
    paid_at: datetime | None = None
    reserved_until: datetime | None = None


class LeadDetailOut(ApiModel):
    lead: LeadPublicOut
    is_unlocked: bool
    contact: ClientContactOut | None = None
    purchase: PurchaseOut | None = None


class CreateLeadOut(ApiModel):
    id: UUID
    status: str
    city: str
    province: str
    created_at: datetime


class PhoneVerificationIn(ApiModel):
    phone: str = Field(min_length=6, max_length=20)


class PhoneVerificationOut(ApiModel):
    required: bool = Field(
        description="False si este entorno no verifica por SMS: se publica sin codigo"
    )


class PresignPhotoIn(ApiModel):
    filename: str = Field(min_length=1, max_length=200)
    content_type: str = Field(min_length=3, max_length=100)
    size_bytes: int | None = Field(default=None, ge=1)


class PresignPhotoOut(ApiModel):
    storage_key: str
    upload_url: str
    method: str
    headers: dict[str, str]
    expires_in_seconds: int


class PostalCodeOut(ApiModel):
    code: str
    city: str
    province: str
    latitude: float
    longitude: float
