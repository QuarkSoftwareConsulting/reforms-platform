"""Puertos de persistencia.

El dominio y los casos de uso solo conocen estas interfaces; la implementacion
concreta con SQLAlchemy/PostGIS vive en infrastructure/adapters/db.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from app.domain.models import (
    Category,
    CreditEntry,
    CreditEntryKind,
    FeatureFlag,
    FlagEnvironment,
    Invoice,
    Lead,
    LeadSource,
    LeadStatus,
    OutboundEmail,
    PersonalAccessToken,
    Professional,
    ProfessionalAccount,
    Purchase,
    PurchaseReview,
    PurchaseStatus,
    SubscriptionPrice,
    User,
    UserRole,
    UserRoleEvent,
    VerificationEvent,
    VerificationStatus,
)
from app.domain.value_objects import Coordinates, Money, PostalCode


@dataclass(frozen=True, slots=True)
class PostalCodeInfo:
    """Fila del catalogo de codigos postales usada para geolocalizar sin geocoder."""

    code: PostalCode
    city: str
    province: str
    coordinates: Coordinates


@dataclass(frozen=True, slots=True)
class LeadSearchFilters:
    """Filtros del explorador de proyectos."""

    category_ids: set[UUID] | None = None
    center: Coordinates | None = None
    radius_km: int | None = None
    province: str | None = None
    service_ids: frozenset[UUID] = frozenset()
    """Servicios que ofrece el profesional."""
    restricted_category_ids: frozenset[UUID] = frozenset()
    """Oficios en los que el profesional eligio servicios concretos.

    En esos oficios solo ve las solicitudes de sus servicios o las que no indican
    ninguno; en el resto, todas. Sin servicios elegidos no se restringe nada.
    """
    created_from: datetime | None = None
    """Solo solicitudes publicadas desde este instante (incluido)."""
    created_before: datetime | None = None
    """Solo solicitudes publicadas antes de este instante (excluido)."""
    open_only: bool = False
    """Excluye las agotadas: sin plaza no hay nada que ofrecer (resumen diario)."""
    exclude_purchased_by: UUID | None = None
    """Excluye las que este profesional ya compro y pago (resumen diario). Una reserva
    sin pagar no cuenta: la solicitud sigue saliendo."""
    limit: int = 20
    offset: int = 0


@dataclass(frozen=True, slots=True)
class LeadSearchRow:
    """Resultado de busqueda: el lead mas los datos derivados que necesita la UI."""

    lead: Lead
    distance_km: float | None
    purchased_by_requester: bool


@dataclass(frozen=True, slots=True)
class AdminLeadFilters:
    """Filtros del inventario administrativo, incluidas solicitudes retiradas."""

    category_id: UUID | None = None
    status: LeadStatus | None = None
    source: LeadSource | None = None
    limit: int = 20
    offset: int = 0


@dataclass(frozen=True, slots=True)
class LeadDashboardCounts:
    total: int
    published: int
    exhausted: int
    disabled: int
    organic: int
    admin: int


@dataclass(frozen=True, slots=True)
class OpenLeadPrice:
    """Precio fijado de las solicitudes abiertas de un oficio (una fila por combinacion)."""

    category_id: UUID
    price_override: Money | None
    """`None`: se cobra el sugerido de la categoria."""


@dataclass(frozen=True, slots=True)
class PaidPurchaseMetrics:
    count: int
    lead_count: int
    revenue_by_currency: dict[str, int]


@dataclass(frozen=True, slots=True)
class AdminPurchaseFilters:
    """Filtros del listado global de compras. Las fechas acotan `created_at`."""

    status: PurchaseStatus | None = None
    professional_id: UUID | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    """Exclusivo: `created_at < created_to`."""
    limit: int = 20
    offset: int = 0


@dataclass(frozen=True, slots=True)
class AdminUserFilters:
    """Filtros del directorio de usuarios del admin."""

    query: str | None = None
    """Busca en email, nombre visible y nombre comercial."""
    role: UserRole | None = None
    verification_status: VerificationStatus | None = None
    """Solo usuarios con perfil profesional en ese estado del alta."""
    created_from: datetime | None = None
    """Alta en la plataforma desde este instante, incluido."""
    created_to: datetime | None = None
    """Alta en la plataforma antes de este instante, excluido."""
    limit: int = 20
    offset: int = 0


@dataclass(frozen=True, slots=True)
class DailyCount:
    """Cuantos hubo un dia (en la zona horaria pedida) y cuanto sumaron, por divisa."""

    day: date
    count: int
    amount_by_currency: dict[str, int]


class LeadRepositoryPort(ABC):
    @abstractmethod
    async def add(self, lead: Lead) -> Lead: ...

    @abstractmethod
    async def get(self, lead_id: UUID) -> Lead | None: ...

    @abstractmethod
    async def get_for_update(self, lead_id: UUID) -> Lead | None:
        """Carga el lead con `SELECT ... FOR UPDATE`.

        Es la pieza que serializa las compras concurrentes: sin este bloqueo dos
        profesionales podrian pasar la validacion del cap a la vez.
        """

    @abstractmethod
    async def update(self, lead: Lead) -> Lead: ...

    @abstractmethod
    async def search(
        self, filters: LeadSearchFilters, *, requester_professional_id: UUID | None = None
    ) -> list[LeadSearchRow]: ...

    @abstractmethod
    async def count(self, filters: LeadSearchFilters) -> int: ...

    @abstractmethod
    async def search_admin(self, filters: AdminLeadFilters) -> list[Lead]: ...

    @abstractmethod
    async def count_admin(self, filters: AdminLeadFilters) -> int: ...

    @abstractmethod
    async def open_prices(self) -> list[OpenLeadPrice]:
        """Precio fijado de las solicitudes que aun se pueden comprar, sin repetidos.

        Abierta = publicada con plazas libres (`Lead.is_open`).
        """

    @abstractmethod
    async def dashboard_counts(self) -> LeadDashboardCounts: ...

    @abstractmethod
    async def daily_created(self, *, start: datetime, end: datetime, tz: str) -> list[DailyCount]:
        """Leads creados por dia en `[start, end)`, agrupados en la zona `tz`.

        Solo devuelve los dias con datos; `amount_by_currency` va vacio.
        """

    @abstractmethod
    async def list_awaiting_client_notice(
        self,
        *,
        published_until: datetime,
        notice_kind: str,
        limit: int,
        after: tuple[datetime, UUID] | None = None,
    ) -> list[tuple[datetime, UUID]]:
        """Leads que esperan el aviso al cliente de las 24 h (issue #83), los mas viejos antes.

        Publicados hasta `published_until`, con email, una compra pagada en sus primeras
        24 h y sin resumen en la cola. `after` es el cursor (publicacion, id).
        """


class PurchaseRepositoryPort(ABC):
    @abstractmethod
    async def add(self, purchase: Purchase) -> Purchase: ...

    @abstractmethod
    async def get(self, purchase_id: UUID) -> Purchase | None: ...

    @abstractmethod
    async def get_by_checkout_session(self, session_id: str) -> Purchase | None: ...

    @abstractmethod
    async def update(self, purchase: Purchase) -> Purchase: ...

    @abstractmethod
    async def count_occupied_slots(self, lead_id: UUID, *, now: datetime) -> int:
        """Plazas vivas del lead: pagadas, reembolsadas y reservas no caducadas."""

    @abstractmethod
    async def find_active_for_lead_and_professional(
        self, lead_id: UUID, professional_id: UUID, *, now: datetime
    ) -> Purchase | None:
        """Compra vigente del profesional sobre ese lead (para no venderle dos veces)."""

    @abstractmethod
    async def find_expired_reservation_for_lead_and_professional(
        self, lead_id: UUID, professional_id: UUID, *, now: datetime
    ) -> Purchase | None:
        """Reserva propia ya vencida que sigue en `reserved` (issue #62).

        No ocupa plaza, pero el indice `uq_lead_purchases_active` la sigue contando
        hasta que alguien la pasa a `expired`.
        """

    @abstractmethod
    async def list_for_professional(
        self, professional_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> list[Purchase]:
        """Todas las compras del profesional, en cualquier estado."""

    @abstractmethod
    async def list_history_for_professional(
        self, professional_id: UUID, *, now: datetime, limit: int = 50, offset: int = 0
    ) -> list[Purchase]:
        """Historial "Mis contactos": solo las compras que `shows_in_history_at(now)`.

        Las compras que ocupan plaza: pagadas, reembolsadas y reservas vigentes.
        Deja fuera reservas caducadas y pagos fallidos, que repetian el lead junto
        a su compra pagada. Mas recientes primero.
        """

    @abstractmethod
    async def list_expired_reservations(self, *, now: datetime, limit: int = 100) -> list[Purchase]:
        """Reservas cuyo TTL caduco y cuyas plazas hay que liberar."""

    @abstractmethod
    async def has_paid_purchase(self, lead_id: UUID, professional_id: UUID) -> bool: ...

    @abstractmethod
    async def list_for_lead(
        self, lead_id: UUID, *, limit: int = 100, offset: int = 0
    ) -> list[Purchase]: ...

    @abstractmethod
    async def list_paid_for_lead_before(
        self, lead_id: UUID, *, paid_before: datetime
    ) -> list[Purchase]:
        """Compras pagadas antes del corte, ordenadas por fecha de pago e id."""

    @abstractmethod
    async def paid_metrics(self) -> PaidPurchaseMetrics: ...

    @abstractmethod
    async def daily_paid(self, *, start: datetime, end: datetime, tz: str) -> list[DailyCount]:
        """Compras pagadas por dia de pago en `[start, end)`, con su importe.

        El dia es `paid_at`, que una compra pagada siempre tiene: toda compra del total sale
        en la serie.
        """

    @abstractmethod
    async def list_admin(self, filters: AdminPurchaseFilters) -> list[Purchase]:
        """Todas las compras, las mas recientes primero."""

    @abstractmethod
    async def count_admin(self, filters: AdminPurchaseFilters) -> int: ...


class AccessTokenRepositoryPort(ABC):
    """Tokens personales de acceso. Solo guarda el hash del secreto."""

    @abstractmethod
    async def add(self, token: PersonalAccessToken) -> PersonalAccessToken: ...

    @abstractmethod
    async def update(self, token: PersonalAccessToken) -> PersonalAccessToken: ...

    @abstractmethod
    async def get_by_hash(self, token_hash: str) -> PersonalAccessToken | None: ...

    @abstractmethod
    async def get_for_user(self, token_id: UUID, user_id: UUID) -> PersonalAccessToken | None:
        """`None` tambien si el token es de otro usuario: no se revela que existe."""

    @abstractmethod
    async def list_for_user(self, user_id: UUID) -> list[PersonalAccessToken]:
        """Lo mas reciente primero, revocados y caducados incluidos."""

    @abstractmethod
    async def count_active(self, user_id: UUID, *, now: datetime) -> int: ...


class UserRepositoryPort(ABC):
    @abstractmethod
    async def add(self, user: User) -> User: ...

    @abstractmethod
    async def get(self, user_id: UUID) -> User | None: ...

    @abstractmethod
    async def get_by_firebase_uid(self, firebase_uid: str) -> User | None: ...

    @abstractmethod
    async def get_by_email(self, email: str) -> User | None:
        """Sin distinguir mayusculas. Firebase no repite emails dentro de un proyecto."""

    @abstractmethod
    async def update(self, user: User) -> User: ...

    @abstractmethod
    async def get_for_update(self, user_id: UUID) -> User | None:
        """Bloquea la fila del usuario hasta el final de la transaccion."""

    @abstractmethod
    async def lock_admins(self) -> list[UUID]:
        """Bloquea las filas de todos los admins y devuelve sus ids.

        Lo usa quien degrada a un admin: bloquear solo la fila objetivo no basta,
        porque dos admins degradandose el uno al otro bloquearian filas distintas y
        ambos verian "queda otro admin". Si ademas hace falta la fila objetivo, se
        bloquea DESPUES de esta llamada.
        """

    @abstractmethod
    async def list_admin(self, filters: AdminUserFilters) -> list[User]:
        """Los mas recientes primero."""

    @abstractmethod
    async def count_admin(self, filters: AdminUserFilters) -> int: ...

    @abstractmethod
    async def add_role_event(self, event: UserRoleEvent) -> None:
        """Auditoria append-only de los cambios de rol."""

    @abstractmethod
    async def list_role_events(self, user_id: UUID) -> list[UserRoleEvent]:
        """Del mas reciente al mas antiguo."""


class ProfessionalRepositoryPort(ABC):
    @abstractmethod
    async def add(self, professional: Professional) -> Professional: ...

    @abstractmethod
    async def get(self, professional_id: UUID) -> Professional | None: ...

    @abstractmethod
    async def get_by_user_id(self, user_id: UUID) -> Professional | None: ...

    @abstractmethod
    async def get_many_by_user_ids(self, user_ids: set[UUID]) -> dict[UUID, Professional]:
        """Perfiles indexados por `user_id`; los usuarios sin perfil no aparecen."""

    @abstractmethod
    async def get_for_update(self, professional_id: UUID) -> Professional | None:
        """Bloquea la fila hasta el final de la transaccion (aprobar/rechazar el alta).

        Si hace falta tambien la cuenta, se bloquea DESPUES del profesional: siempre
        en ese orden, para no interbloquear.
        """

    @abstractmethod
    async def update(self, professional: Professional) -> Professional: ...

    @abstractmethod
    async def list_daily_digest_recipients(self) -> list[Professional]:
        """Quienes tienen activado el resumen diario, con el alta aprobada y algun oficio.

        Solo el alta aprobada puede comprar (F02), y sin oficios no hay nada que ofrecer.
        El saldo y la deuda los comprueba el caso de uso con la cuenta. Orden estable (por
        fecha de alta) para repartir el envio.
        """

    @abstractmethod
    async def list_admin(
        self,
        *,
        query: str | None,
        limit: int,
        offset: int,
        verification_status: VerificationStatus | None = None,
    ) -> list[Professional]:
        """Con estado `pending`, es la cola de validacion: los mas antiguos primero."""

    @abstractmethod
    async def count_admin(
        self, *, query: str | None, verification_status: VerificationStatus | None = None
    ) -> int: ...

    @abstractmethod
    async def count_all(self) -> int: ...

    @abstractmethod
    async def add_verification_event(self, event: VerificationEvent) -> None:
        """Auditoria append-only de la validacion."""

    @abstractmethod
    async def list_verification_events(self, professional_id: UUID) -> list[VerificationEvent]:
        """Del mas antiguo al mas reciente."""


class CategoryRepositoryPort(ABC):
    @abstractmethod
    async def list_active(self) -> list[Category]: ...

    @abstractmethod
    async def list_all(self) -> list[Category]:
        """Todo el catalogo, tambien lo desactivado: lo que gestiona el admin."""

    @abstractmethod
    async def get(self, category_id: UUID) -> Category | None: ...

    @abstractmethod
    async def get_by_slug(self, slug: str) -> Category | None: ...

    @abstractmethod
    async def get_for_update(self, category_id: UUID) -> Category | None:
        """Bloquea la categoria hasta el final de la transaccion.

        `update` reescribe todos sus servicios: sin el bloqueo, dos ediciones de la
        misma categoria a la vez se pisarian. Tambien hace esperar a quien la anade a
        un perfil, para que `is_in_use` lo vea antes de borrarla.
        """

    @abstractmethod
    async def get_by_service(self, service_id: UUID) -> Category | None:
        """La categoria a la que pertenece el servicio, con todos sus servicios."""

    @abstractmethod
    async def get_many(self, category_ids: set[UUID]) -> list[Category]: ...

    @abstractmethod
    async def add(self, category: Category) -> Category: ...

    @abstractmethod
    async def update(self, category: Category) -> Category:
        """Persiste la categoria y sus servicios: crea los nuevos y actualiza los demas.

        Los servicios que ya no estan en la categoria no se borran aqui: borrar es
        `delete_service`, solo para lo que nada usa.
        """

    @abstractmethod
    async def delete(self, category_id: UUID) -> None:
        """Borra la categoria y sus servicios. Solo si `is_in_use` es False."""

    @abstractmethod
    async def delete_service(self, service_id: UUID) -> None:
        """Borra un servicio. Solo si `is_service_in_use` es False."""

    @abstractmethod
    async def is_in_use(self, category_id: UUID) -> bool:
        """Si algun lead o profesional usa la categoria o alguno de sus servicios."""

    @abstractmethod
    async def is_service_in_use(self, service_id: UUID) -> bool:
        """Si algun lead o profesional usa el servicio."""


class PostalCodeRepositoryPort(ABC):
    @abstractmethod
    async def get(self, code: PostalCode) -> PostalCodeInfo | None: ...


class ProcessedEventRepositoryPort(ABC):
    """Registro de eventos de pasarela ya procesados (idempotencia del webhook)."""

    @abstractmethod
    async def mark_processed(
        self, event_id: str, event_type: str, payload: dict[str, object]
    ) -> bool:
        """Registra el evento y devuelve True si es la primera vez que se ve.

        Si devuelve False el evento ya se proceso y el caso de uso debe abortar sin
        repetir efectos.
        """


class PurchaseReviewRepositoryPort(ABC):
    """Historial append-only de revisiones solicitadas por administracion."""

    @abstractmethod
    async def add(self, review: PurchaseReview) -> PurchaseReview: ...

    @abstractmethod
    async def list_for_purchase(self, purchase_id: UUID) -> list[PurchaseReview]: ...


class ProfessionalAccountRepositoryPort(ABC):
    """Cuenta de recarga + saldo. Una por profesional, creada al iniciar la recarga."""

    @abstractmethod
    async def add(self, account: ProfessionalAccount) -> ProfessionalAccount: ...

    @abstractmethod
    async def update(self, account: ProfessionalAccount) -> ProfessionalAccount: ...

    @abstractmethod
    async def get(self, professional_id: UUID) -> ProfessionalAccount | None: ...

    @abstractmethod
    async def get_for_update(self, professional_id: UUID) -> ProfessionalAccount | None:
        """Bloquea la cuenta hasta el final de la transaccion.

        Es lo que impide gastar dos veces el mismo saldo en compras simultaneas.
        Quien bloquee tambien un lead debe bloquear primero el lead y despues la
        cuenta, siempre en ese orden, para no provocar interbloqueos.
        """

    @abstractmethod
    async def get_by_customer_for_update(self, customer_id: str) -> ProfessionalAccount | None:
        """Cuenta asociada al cliente de la pasarela, bloqueada (eventos del webhook)."""

    @abstractmethod
    async def get_many(self, professional_ids: set[UUID]) -> dict[UUID, ProfessionalAccount]: ...

    @abstractmethod
    async def count_active(self, *, now: datetime) -> int: ...


class CreditLedgerRepositoryPort(ABC):
    """Libro append-only de movimientos de saldo."""

    @abstractmethod
    async def add_if_absent(self, entry: CreditEntry) -> bool:
        """Registra el movimiento y devuelve True si no existia otro igual.

        "Igual" es el mismo `kind` con la misma `source_ref`. Si devuelve False el
        movimiento ya se habia aplicado y el caso de uso no debe tocar el saldo.
        """

    @abstractmethod
    async def list_for_professional(
        self, professional_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> list[CreditEntry]: ...

    @abstractmethod
    async def latest_topup(self, professional_id: UUID) -> CreditEntry | None:
        """Ultima recarga cobrada: dice cuanto paga ESTE profesional al mes."""

    @abstractmethod
    async def first_topup(self, professional_id: UUID) -> CreditEntry | None:
        """Primera recarga cobrada: la que se reembolsa si se rechaza el alta."""

    @abstractmethod
    async def find(self, kind: CreditEntryKind, source_ref: str) -> CreditEntry | None:
        """El movimiento de ese tipo para ese hecho, si ya se registro."""

    @abstractmethod
    async def topup_totals(self) -> dict[str, int]:
        """Suma de recargas cobradas por divisa (en centimos)."""

    @abstractmethod
    async def daily_topups(self, *, start: datetime, end: datetime, tz: str) -> list[DailyCount]:
        """Recargas cobradas por dia en `[start, end)`, con su importe."""


class InvoiceRepositoryPort(ABC):
    """Facturas emitidas por la pasarela. Append-only."""

    @abstractmethod
    async def add_if_absent(self, invoice: Invoice) -> bool:
        """Guarda la factura y devuelve True si no estaba ya guardada.

        La identifica `gateway_invoice_id`: un webhook repetido no la duplica.
        """


class FeatureFlagRepositoryPort(ABC):
    """Solo lectura: las flags se cambian directamente en la base de datos."""

    @abstractmethod
    async def list_for(self, environment: FlagEnvironment) -> list[FeatureFlag]:
        """Las flags de ese entorno, por nombre."""


class SubscriptionPriceRepositoryPort(ABC):
    """Historial append-only del importe de la mensualidad."""

    @abstractmethod
    async def add(self, price: SubscriptionPrice) -> SubscriptionPrice: ...

    @abstractmethod
    async def current(self) -> SubscriptionPrice | None:
        """La mas reciente, o None si el admin aun no la ha fijado."""


class OutboundEmailRepositoryPort(ABC):
    """Cola de correos pendientes de entrega (outbox)."""

    @abstractmethod
    async def enqueue(self, email: OutboundEmail) -> bool:
        """Guarda el correo y devuelve True si es nuevo.

        False si ya habia uno con el mismo `(kind, business_key)`: no se toca el que
        existe, este o no enviado. Es lo que impide avisar dos veces del mismo hecho.
        """

    @abstractmethod
    async def claim_next_due(self, *, now: datetime) -> OutboundEmail | None:
        """Bloquea el pendiente mas antiguo cuyo intento ya toca, saltando los bloqueados.

        El bloqueo dura hasta el final de la transaccion: otra ejecucion del job no ve
        este correo mientras se envia, y no espera por el, coge el siguiente.
        """

    @abstractmethod
    async def update(self, email: OutboundEmail) -> OutboundEmail: ...
