"""Composition root: cablea puertos con adaptadores.

Es el unico sitio donde la eleccion de tecnologia se hace explicita. Los casos de
uso se construyen por peticion con la sesion de esa peticion, de modo que cada
transaccion queda aislada. No se usa libreria de DI: un contenedor de ~100 lineas
es mas facil de leer y de sustituir en los tests.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.application.ports import (
    AuthActionLinkPort,
    AuthenticatedIdentity,
    ClockPort,
    EmailPort,
    EmailTemplatePort,
    IdGeneratorPort,
    PaymentPort,
    PhoneVerificationPort,
    SecretGeneratorPort,
    StoragePort,
    TokenVerifierPort,
    UnsubscribeTokenPort,
)
from app.application.use_cases import (
    AddProfessionalDocument,
    AdjustProfessionalCredit,
    ApplyChargeback,
    ApplySubscriptionEvent,
    ApproveProfessional,
    AuthEmailLimits,
    AuthenticateAccessToken,
    ChangeLeadAvailability,
    ChangeUserRole,
    CountAdminUsers,
    CreateCategory,
    CreateLead,
    CreateService,
    CreditLedgerService,
    DeleteCategory,
    DeleteService,
    DeliverPasswordReset,
    DeliverPendingEmails,
    EmailOutbox,
    GetAdminMetrics,
    GetCategoryForAdmin,
    GetLandingServiceImage,
    GetLeadDetail,
    GetLeadPricing,
    GetLowestLeadPrice,
    GetMetricsTimeseries,
    GetProfessionalAccount,
    GetProfessionalProfile,
    GetVerificationDossier,
    HandlePaymentEvent,
    IsFeatureEnabled,
    IssueAccessToken,
    ListAccessTokens,
    ListAdminLeads,
    ListAdminProfessionals,
    ListAdminPurchases,
    ListAdminUsers,
    ListCatalogForAdmin,
    ListCategories,
    ListFeatureFlags,
    ListLeadPurchasesForAdmin,
    ListLeads,
    ListMyPurchases,
    ListUserRoleEvents,
    MarkPurchaseForReview,
    NotifyClientLeadCompleted,
    OpenBillingPortal,
    OriginLimit,
    RejectProfessional,
    ReleaseExpiredReservations,
    RemoveProfessionalDocument,
    RequestCatalogImageUpload,
    RequestPasswordReset,
    RequestPhotoUpload,
    RequestProfessionalUpload,
    RevokeAccessToken,
    SendClientLeadNotices,
    SendDailyDigest,
    SendEmailVerification,
    SetLeadPrice,
    SetSubscriptionPrice,
    StartLeadPurchase,
    StartPhoneVerification,
    StartSubscription,
    SubmitForReview,
    SubscriptionPricing,
    SyncUserFromIdentity,
    UnsubscribeFromDailyDigest,
    UpdateCategory,
    UpdateService,
    UpsertProfessionalProfile,
)
from app.config import Settings, get_settings
from app.domain.exceptions import DomainError, ProfessionalNotFoundError
from app.domain.models import FlagEnvironment, Professional, ServiceArea, User
from app.infrastructure.adapters.clock import SecureRandomSecrets
from app.infrastructure.adapters.db.repositories import (
    SqlAlchemyAccessTokenRepository,
    SqlAlchemyCategoryRepository,
    SqlAlchemyCreditLedgerRepository,
    SqlAlchemyFeatureFlagRepository,
    SqlAlchemyInvoiceRepository,
    SqlAlchemyLeadRepository,
    SqlAlchemyOutboundEmailRepository,
    SqlAlchemyPostalCodeRepository,
    SqlAlchemyProcessedEventRepository,
    SqlAlchemyProfessionalAccountRepository,
    SqlAlchemyProfessionalRepository,
    SqlAlchemyPurchaseRepository,
    SqlAlchemyPurchaseReviewRepository,
    SqlAlchemyRateLimiter,
    SqlAlchemySubscriptionPriceRepository,
    SqlAlchemyUserRepository,
)
from app.infrastructure.adapters.db.session import SqlAlchemyUnitOfWork
from app.infrastructure.adapters.email import (
    ConsoleEmailSender,
    HmacUnsubscribeTokens,
    JinjaEmailTemplates,
    SendGridEmailSender,
)
from app.infrastructure.adapters.sms import ConsolePhoneVerifier, TwilioPhoneVerifier
from app.infrastructure.adapters.storage.gcs_adapter import GCSStorage
from app.infrastructure.adapters.storage.s3_adapter import S3Storage


def create_storage(settings: Settings) -> StoragePort:
    if settings.storage_backend == "gcs":
        return GCSStorage(
            bucket=settings.gcs_bucket,
            signed_url_expires_seconds=settings.gcs_signed_url_expires_seconds,
        )
    return S3Storage(
        bucket=settings.s3_bucket,
        endpoint_url=settings.s3_endpoint_url,
        access_key_id=settings.s3_access_key_id,
        secret_access_key=settings.s3_secret_access_key,
        region=settings.s3_region,
        public_base_url=settings.s3_public_base_url,
        presign_expires_seconds=settings.s3_presign_expires_seconds,
    )


def create_document_storage(settings: Settings) -> StoragePort:
    """Bucket privado de los documentos de alta. Nunca se sirve con URL publica."""
    if settings.storage_backend == "gcs":
        return GCSStorage(
            bucket=settings.gcs_private_bucket,
            signed_url_expires_seconds=settings.gcs_signed_url_expires_seconds,
        )
    return S3Storage(
        bucket=settings.s3_private_bucket,
        endpoint_url=settings.s3_endpoint_url,
        access_key_id=settings.s3_access_key_id,
        secret_access_key=settings.s3_secret_access_key,
        region=settings.s3_region,
        presign_expires_seconds=settings.s3_presign_expires_seconds,
    )


def create_phone_verifier(settings: Settings, clock: ClockPort) -> PhoneVerificationPort | None:
    """`None` desactiva la verificacion por SMS: el formulario publica sin codigo."""
    if settings.phone_verification_backend == "console":
        return ConsolePhoneVerifier(clock=clock)
    if settings.phone_verification_backend == "twilio":
        return TwilioPhoneVerifier(
            api_key_sid=settings.twilio_api_key_sid.strip(),
            api_key_secret=settings.twilio_api_key_secret.strip(),
            service_sid=settings.twilio_verify_service_sid.strip(),
        )
    return None


def create_email_sender(settings: Settings) -> EmailPort | None:
    """`None` desactiva el correo: quien notifica se salta el envio."""
    if settings.email_backend == "console":
        return ConsoleEmailSender()
    if settings.email_backend == "sendgrid":
        return SendGridEmailSender(
            api_key=settings.sendgrid_api_key.strip(),
            from_email=settings.email_from_address.strip(),
            from_name=settings.email_from_name.strip(),
            reply_to=settings.email_reply_to.strip(),
        )
    return None


# Solo para development y test: `Settings` exige una clave propia en staging y produccion.
DEV_UNSUBSCRIBE_SECRET = "dev-only-unsubscribe-secret-not-for-production"


def create_unsubscribe_tokens(settings: Settings) -> UnsubscribeTokenPort:
    return HmacUnsubscribeTokens(
        secret=settings.unsubscribe_token_secret.strip() or DEV_UNSUBSCRIBE_SECRET
    )


@dataclass(slots=True)
class Infrastructure:
    """Recursos de proceso: se crean al arrancar y se comparten entre peticiones."""

    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    payments: PaymentPort
    storage: StoragePort
    token_verifier: TokenVerifierPort
    clock: ClockPort
    ids: IdGeneratorPort
    # De proceso: el adaptador de consola guarda los codigos en memoria.
    phone_verifier: PhoneVerificationPort | None = None
    email_sender: EmailPort | None = None
    auth_links: AuthActionLinkPort | None = None
    # Sin estado ni red: se comparte entre peticiones y los tests usan el real.
    email_templates: EmailTemplatePort = field(default_factory=JinjaEmailTemplates)
    document_storage: StoragePort | None = None
    """Bucket privado. `None` solo en tests que no tocan documentos."""
    secrets: SecretGeneratorPort = field(default_factory=SecureRandomSecrets)

    @property
    def auth_action_links(self) -> AuthActionLinkPort:
        if self.auth_links is None:
            raise RuntimeError("Falta configurar el proveedor de enlaces de cuenta")
        return self.auth_links

    @property
    def documents(self) -> StoragePort:
        if self.document_storage is None:
            raise RuntimeError("Falta configurar el almacenamiento privado de documentos")
        return self.document_storage


def get_infrastructure(request: Request) -> Infrastructure:
    infra: Infrastructure = request.app.state.infrastructure
    return infra


InfraDep = Annotated[Infrastructure, Depends(get_infrastructure)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


async def get_session(infra: InfraDep) -> AsyncIterator[AsyncSession]:
    async with infra.session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


SessionDep = Annotated[AsyncSession, Depends(get_session)]


@dataclass(slots=True)
class RequestContainer:
    """Todos los casos de uso listos para una peticion concreta."""

    infra: Infrastructure
    session: AsyncSession
    uow: SqlAlchemyUnitOfWork

    users: SqlAlchemyUserRepository
    professionals: SqlAlchemyProfessionalRepository
    leads: SqlAlchemyLeadRepository
    purchases: SqlAlchemyPurchaseRepository
    reviews: SqlAlchemyPurchaseReviewRepository
    categories: SqlAlchemyCategoryRepository
    postal_codes: SqlAlchemyPostalCodeRepository
    processed_events: SqlAlchemyProcessedEventRepository
    accounts: SqlAlchemyProfessionalAccountRepository
    ledger: SqlAlchemyCreditLedgerRepository
    subscription_prices: SqlAlchemySubscriptionPriceRepository
    invoices: SqlAlchemyInvoiceRepository
    feature_flags: SqlAlchemyFeatureFlagRepository
    outbound_emails: SqlAlchemyOutboundEmailRepository
    access_tokens: SqlAlchemyAccessTokenRepository

    @classmethod
    def build(cls, infra: Infrastructure, session: AsyncSession) -> RequestContainer:
        return cls(
            infra=infra,
            session=session,
            uow=SqlAlchemyUnitOfWork(session),
            users=SqlAlchemyUserRepository(session),
            professionals=SqlAlchemyProfessionalRepository(session),
            leads=SqlAlchemyLeadRepository(session),
            purchases=SqlAlchemyPurchaseRepository(session),
            reviews=SqlAlchemyPurchaseReviewRepository(session),
            categories=SqlAlchemyCategoryRepository(session),
            postal_codes=SqlAlchemyPostalCodeRepository(session),
            processed_events=SqlAlchemyProcessedEventRepository(session),
            accounts=SqlAlchemyProfessionalAccountRepository(session),
            ledger=SqlAlchemyCreditLedgerRepository(session),
            subscription_prices=SqlAlchemySubscriptionPriceRepository(session),
            invoices=SqlAlchemyInvoiceRepository(session),
            feature_flags=SqlAlchemyFeatureFlagRepository(session),
            outbound_emails=SqlAlchemyOutboundEmailRepository(session),
            access_tokens=SqlAlchemyAccessTokenRepository(session),
        )

    @property
    def pricing(self) -> SubscriptionPricing:
        return SubscriptionPricing(prices=self.subscription_prices)

    @property
    def credit(self) -> CreditLedgerService:
        return CreditLedgerService(accounts=self.accounts, ledger=self.ledger, ids=self.infra.ids)

    # ------------------------------ Casos de uso -------------------------

    @property
    def create_lead(self) -> CreateLead:
        return CreateLead(
            leads=self.leads,
            categories=self.categories,
            postal_codes=self.postal_codes,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
            max_purchases=self.infra.settings.lead_max_purchases,
            service_area=ServiceArea.from_prefixes(self.infra.settings.covered_postal_prefixes),
            phone_verifier=self.infra.phone_verifier,
        )

    @property
    def unsubscribe_daily_digest(self) -> UnsubscribeFromDailyDigest:
        return UnsubscribeFromDailyDigest(
            tokens=create_unsubscribe_tokens(self.infra.settings),
            professionals=self.professionals,
            uow=self.uow,
        )

    @property
    def send_daily_digest(self) -> SendDailyDigest:
        return SendDailyDigest(
            professionals=self.professionals,
            accounts=self.accounts,
            users=self.users,
            leads=self.leads,
            categories=self.categories,
            clock=self.infra.clock,
            uow=self.uow,
            outbox=self.email_outbox,
            templates=self.infra.email_templates,
            tokens=create_unsubscribe_tokens(self.infra.settings),
            web_url=self.infra.settings.public_web_url,
            api_url=self.infra.settings.public_api_url,
        )

    @property
    def _auth_email_limits(self) -> AuthEmailLimits:
        return AuthEmailLimits(
            limiter=SqlAlchemyRateLimiter(self.session), clock=self.infra.clock, uow=self.uow
        )

    @property
    def request_password_reset(self) -> RequestPasswordReset:
        return RequestPasswordReset(
            limiter=self._auth_email_limits,
            sender=self.infra.email_sender,
            per_origin_hourly=self.infra.settings.auth_email_per_ip_hourly,
            per_recipient_hourly=self.infra.settings.auth_email_per_recipient_hourly,
        )

    @property
    def deliver_password_reset(self) -> DeliverPasswordReset:
        # Sin sesion de BD: corre despues de responder, cuando la de la peticion ya se cerro.
        return DeliverPasswordReset(
            links=self.infra.auth_action_links,
            sender=self.infra.email_sender,
            templates=self.infra.email_templates,
            web_url=self.infra.settings.public_web_url,
        )

    @property
    def send_email_verification(self) -> SendEmailVerification:
        return SendEmailVerification(
            links=self.infra.auth_action_links,
            sender=self.infra.email_sender,
            templates=self.infra.email_templates,
            limits=self._auth_email_limits,
            web_url=self.infra.settings.public_web_url,
        )

    @property
    def start_phone_verification(self) -> StartPhoneVerification:
        return StartPhoneVerification(
            verifier=self.infra.phone_verifier,
            origin_limit=OriginLimit(
                limiter=SqlAlchemyRateLimiter(self.session),
                clock=self.infra.clock,
                uow=self.uow,
                limit=self.infra.settings.phone_verification_per_ip_hourly,
                window=timedelta(hours=1),
            ),
        )

    @property
    def list_leads(self) -> ListLeads:
        return ListLeads(
            leads=self.leads, categories=self.categories, professionals=self.professionals
        )

    @property
    def lead_detail(self) -> GetLeadDetail:
        return GetLeadDetail(
            leads=self.leads,
            purchases=self.purchases,
            categories=self.categories,
            professionals=self.professionals,
        )

    @property
    def start_purchase(self) -> StartLeadPurchase:
        return StartLeadPurchase(
            leads=self.leads,
            purchases=self.purchases,
            professionals=self.professionals,
            categories=self.categories,
            accounts=self.accounts,
            credit=self.credit,
            payments=self.infra.payments,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
            lead_completed=self.lead_completed_notice,
            web_base_url=self.infra.settings.public_web_url,
            reservation_ttl_minutes=self.infra.settings.purchase_reservation_ttl_minutes,
            enforce_category_match=self.infra.settings.enforce_category_match,
        )

    @property
    def lead_pricing(self) -> GetLeadPricing:
        return GetLeadPricing(leads=self.leads, categories=self.categories)

    @property
    def set_lead_price(self) -> SetLeadPrice:
        return SetLeadPrice(leads=self.leads, categories=self.categories, uow=self.uow)

    @property
    def list_catalog(self) -> ListCatalogForAdmin:
        return ListCatalogForAdmin(categories=self.categories)

    @property
    def get_category_for_admin(self) -> GetCategoryForAdmin:
        return GetCategoryForAdmin(categories=self.categories)

    @property
    def create_category(self) -> CreateCategory:
        return CreateCategory(categories=self.categories, ids=self.infra.ids, uow=self.uow)

    @property
    def update_category(self) -> UpdateCategory:
        return UpdateCategory(categories=self.categories, uow=self.uow)

    @property
    def delete_category(self) -> DeleteCategory:
        return DeleteCategory(categories=self.categories, storage=self.infra.storage, uow=self.uow)

    @property
    def create_service(self) -> CreateService:
        return CreateService(categories=self.categories, ids=self.infra.ids, uow=self.uow)

    @property
    def update_service(self) -> UpdateService:
        return UpdateService(categories=self.categories, storage=self.infra.storage, uow=self.uow)

    @property
    def delete_service(self) -> DeleteService:
        return DeleteService(categories=self.categories, storage=self.infra.storage, uow=self.uow)

    @property
    def admin_leads(self) -> ListAdminLeads:
        return ListAdminLeads(leads=self.leads, categories=self.categories)

    @property
    def change_lead_availability(self) -> ChangeLeadAvailability:
        return ChangeLeadAvailability(leads=self.leads, uow=self.uow)

    @property
    def admin_metrics(self) -> GetAdminMetrics:
        return GetAdminMetrics(
            leads=self.leads,
            purchases=self.purchases,
            professionals=self.professionals,
            accounts=self.accounts,
            ledger=self.ledger,
            clock=self.infra.clock,
        )

    @property
    def lead_purchases_for_admin(self) -> ListLeadPurchasesForAdmin:
        return ListLeadPurchasesForAdmin(
            purchases=self.purchases, professionals=self.professionals, reviews=self.reviews
        )

    @property
    def admin_professionals(self) -> ListAdminProfessionals:
        return ListAdminProfessionals(
            professionals=self.professionals,
            categories=self.categories,
            accounts=self.accounts,
            clock=self.infra.clock,
        )

    @property
    def admin_users(self) -> ListAdminUsers:
        return ListAdminUsers(
            users=self.users,
            professionals=self.professionals,
            accounts=self.accounts,
            clock=self.infra.clock,
        )

    @property
    def issue_access_token(self) -> IssueAccessToken:
        return IssueAccessToken(
            tokens=self.access_tokens,
            users=self.users,
            secrets=self.infra.secrets,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
            feature=self.is_feature_enabled,
        )

    @property
    def list_access_tokens(self) -> ListAccessTokens:
        return ListAccessTokens(tokens=self.access_tokens)

    @property
    def revoke_access_token(self) -> RevokeAccessToken:
        return RevokeAccessToken(tokens=self.access_tokens, clock=self.infra.clock, uow=self.uow)

    @property
    def authenticate_access_token(self) -> AuthenticateAccessToken:
        return AuthenticateAccessToken(
            tokens=self.access_tokens, users=self.users, clock=self.infra.clock, uow=self.uow
        )

    @property
    def admin_user_counts(self) -> CountAdminUsers:
        return CountAdminUsers(users=self.users)

    @property
    def change_user_role(self) -> ChangeUserRole:
        return ChangeUserRole(
            users=self.users, clock=self.infra.clock, ids=self.infra.ids, uow=self.uow
        )

    @property
    def user_role_events(self) -> ListUserRoleEvents:
        return ListUserRoleEvents(users=self.users)

    @property
    def admin_purchases(self) -> ListAdminPurchases:
        return ListAdminPurchases(
            purchases=self.purchases,
            leads=self.leads,
            categories=self.categories,
            professionals=self.professionals,
            reviews=self.reviews,
        )

    @property
    def metrics_timeseries(self) -> GetMetricsTimeseries:
        return GetMetricsTimeseries(
            leads=self.leads, purchases=self.purchases, ledger=self.ledger, clock=self.infra.clock
        )

    @property
    def mark_purchase_for_review(self) -> MarkPurchaseForReview:
        return MarkPurchaseForReview(
            purchases=self.purchases,
            reviews=self.reviews,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
        )

    @property
    def handle_payment_event(self) -> HandlePaymentEvent:
        return HandlePaymentEvent(
            purchases=self.purchases,
            leads=self.leads,
            processed_events=self.processed_events,
            payments=self.infra.payments,
            clock=self.infra.clock,
            uow=self.uow,
            credit=self.credit,
            subscriptions=ApplySubscriptionEvent(
                accounts=self.accounts,
                credit=self.credit,
                invoices=self.invoices,
                clock=self.infra.clock,
                ids=self.infra.ids,
            ),
            chargebacks=ApplyChargeback(
                accounts=self.accounts,
                ledger=self.ledger,
                credit=self.credit,
                clock=self.infra.clock,
            ),
            lead_completed=self.lead_completed_notice,
        )

    @property
    def my_purchases(self) -> ListMyPurchases:
        return ListMyPurchases(
            purchases=self.purchases,
            leads=self.leads,
            categories=self.categories,
            clock=self.infra.clock,
        )

    @property
    def release_reservations(self) -> ReleaseExpiredReservations:
        return ReleaseExpiredReservations(
            purchases=self.purchases,
            payments=self.infra.payments,
            clock=self.infra.clock,
            uow=self.uow,
            credit=self.credit,
        )

    @property
    def email_outbox(self) -> EmailOutbox:
        return EmailOutbox(emails=self.outbound_emails, clock=self.infra.clock, ids=self.infra.ids)

    @property
    def send_client_notices(self) -> SendClientLeadNotices:
        return SendClientLeadNotices(
            leads=self.leads,
            notifier=self.lead_completed_notice,
            clock=self.infra.clock,
            uow=self.uow,
        )

    @property
    def lead_completed_notice(self) -> NotifyClientLeadCompleted:
        return NotifyClientLeadCompleted(
            purchases=self.purchases,
            professionals=self.professionals,
            outbox=self.email_outbox,
            templates=self.infra.email_templates,
        )

    @property
    def deliver_pending_emails(self) -> DeliverPendingEmails:
        return DeliverPendingEmails(
            emails=self.outbound_emails,
            sender=self.infra.email_sender,
            clock=self.infra.clock,
            uow=self.uow,
        )

    @property
    def start_subscription(self) -> StartSubscription:
        return StartSubscription(
            accounts=self.accounts,
            pricing=self.pricing,
            payments=self.infra.payments,
            clock=self.infra.clock,
            uow=self.uow,
            web_base_url=self.infra.settings.public_web_url,
            currency=self.infra.settings.default_currency,
        )

    @property
    def billing_portal(self) -> OpenBillingPortal:
        return OpenBillingPortal(
            accounts=self.accounts,
            payments=self.infra.payments,
            web_base_url=self.infra.settings.public_web_url,
        )

    @property
    def get_account(self) -> GetProfessionalAccount:
        return GetProfessionalAccount(
            accounts=self.accounts,
            ledger=self.ledger,
            pricing=self.pricing,
            clock=self.infra.clock,
            currency=self.infra.settings.default_currency,
        )

    @property
    def set_subscription_price(self) -> SetSubscriptionPrice:
        return SetSubscriptionPrice(
            prices=self.subscription_prices,
            pricing=self.pricing,
            payments=self.infra.payments,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
            currency=self.infra.settings.default_currency,
        )

    @property
    def adjust_credit(self) -> AdjustProfessionalCredit:
        return AdjustProfessionalCredit(
            professionals=self.professionals,
            accounts=self.accounts,
            credit=self.credit,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
            currency=self.infra.settings.default_currency,
        )

    @property
    def sync_user(self) -> SyncUserFromIdentity:
        return SyncUserFromIdentity(
            users=self.users, clock=self.infra.clock, ids=self.infra.ids, uow=self.uow
        )

    @property
    def upsert_profile(self) -> UpsertProfessionalProfile:
        return UpsertProfessionalProfile(
            professionals=self.professionals,
            categories=self.categories,
            postal_codes=self.postal_codes,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
            accounts=self.accounts,
            payments=self.infra.payments,
            service_area=ServiceArea.from_prefixes(self.infra.settings.covered_postal_prefixes),
        )

    @property
    def request_professional_upload(self) -> RequestProfessionalUpload:
        return RequestProfessionalUpload(media=self.infra.storage, documents=self.infra.documents)

    @property
    def add_professional_document(self) -> AddProfessionalDocument:
        return AddProfessionalDocument(
            professionals=self.professionals,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
        )

    @property
    def remove_professional_document(self) -> RemoveProfessionalDocument:
        return RemoveProfessionalDocument(
            professionals=self.professionals, documents=self.infra.documents, uow=self.uow
        )

    @property
    def submit_for_review(self) -> SubmitForReview:
        return SubmitForReview(
            professionals=self.professionals,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
        )

    @property
    def approve_professional(self) -> ApproveProfessional:
        return ApproveProfessional(
            professionals=self.professionals,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
        )

    @property
    def reject_professional(self) -> RejectProfessional:
        return RejectProfessional(
            professionals=self.professionals,
            accounts=self.accounts,
            ledger=self.ledger,
            credit=self.credit,
            payments=self.infra.payments,
            clock=self.infra.clock,
            ids=self.infra.ids,
            uow=self.uow,
        )

    @property
    def verification_dossier(self) -> GetVerificationDossier:
        return GetVerificationDossier(
            professionals=self.professionals,
            categories=self.categories,
            users=self.users,
            documents=self.infra.documents,
        )

    @property
    def get_profile(self) -> GetProfessionalProfile:
        return GetProfessionalProfile(professionals=self.professionals, categories=self.categories)

    @property
    def list_categories(self) -> ListCategories:
        return ListCategories(categories=self.categories)

    @property
    def lowest_lead_price(self) -> GetLowestLeadPrice:
        return GetLowestLeadPrice(leads=self.leads, categories=self.categories)

    @property
    def list_feature_flags(self) -> ListFeatureFlags:
        return ListFeatureFlags(
            flags=self.feature_flags,
            environment=FlagEnvironment.for_deployment(self.infra.settings.environment),
        )

    @property
    def is_feature_enabled(self) -> IsFeatureEnabled:
        return IsFeatureEnabled(
            flags=self.feature_flags,
            environment=FlagEnvironment.for_deployment(self.infra.settings.environment),
        )

    @property
    def request_photo_upload(self) -> RequestPhotoUpload:
        return RequestPhotoUpload(storage=self.infra.storage)

    @property
    def request_catalog_image_upload(self) -> RequestCatalogImageUpload:
        return RequestCatalogImageUpload(categories=self.categories, storage=self.infra.storage)

    @property
    def landing_service_image(self) -> GetLandingServiceImage:
        return GetLandingServiceImage(categories=self.categories, storage=self.infra.storage)


def get_container(infra: InfraDep, session: SessionDep) -> RequestContainer:
    return RequestContainer.build(infra, session)


ContainerDep = Annotated[RequestContainer, Depends(get_container)]


# ------------------------------- Autenticacion ---------------------------


async def get_identity(
    infra: InfraDep,
    authorization: Annotated[str | None, Header()] = None,
) -> AuthenticatedIdentity:
    """Valida el ID token de Firebase del header Authorization."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHENTICATED", "message": "Falta el token de autenticacion"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization.split(" ", 1)[1].strip()
    try:
        return await infra.token_verifier.verify(token)
    except DomainError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": exc.code, "message": exc.message},
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


IdentityDep = Annotated[AuthenticatedIdentity, Depends(get_identity)]


async def get_current_user(container: ContainerDep, identity: IdentityDep) -> User:
    """Espeja la identidad de Firebase en nuestra tabla `users` y la devuelve."""
    return await container.sync_user.execute(identity)


CurrentUserDep = Annotated[User, Depends(get_current_user)]


async def get_current_professional(container: ContainerDep, user: CurrentUserDep) -> Professional:
    professional = await container.professionals.get_by_user_id(user.id)
    if professional is None:
        raise ProfessionalNotFoundError(
            "Completa tu perfil profesional antes de acceder a las solicitudes"
        )
    return professional


CurrentProfessionalDep = Annotated[Professional, Depends(get_current_professional)]


async def require_admin(user: CurrentUserDep) -> User:
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "PERMISSION_DENIED", "message": "Se requiere rol de administrador"},
        )
    return user


AdminDep = Annotated[User, Depends(require_admin)]


def get_locale(accept_language: Annotated[str | None, Header()] = None) -> str:
    """Idioma de la respuesta a partir de Accept-Language (es por defecto)."""
    if accept_language and accept_language.lower().strip().startswith("en"):
        return "en"
    return "es"


LocaleDep = Annotated[str, Depends(get_locale)]
