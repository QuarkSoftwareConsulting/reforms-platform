"""Entidad Lead: la solicitud de trabajo publicada por un cliente.

Aqui vive la regla mas importante del negocio: un mismo lead solo puede venderse a
un numero limitado de profesionales (lead capping). El modelo no sabe nada de SQL,
HTTP ni Stripe.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

from app.domain.exceptions import (
    CategoryMismatchError,
    ClientNameRequiredError,
    ConsentRequiredError,
    ContactLockedError,
    DescriptionLengthError,
    LeadAlreadyPurchasedError,
    LeadCapReachedError,
    LeadNotPurchasableError,
    TitleLengthError,
    ValidationError,
)
from app.domain.models.enums import LeadSource, LeadStatus, ProjectSchedule, PropertyType
from app.domain.models.pricing import assert_same_currency, assert_sellable_price
from app.domain.value_objects import Coordinates, Email, Money, PhoneNumber, PostalCode

CLIENT_NOTICE_DELAY = timedelta(hours=24)

MIN_DESCRIPTION_LENGTH = 20
MAX_DESCRIPTION_LENGTH = 4000
MAX_TITLE_LENGTH = 140
MAX_PHOTOS = 8
DEFAULT_MAX_PURCHASES = 5
"""Plazas por lead acordadas con el cliente (Etapa 1). Los leads anteriores conservan
las suyas: su consentimiento se dio para ceder los datos a un maximo de 3."""

PUBLIC_PREVIEW_POLICY_VERSIONS = frozenset({"2026-09-v2"})
"""Versiones de la politica de privacidad que informan de que el nombre de pila y el
CP completo se muestran antes de la compra. La version la envia el cliente (o la
teclea el admin), asi que no basta con que el lead sea nuevo: quien acepto una
politica anterior no consintio la vista previa. Al subir la version, anadela aqui
si tambien la cubre (`Settings` no arranca si la vigente falta)."""


def policy_covers_public_preview(policy_version: str) -> bool:
    return policy_version.strip() in PUBLIC_PREVIEW_POLICY_VERSIONS


EXPLORER_STATUSES = frozenset({LeadStatus.PUBLISHED, LeadStatus.EXHAUSTED})
"""Lo que ve el explorador. Los agotados se muestran como "Cerrado" (asi lo pidio el
cliente); los retirados por el admin no se muestran."""


def resolve_sale_price(price_override: Money | None, *, suggested: Money) -> Money:
    """Regla unica del precio de venta: el fijado por el admin gana a la sugerencia.

    Es la que aplica `Lead.sale_price`; existe suelta para quien solo conoce el precio
    fijado (no el lead entero), como el "desde X" de la portada.
    """
    return price_override if price_override is not None else suggested


@dataclass(frozen=True, slots=True)
class LeadPhoto:
    storage_key: str
    sort_order: int = 0
    id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ClientContact:
    """Los datos personales del cliente. Es lo que el profesional compra."""

    name: str
    phone: PhoneNumber
    email: Email | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ClientNameRequiredError()

    @property
    def first_name(self) -> str:
        """Nombre de pila: la primera palabra del nombre, sin apellidos."""
        return self.name.split()[0]


@dataclass(frozen=True, slots=True)
class LeadLocation:
    postal_code: PostalCode
    city: str
    province: str
    coordinates: Coordinates


@dataclass(frozen=True, slots=True)
class ConsentRecord:
    """Prueba auditable del consentimiento RGPD para ceder los datos del cliente."""

    policy_version: str
    ip_address: str | None
    user_agent: str | None
    accepted_at: datetime
    max_recipients: int
    channel: str | None = None
    campaign_reference: str | None = None
    allows_public_preview: bool = False
    """El cliente acepto que su nombre de pila y su codigo postal se muestren antes de
    la compra. Los consentimientos anteriores a esa politica no lo cubren, asi que
    sus leads siguen mostrando solo el prefijo del CP y ningun nombre."""

    def __post_init__(self) -> None:
        if not self.policy_version.strip():
            raise ConsentRequiredError("Falta la version de la politica aceptada")
        if self.channel is not None and not self.channel.strip():
            raise ConsentRequiredError("Falta el canal de captacion")


@dataclass(slots=True)
class Lead:
    """Solicitud de trabajo. Mutable solo a traves de sus metodos de negocio."""

    id: UUID
    category_id: UUID
    title: str
    description: str
    location: LeadLocation
    contact: ClientContact
    created_at: datetime
    status: LeadStatus = LeadStatus.PUBLISHED
    source: LeadSource = LeadSource.ORGANIC
    max_purchases: int = DEFAULT_MAX_PURCHASES
    purchases_count: int = 0
    published_at: datetime | None = None
    photos: list[LeadPhoto] = field(default_factory=list)
    consent: ConsentRecord | None = None
    price_override: Money | None = None
    """Precio fijado por el admin para este contacto. `None` = usar el de la categoria."""
    service_ids: list[UUID] = field(default_factory=list)
    """Servicios de su categoria que eligio el cliente (opcional, en orden)."""
    property_type: PropertyType | None = None
    schedule: ProjectSchedule | None = None
    """`None` en los leads anteriores al formulario de la Etapa 1."""

    def __post_init__(self) -> None:
        self.title = self.title.strip()
        self.description = self.description.strip()
        if not self.title or len(self.title) > MAX_TITLE_LENGTH:
            raise TitleLengthError(
                f"El titulo debe tener entre 1 y {MAX_TITLE_LENGTH} caracteres",
                min=1,
                max=MAX_TITLE_LENGTH,
            )
        if not MIN_DESCRIPTION_LENGTH <= len(self.description) <= MAX_DESCRIPTION_LENGTH:
            raise DescriptionLengthError(
                f"La descripcion debe tener entre {MIN_DESCRIPTION_LENGTH} y "
                f"{MAX_DESCRIPTION_LENGTH} caracteres",
                min=MIN_DESCRIPTION_LENGTH,
                max=MAX_DESCRIPTION_LENGTH,
            )
        if len(set(self.service_ids)) != len(self.service_ids):
            raise ValidationError("Un servicio no puede repetirse en la misma solicitud")
        if len(self.photos) > MAX_PHOTOS:
            raise ValidationError(f"Maximo {MAX_PHOTOS} fotos por solicitud")
        if self.max_purchases < 1:
            raise ValidationError("max_purchases debe ser al menos 1")
        if self.purchases_count < 0:
            raise ValidationError("purchases_count no puede ser negativo")
        if self.price_override is not None:
            assert_sellable_price(self.price_override)
        # Sin una prueba de consentimiento no se puede ceder ningun contacto,
        # tampoco uno que el admin haya captado en un canal externo.
        if self.consent is None:
            raise ConsentRequiredError(
                "Un lead requiere registro de consentimiento para ceder sus datos"
            )

    # ----------------------------- Consultas -----------------------------

    @property
    def is_open(self) -> bool:
        """True si el lead admite al menos una compra mas."""
        return self.status is LeadStatus.PUBLISHED and self.purchases_count < self.max_purchases

    @property
    def is_closed(self) -> bool:
        """Agotado: sigue visible en el explorador como "Cerrado", sin compra posible."""
        return self.status is LeadStatus.EXHAUSTED

    @property
    def client_notice_cutoff(self) -> datetime | None:
        if self.published_at is None:
            return None
        return self.published_at + CLIENT_NOTICE_DELAY

    @property
    def remaining_slots(self) -> int:
        return max(self.max_purchases - self.purchases_count, 0)

    @property
    def has_custom_price(self) -> bool:
        """True si el admin le puso precio propio a este contacto."""
        return self.price_override is not None

    def sale_price(self, *, suggested: Money) -> Money:
        """Precio al que se vende este contacto.

        Unico sitio que responde "cuanto cuesta este lead": el precio de la
        categoria es solo la sugerencia, y el admin puede haberla sustituido para
        este contacto en concreto.
        """
        return resolve_sale_price(self.price_override, suggested=suggested)

    # ----------------------------- Reglas --------------------------------

    def assert_purchasable(
        self,
        *,
        occupied_slots: int,
        already_purchased_by_professional: bool,
        professional_category_ids: set[UUID] | None = None,
    ) -> None:
        """Valida que un profesional pueda comprar este lead.

        `occupied_slots` lo calcula el repositorio contando las compras vivas
        (pagadas + reservas no caducadas) bajo un bloqueo de fila, de modo que dos
        compras simultaneas no puedan superar el cap.
        """
        if self.status is LeadStatus.DISABLED:
            raise LeadNotPurchasableError("Esta solicitud fue retirada de la plataforma")
        if self.status is LeadStatus.EXHAUSTED:
            raise LeadCapReachedError()
        if already_purchased_by_professional:
            raise LeadAlreadyPurchasedError()
        if occupied_slots >= self.max_purchases:
            raise LeadCapReachedError()
        if (
            professional_category_ids is not None
            and self.category_id not in professional_category_ids
        ):
            raise CategoryMismatchError()

    def register_paid_purchase(self) -> None:
        """Contabiliza una compra pagada y agota el lead si toco su techo."""
        if self.purchases_count >= self.max_purchases:
            raise LeadCapReachedError()
        self.purchases_count += 1
        if self.purchases_count >= self.max_purchases:
            self.status = LeadStatus.EXHAUSTED

    def set_price_override(self, price: Money | None, *, suggested: Money) -> None:
        """Fija (o borra, con `None`) el precio propio de este contacto.

        No toca las compras ya creadas: cada `Purchase` guarda el importe con el
        que se cobro, asi que cambiar el precio no altera lo facturado ni la sesion
        de checkout de una reserva viva.
        """
        if price is None:
            self.price_override = None
            return
        assert_same_currency(price, suggested)
        assert_sellable_price(price)
        self.price_override = price

    def disable(self) -> None:
        self.status = LeadStatus.DISABLED

    def republish(self) -> None:
        """Vuelve a publicar un lead deshabilitado que aun tiene plazas libres."""
        if self.purchases_count >= self.max_purchases:
            raise LeadCapReachedError("El lead ya agoto sus plazas")
        self.status = LeadStatus.PUBLISHED

    # ----------------------------- Proyecciones --------------------------

    def public_view(self) -> LeadPublicView:
        """Lo que ve cualquier profesional antes de pagar.

        Nunca el apellido, el telefono ni el email. El nombre de pila y el CP
        completo solo si el consentimiento del cliente cubre mostrarlos.
        """
        disclosed = self.consent is not None and self.consent.allows_public_preview
        return LeadPublicView(
            id=self.id,
            category_id=self.category_id,
            title=self.title,
            description=self.description,
            city=self.location.city,
            province=self.location.province,
            postal_code_prefix=self.location.postal_code.value[:2],
            postal_code=self.location.postal_code.value if disclosed else None,
            client_first_name=self.contact.first_name if disclosed else None,
            coordinates=self.location.coordinates,
            service_ids=list(self.service_ids),
            property_type=self.property_type,
            schedule=self.schedule,
            photo_keys=[p.storage_key for p in sorted(self.photos, key=lambda p: p.sort_order)],
            created_at=self.created_at,
            remaining_slots=self.remaining_slots,
            purchases_count=self.purchases_count,
            max_purchases=self.max_purchases,
            is_closed=self.is_closed,
            masked_phone=self.contact.phone.masked,
            masked_email=self.contact.email.masked if self.contact.email else None,
        )

    def contact_view(self, *, unlocked: bool) -> ClientContact:
        """Los datos completos del cliente. Solo tras una compra pagada."""
        if not unlocked:
            raise ContactLockedError()
        return self.contact


@dataclass(frozen=True, slots=True)
class LeadPublicView:
    """Proyeccion sin datos de contacto.

    Existe como tipo propio para que sea imposible devolver un `Lead` completo por
    error desde un endpoint del explorador: los serializadores publicos solo
    aceptan esta clase. No tiene campos para el nombre completo, el telefono ni el
    email; el nombre de pila es lo unico del cliente que se ve antes de pagar.
    """

    id: UUID
    category_id: UUID
    title: str
    description: str
    city: str
    province: str
    postal_code_prefix: str
    postal_code: str | None
    client_first_name: str | None
    coordinates: Coordinates
    service_ids: list[UUID]
    property_type: PropertyType | None
    schedule: ProjectSchedule | None
    photo_keys: list[str]
    created_at: datetime
    remaining_slots: int
    purchases_count: int
    max_purchases: int
    is_closed: bool
    masked_phone: str
    masked_email: str | None
