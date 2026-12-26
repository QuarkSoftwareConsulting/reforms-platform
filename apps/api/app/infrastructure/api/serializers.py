"""Conversion de resultados de casos de uso a schemas de respuesta.

Vive en la capa API porque conoce URLs publicas de CDN y el idioma de la peticion,
dos cosas que no pertenecen al dominio.
"""

from __future__ import annotations

from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor

from app.application.dto import (
    AccountSummary,
    AdminLeadItem,
    AdminLeadListResult,
    AdminMetrics,
    AdminProfessionalItem,
    AdminProfessionalListResult,
    AdminPurchaseItem,
    AdminPurchaseListResult,
    AdminUserItem,
    AdminUserListResult,
    LeadDetail,
    LeadListItem,
    LeadListResult,
    LeadPricing,
    MetricsTimeseries,
    PurchasedContact,
    SubscriptionPriceInfo,
    VerificationDossier,
)
from app.application.ports import PresignedUpload, StoragePort
from app.domain.models import (
    Category,
    ClientContact,
    CreditEntry,
    Lead,
    LeadPublicView,
    Professional,
    ProfessionalDocument,
    Purchase,
    PurchaseReview,
    Service,
    User,
    UserRoleEvent,
    VatBreakdown,
    vat_breakdown,
)
from app.domain.value_objects import Money
from app.infrastructure.api.schemas.admin import (
    AdminCategoryOut,
    AdminLeadListOut,
    AdminLeadOut,
    AdminMetricsOut,
    AdminProfessionalListOut,
    AdminProfessionalOut,
    AdminPurchaseLeadOut,
    AdminPurchaseListOut,
    AdminPurchaseOut,
    AdminServiceOut,
    AdminUserListOut,
    AdminUserOut,
    DailyMetricsOut,
    DocumentDownloadOut,
    LeadPricingOut,
    MetricsTimeseriesOut,
    PurchaseReviewOut,
    UserRoleEventOut,
    VerificationDossierOut,
    VerificationEventOut,
)
from app.infrastructure.api.schemas.billing import (
    AccountOut,
    AdminAccountOut,
    CreditEntryOut,
    SubscriptionPriceOut,
)
from app.infrastructure.api.schemas.common import MoneyOut
from app.infrastructure.api.schemas.leads import (
    CatalogCategoryOut,
    CategoryOut,
    ClientContactOut,
    CreateLeadOut,
    GuestLeadListOut,
    GuestLeadOut,
    LeadDetailOut,
    LeadListOut,
    LeadPublicOut,
    PresignPhotoOut,
    PurchaseOut,
    ServiceOut,
    VatBreakdownOut,
)
from app.infrastructure.api.schemas.professionals import (
    MediaOut,
    ProfessionalDocumentOut,
    ProfessionalOut,
    VerificationOut,
)
from app.infrastructure.api.schemas.purchases import PurchasedLeadOut

CURRENCY_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}


def money_out(money: Money) -> MoneyOut:
    symbol = CURRENCY_SYMBOLS.get(money.currency, money.currency)
    return MoneyOut(
        amount_cents=money.amount_cents,
        currency=money.currency,
        formatted=f"{money.units:.2f} {symbol}",
    )


def category_out(category: Category, locale: str) -> CategoryOut:
    return CategoryOut(
        id=category.id,
        slug=category.slug,
        name=category.name(locale),
        suggested_lead_price=money_out(category.suggested_lead_price),
    )


def service_out(service: Service, locale: str) -> ServiceOut:
    return ServiceOut(
        id=service.id,
        slug=service.slug,
        name=service.name(locale),
        featured=service.on_landing,
        landing_name=service.landing_name(locale),
    )


def admin_services_out(category: Category, storage: StoragePort) -> list[AdminServiceOut]:
    """Servicios para el panel. Las fotos se firman todas a la vez (llamada de red por foto)."""
    ordered = sorted(category.services, key=lambda s: s.sort_order)
    urls = public_urls(storage, (s.image_key for s in ordered if s.image_key))
    return [
        AdminServiceOut(
            id=s.id,
            slug=s.slug,
            name_es=s.name_es,
            name_en=s.name_en,
            sort_order=s.sort_order,
            active=s.active,
            featured=s.featured,
            image_key=s.image_key,
            landing_name_es=s.landing_name_es,
            landing_name_en=s.landing_name_en,
            image_url=urls[s.image_key] if s.image_key else None,
        )
        for s in ordered
    ]


def admin_category_summary_out(category: Category) -> AdminCategoryOut:
    """Sin servicios ni URLs firmadas: solo cuantos tiene."""
    return AdminCategoryOut(
        id=category.id,
        slug=category.slug,
        name_es=category.name_es,
        name_en=category.name_en,
        suggested_lead_price=money_out(category.suggested_lead_price),
        sort_order=category.sort_order,
        active=category.active,
        services_count=len(category.services),
    )


def admin_category_out(category: Category, storage: StoragePort) -> AdminCategoryOut:
    return admin_category_summary_out(category).model_copy(
        update={"services": admin_services_out(category, storage)}
    )


def catalog_category_out(category: Category, locale: str) -> CatalogCategoryOut:
    return CatalogCategoryOut(
        **category_out(category, locale).model_dump(),
        services=[service_out(s, locale) for s in category.active_services],
    )


# La firma de una URL de GCS es una llamada de red (~0,5 s). Es espera de I/O, no de CPU:
# unos pocos hilos bastan aunque el servidor tenga 1 o 2 cores. Pool propio y acotado para
# no competir con el executor por defecto de asyncio.
_URL_SIGNING_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="sign-url")


def public_urls(storage: StoragePort, keys: Iterable[str]) -> dict[str, str]:
    """Resuelve varias claves a la vez; se llama desde un hilo, nunca desde el event loop."""
    unique = list(dict.fromkeys(keys))
    if len(unique) <= 1:
        return {key: storage.public_url(key) for key in unique}
    return dict(zip(unique, _URL_SIGNING_POOL.map(storage.public_url, unique), strict=True))


def lead_public_out(
    view: LeadPublicView,
    category: Category,
    price: Money,
    *,
    storage: StoragePort,
    locale: str,
    distance_km: float | None = None,
    already_purchased: bool = False,
    urls: dict[str, str] | None = None,
) -> LeadPublicOut:
    resolve = urls.__getitem__ if urls is not None else storage.public_url
    return LeadPublicOut(
        id=view.id,
        title=view.title,
        description=view.description,
        city=view.city,
        province=view.province,
        postal_code_prefix=view.postal_code_prefix,
        postal_code=view.postal_code,
        client_first_name=view.client_first_name,
        category=category_out(category, locale),
        services=[service_out(s, locale) for s in category.services_named(view.service_ids)],
        property_type=view.property_type,
        schedule=view.schedule,
        photo_urls=[resolve(key) for key in view.photo_keys],
        created_at=view.created_at,
        remaining_slots=view.remaining_slots,
        purchases_count=view.purchases_count,
        max_purchases=view.max_purchases,
        is_closed=view.is_closed,
        distance_km=distance_km,
        masked_phone=view.masked_phone,
        masked_email=view.masked_email,
        already_purchased=already_purchased,
        price=money_out(price),
        price_breakdown=vat_breakdown_out(vat_breakdown(price)),
    )


def vat_breakdown_out(breakdown: VatBreakdown) -> VatBreakdownOut:
    return VatBreakdownOut(
        net=money_out(breakdown.net),
        vat=money_out(breakdown.vat),
        rate_percent=breakdown.rate_percent,
    )


def lead_list_item_out(
    item: LeadListItem,
    *,
    storage: StoragePort,
    locale: str,
    urls: dict[str, str] | None = None,
) -> LeadPublicOut:
    return lead_public_out(
        item.lead,
        item.category,
        item.price,
        storage=storage,
        locale=locale,
        distance_km=item.distance_km,
        already_purchased=item.already_purchased,
        urls=urls,
    )


def guest_lead_list_out(result: LeadListResult, *, locale: str) -> GuestLeadListOut:
    return GuestLeadListOut(
        items=[
            GuestLeadOut(
                id=item.lead.id,
                category_name=category_out(item.category, locale).name,
                service_names=[
                    service_out(service, locale).name
                    for service in item.category.services
                    if service.id in item.lead.service_ids
                ],
                city=item.lead.city,
                price=money_out(item.price),
            )
            for item in result.items
        ],
        total=result.total,
        limit=result.limit,
        offset=result.offset,
    )


def lead_list_out(result: LeadListResult, *, storage: StoragePort, locale: str) -> LeadListOut:
    urls = public_urls(storage, (k for item in result.items for k in item.lead.photo_keys))
    return LeadListOut(
        items=[
            lead_list_item_out(item, storage=storage, locale=locale, urls=urls)
            for item in result.items
        ],
        total=result.total,
        limit=result.limit,
        offset=result.offset,
    )


def contact_out(contact: ClientContact) -> ClientContactOut:
    return ClientContactOut(
        name=contact.name,
        phone=contact.phone.value,
        email=contact.email.value if contact.email else None,
    )


def purchase_out(purchase: Purchase) -> PurchaseOut:
    return PurchaseOut(
        id=purchase.id,
        status=purchase.status.value,
        amount=money_out(purchase.price),
        credit_applied=(
            money_out(purchase.credit_applied) if purchase.credit_applied is not None else None
        ),
        created_at=purchase.created_at,
        paid_at=purchase.paid_at,
        reserved_until=purchase.reserved_until,
    )


def lead_detail_out(detail: LeadDetail, *, storage: StoragePort, locale: str) -> LeadDetailOut:
    return LeadDetailOut(
        lead=lead_public_out(
            detail.lead,
            detail.category,
            detail.price,
            storage=storage,
            locale=locale,
            distance_km=detail.distance_km,
            already_purchased=detail.is_unlocked,
        ),
        is_unlocked=detail.is_unlocked,
        contact=contact_out(detail.contact) if detail.contact else None,
        purchase=purchase_out(detail.purchase) if detail.purchase else None,
    )


def purchased_lead_out(entry: PurchasedContact, *, locale: str) -> PurchasedLeadOut:
    return PurchasedLeadOut(
        lead_id=entry.lead.id,
        title=entry.lead.title,
        city=entry.lead.location.city,
        province=entry.lead.location.province,
        category=category_out(entry.category, locale),
        purchase=purchase_out(entry.purchase),
        is_unlocked=entry.contact is not None,
        contact=contact_out(entry.contact) if entry.contact else None,
    )


def created_lead_out(lead: Lead) -> CreateLeadOut:
    return CreateLeadOut(
        id=lead.id,
        status=lead.status.value,
        city=lead.location.city,
        province=lead.location.province,
        created_at=lead.created_at,
    )


def professional_out(
    professional: Professional,
    categories: list[Category],
    locale: str,
    *,
    storage: StoragePort,
) -> ProfessionalOut:
    """Perfil propio del profesional. Los documentos salen sin URL: solo los abre el admin."""

    def media(key: str | None) -> MediaOut | None:
        return MediaOut(key=key, url=storage.public_url(key)) if key else None

    offered = [s for c in categories for s in c.services if s.id in professional.service_ids]
    return ProfessionalOut(
        id=professional.id,
        business_name=professional.business_name,
        phone=professional.phone.value,
        postal_code=professional.base_postal_code.value,
        city=professional.city,
        province=professional.province,
        service_radius_km=professional.service_radius_km,
        categories=[category_out(category, locale) for category in categories],
        services=[service_out(service, locale) for service in offered],
        professional_type=professional.professional_type,
        legal_name=professional.legal_name,
        tax_id=professional.tax_id.value if professional.tax_id else None,
        address=professional.address,
        profile_photo=media(professional.profile_photo_key),
        logo=media(professional.logo_key),
        work_photos=[
            MediaOut(key=key, url=storage.public_url(key)) for key in professional.work_photo_keys
        ],
        documents=[document_out(d) for d in professional.documents],
        verification=VerificationOut(
            status=professional.verification_status,
            submitted_at=professional.submitted_at,
            reviewed_at=professional.reviewed_at,
            rejection_reason=professional.rejection_reason,
            missing=professional.missing_for_review(),
        ),
        daily_digest_enabled=professional.daily_digest_enabled,
    )


def document_out(document: ProfessionalDocument) -> ProfessionalDocumentOut:
    return ProfessionalDocumentOut(
        id=document.id,
        kind=document.kind,
        filename=document.filename,
        uploaded_at=document.uploaded_at,
    )


def verification_dossier_out(
    dossier: VerificationDossier, *, storage: StoragePort, locale: str
) -> VerificationDossierOut:
    return VerificationDossierOut(
        professional=professional_out(
            dossier.professional, dossier.categories, locale, storage=storage
        ),
        email=dossier.email,
        documents=[
            DocumentDownloadOut(
                **document_out(item.document).model_dump(), download_url=item.download_url
            )
            for item in dossier.documents
        ],
        events=[
            VerificationEventOut(
                from_status=event.from_status,
                to_status=event.to_status,
                actor_user_id=event.actor_user_id,
                note=event.note,
                created_at=event.created_at,
            )
            for event in dossier.events
        ],
    )


def lead_pricing_out(pricing: LeadPricing, locale: str) -> LeadPricingOut:
    return LeadPricingOut(
        lead_id=pricing.lead_id,
        category=category_out(pricing.category, locale),
        suggested_price=money_out(pricing.suggested_price),
        sale_price=money_out(pricing.sale_price),
        is_custom=pricing.is_custom,
    )


def admin_lead_out(item: AdminLeadItem, *, locale: str) -> AdminLeadOut:
    """Serializa el inventario admin sin abrir campos de contacto del cliente.

    Sin fotos a proposito: el panel no las muestra y firmar cada URL de GCS es una
    llamada de red por foto.
    """
    view = item.lead
    return AdminLeadOut(
        id=view.id,
        title=view.title,
        description=view.description,
        city=view.city,
        province=view.province,
        postal_code_prefix=view.postal_code_prefix,
        category=category_out(item.category, locale),
        created_at=view.created_at,
        published_at=item.published_at,
        status=item.status.value,
        source=item.source.value,
        purchases_count=item.purchases_count,
        max_purchases=item.max_purchases,
        remaining_slots=view.remaining_slots,
        price=money_out(item.price),
    )


def admin_lead_list_out(result: AdminLeadListResult, *, locale: str) -> AdminLeadListOut:
    return AdminLeadListOut(
        items=[admin_lead_out(item, locale=locale) for item in result.items],
        total=result.total,
        limit=result.limit,
        offset=result.offset,
    )


def admin_metrics_out(metrics: AdminMetrics) -> AdminMetricsOut:
    return AdminMetricsOut(
        leads_total=metrics.leads_total,
        leads_published=metrics.leads_published,
        leads_exhausted=metrics.leads_exhausted,
        leads_disabled=metrics.leads_disabled,
        leads_organic=metrics.leads_organic,
        leads_admin=metrics.leads_admin,
        professionals_total=metrics.professionals_total,
        paid_purchases=metrics.paid_purchases,
        paid_leads=metrics.paid_leads,
        coverage_rate=metrics.coverage_rate,
        liquidity=metrics.liquidity,
        revenue_by_currency={
            currency: money_out(Money(amount, currency))
            for currency, amount in metrics.revenue_by_currency.items()
        },
        active_accounts=metrics.active_accounts,
        topup_revenue_by_currency={
            currency: money_out(Money(amount, currency))
            for currency, amount in metrics.topup_revenue_by_currency.items()
        },
    )


def admin_professional_out(item: AdminProfessionalItem, locale: str) -> AdminProfessionalOut:
    professional = item.professional
    return AdminProfessionalOut(
        id=professional.id,
        business_name=professional.business_name,
        postal_code=professional.base_postal_code.value,
        city=professional.city,
        province=professional.province,
        service_radius_km=professional.service_radius_km,
        categories=[category_out(category, locale) for category in item.categories],
        legal_name=professional.legal_name,
        verification_status=professional.verification_status,
        submitted_at=professional.submitted_at,
        account=(
            AdminAccountOut(
                status=item.account.subscription_status.value,
                is_active=item.account_active,
                balance=money_out(item.account.balance),
                debt=money_out(item.account.debt) if item.account.debt_cents else None,
                current_period_end=item.account.current_period_end,
            )
            if item.account is not None
            else None
        ),
    )


def admin_professional_list_out(
    result: AdminProfessionalListResult, locale: str
) -> AdminProfessionalListOut:
    return AdminProfessionalListOut(
        items=[admin_professional_out(item, locale) for item in result.items],
        total=result.total,
        limit=result.limit,
        offset=result.offset,
    )


def admin_purchase_out(item: AdminPurchaseItem, locale: str) -> AdminPurchaseOut:
    professional = (
        admin_professional_out(
            AdminProfessionalItem(professional=item.professional, categories=[]), locale
        )
        if item.professional is not None
        else None
    )
    lead = (
        AdminPurchaseLeadOut(
            id=item.lead.id,
            title=item.lead.title,
            city=item.lead.city,
            province=item.lead.province,
            category=category_out(item.category, locale) if item.category is not None else None,
        )
        if item.lead is not None
        else None
    )
    return AdminPurchaseOut(
        purchase=purchase_out(item.purchase),
        professional=professional,
        review_count=item.review_count,
        lead=lead,
    )


def admin_purchase_list_out(result: AdminPurchaseListResult, locale: str) -> AdminPurchaseListOut:
    return AdminPurchaseListOut(
        items=[admin_purchase_out(item, locale) for item in result.items],
        total=result.total,
        limit=result.limit,
        offset=result.offset,
    )


def admin_user_out(item: AdminUserItem, locale: str) -> AdminUserOut:
    user = item.user
    return AdminUserOut(
        id=user.id,
        email=user.email.value,
        display_name=user.display_name,
        role=user.role,
        created_at=user.created_at,
        professional=(
            admin_professional_out(
                AdminProfessionalItem(
                    professional=item.professional,
                    categories=[],
                    account=item.account,
                    account_active=item.account_active,
                ),
                locale,
            )
            if item.professional is not None
            else None
        ),
    )


def admin_user_list_out(result: AdminUserListResult, locale: str) -> AdminUserListOut:
    return AdminUserListOut(
        items=[admin_user_out(item, locale) for item in result.items],
        total=result.total,
        limit=result.limit,
        offset=result.offset,
    )


def user_role_event_out(event: UserRoleEvent) -> UserRoleEventOut:
    return UserRoleEventOut(
        from_role=event.from_role,
        to_role=event.to_role,
        actor_user_id=event.actor_user_id,
        note=event.note,
        created_at=event.created_at,
    )


def _money_by_currency(amounts: dict[str, int]) -> dict[str, MoneyOut]:
    return {currency: money_out(Money(amount, currency)) for currency, amount in amounts.items()}


def metrics_timeseries_out(series: MetricsTimeseries) -> MetricsTimeseriesOut:
    return MetricsTimeseriesOut(
        start=series.start,
        end=series.end,
        timezone=series.timezone,
        points=[
            DailyMetricsOut(
                day=point.day,
                leads_created=point.leads_created,
                paid_purchases=point.paid_purchases,
                revenue_by_currency=_money_by_currency(point.revenue_by_currency),
                topups=point.topups,
                topup_revenue_by_currency=_money_by_currency(point.topup_revenue_by_currency),
            )
            for point in series.points
        ],
    )


def purchase_review_out(review: PurchaseReview) -> PurchaseReviewOut:
    return PurchaseReviewOut(
        id=review.id, purchase_id=review.purchase_id, created_at=review.created_at
    )


def presign_out(upload: PresignedUpload) -> PresignPhotoOut:
    return PresignPhotoOut(
        storage_key=upload.storage_key,
        upload_url=upload.upload_url,
        method=upload.method,
        headers=upload.headers,
        expires_in_seconds=upload.expires_in_seconds,
    )


def user_summary(user: User) -> dict[str, object]:
    return {
        "user_id": user.id,
        "email": user.email.value,
        "role": user.role.value,
        "display_name": user.display_name,
    }


def credit_entry_out(entry: CreditEntry) -> CreditEntryOut:
    return CreditEntryOut(
        kind=entry.kind.value,
        amount=money_out(entry.amount),
        signed_amount_cents=entry.signed_cents,
        created_at=entry.created_at,
    )


def account_out(summary: AccountSummary) -> AccountOut:
    return AccountOut(
        status=summary.status.value,
        is_active=summary.is_active,
        balance=money_out(summary.balance),
        topup_amount=money_out(summary.topup_amount) if summary.topup_amount else None,
        current_period_end=summary.current_period_end,
        can_manage_billing=summary.can_manage_billing,
        entries=[credit_entry_out(entry) for entry in summary.entries],
        debt=(
            money_out(summary.debt)
            if summary.debt is not None and summary.debt.amount_cents
            else None
        ),
    )


def subscription_price_out(info: SubscriptionPriceInfo | None) -> SubscriptionPriceOut:
    if info is None:
        return SubscriptionPriceOut(amount=None, updated_at=None, configured=False)
    return SubscriptionPriceOut(
        amount=money_out(info.amount), updated_at=info.updated_at, configured=True
    )
