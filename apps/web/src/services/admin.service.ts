/** Cliente HTTP del backoffice. */

import type { VerificationStatus } from "@/helpers/professionalOptions";
import { request } from "@/services/api";
import type {
  AccessToken,
  AccessTokenList,
  AdminAccount,
  AdminCatalogCategory,
  AdminCatalogService,
  AdminLeadList,
  AdminMetrics,
  AdminProfessionalList,
  AdminPurchase,
  AdminPurchaseList,
  AdminUser,
  AdminUserList,
  CreatedAccessToken,
  CreatedLead,
  Locale,
  MetricsTimeseries,
  PresignedUpload,
  Professional,
  PurchaseStatus,
  Rejection,
  SubscriptionPrice,
  UserRole,
  UserRoleEvent,
  VerificationDossier,
} from "@/types/api";

export interface AdminLeadFilters {
  categoryId?: string;
  status?: "published" | "exhausted" | "disabled";
  source?: "organic" | "admin";
}

export interface AdminLeadPayload {
  category_id: string;
  title: string;
  description: string;
  postal_code: string;
  client_name: string;
  client_phone: string;
  client_email: string | null;
  photo_keys: string[];
  consent: {
    policy_version: string;
    accepted_at: string;
    channel: string;
    campaign_reference: string | null;
  };
}

export interface Page {
  limit: number;
  offset: number;
}

export interface AdminUserFilters extends Page {
  query?: string;
  role?: UserRole;
  verificationStatus?: VerificationStatus;
}

export interface CatalogNames {
  name_es: string;
  name_en: string;
}

export interface NewCategoryPayload extends CatalogNames {
  suggested_price_cents: number;
}

export interface CategoryPayload extends NewCategoryPayload {
  sort_order: number;
  active: boolean;
}

export interface ServicePayload extends CatalogNames {
  sort_order: number;
  active: boolean;
  featured: boolean;
  image_key: string | null;
  landing_name_es: string | null;
  landing_name_en: string | null;
}

export interface AdminPurchaseFilters extends Page {
  status?: PurchaseStatus;
  /** `YYYY-MM-DD` en hora de Madrid, incluido. */
  from?: string;
  /** `YYYY-MM-DD` en hora de Madrid, incluido. */
  to?: string;
}

function query(entries: Record<string, string | number | undefined>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(entries)) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  return params.toString();
}

function paramsFor(filters: AdminLeadFilters): string {
  const params = new URLSearchParams();
  if (filters.categoryId) params.set("category_id", filters.categoryId);
  if (filters.status) params.set("status", filters.status);
  if (filters.source) params.set("source", filters.source);
  return params.toString();
}

export const adminService = {
  metrics(locale: Locale): Promise<AdminMetrics> {
    return request<AdminMetrics>("/admin/metrics", { locale });
  },

  /** Todas las categorias, tambien lo desactivado, con su numero de servicios. */
  catalog(locale: Locale): Promise<AdminCatalogCategory[]> {
    return request<AdminCatalogCategory[]>("/admin/catalog", { locale });
  },

  /** Servicios de una categoria (con foto firmada): se piden al desplegarla. */
  categoryServices(categoryId: string, locale: Locale): Promise<AdminCatalogService[]> {
    return request<AdminCatalogService[]>(`/admin/categories/${categoryId}/services`, { locale });
  },

  createCategory(payload: NewCategoryPayload, locale: Locale): Promise<AdminCatalogCategory> {
    return request<AdminCatalogCategory>("/admin/categories", {
      method: "POST",
      body: payload,
      locale,
    });
  },

  updateCategory(
    categoryId: string,
    payload: CategoryPayload,
    locale: Locale,
  ): Promise<AdminCatalogCategory> {
    return request<AdminCatalogCategory>(`/admin/categories/${categoryId}`, {
      method: "PUT",
      body: payload,
      locale,
    });
  },

  /** 409 CATALOG_ITEM_IN_USE si algo la usa: entonces se desactiva. */
  deleteCategory(categoryId: string, locale: Locale): Promise<void> {
    return request<void>(`/admin/categories/${categoryId}`, { method: "DELETE", locale });
  },

  createService(
    categoryId: string,
    payload: CatalogNames,
    locale: Locale,
  ): Promise<AdminCatalogCategory> {
    return request<AdminCatalogCategory>(`/admin/categories/${categoryId}/services`, {
      method: "POST",
      body: payload,
      locale,
    });
  },

  updateService(
    categoryId: string,
    serviceId: string,
    payload: ServicePayload,
    locale: Locale,
  ): Promise<AdminCatalogCategory> {
    return request<AdminCatalogCategory>(`/admin/categories/${categoryId}/services/${serviceId}`, {
      method: "PUT",
      body: payload,
      locale,
    });
  },

  /** URL firmada para subir la foto de la tarjeta de un servicio al bucket publico. */
  requestServiceImageUpload(
    categoryId: string,
    serviceId: string,
    file: File,
    locale: Locale,
  ): Promise<PresignedUpload> {
    return request<PresignedUpload>(
      `/admin/categories/${categoryId}/services/${serviceId}/image-upload`,
      {
        method: "POST",
        body: { filename: file.name, content_type: file.type, size_bytes: file.size },
        locale,
      },
    );
  },

  deleteService(categoryId: string, serviceId: string, locale: Locale): Promise<void> {
    return request<void>(`/admin/categories/${categoryId}/services/${serviceId}`, {
      method: "DELETE",
      locale,
    });
  },

  subscriptionPrice(locale: Locale): Promise<SubscriptionPrice> {
    return request<SubscriptionPrice>("/admin/subscription-price", { locale });
  },

  /** Crea un precio nuevo en Stripe: solo afecta a las suscripciones nuevas. */
  setSubscriptionPrice(amountCents: number, locale: Locale): Promise<SubscriptionPrice> {
    return request<SubscriptionPrice>("/admin/subscription-price", {
      method: "PUT",
      body: { amount_cents: amountCents },
      locale,
    });
  },

  leads(filters: AdminLeadFilters, locale: Locale): Promise<AdminLeadList> {
    const params = paramsFor(filters);
    return request<AdminLeadList>(`/admin/leads${params ? `?${params}` : ""}`, { locale });
  },

  createLead(payload: AdminLeadPayload, locale: Locale): Promise<CreatedLead> {
    return request<CreatedLead>("/admin/leads", { method: "POST", body: payload, locale });
  },

  disableLead(leadId: string, locale: Locale): Promise<{ id: string; status: string }> {
    return request<{ id: string; status: string }>(`/admin/leads/${leadId}/disable`, {
      method: "POST",
      locale,
    });
  },

  republishLead(leadId: string, locale: Locale): Promise<{ id: string; status: string }> {
    return request<{ id: string; status: string }>(`/admin/leads/${leadId}/republish`, {
      method: "POST",
      locale,
    });
  },

  setLeadPrice(leadId: string, amountCents: number | null, locale: Locale): Promise<void> {
    return request<void>(`/admin/leads/${leadId}/price`, {
      method: "PUT",
      body: { amount_cents: amountCents },
      locale,
    });
  },

  purchases(leadId: string, locale: Locale): Promise<AdminPurchase[]> {
    return request<AdminPurchase[]>(`/admin/leads/${leadId}/purchases`, { locale });
  },

  professionals(
    query: string,
    locale: Locale,
    verificationStatus?: VerificationStatus,
  ): Promise<AdminProfessionalList> {
    const params = new URLSearchParams();
    if (query.trim()) params.set("query", query.trim());
    if (verificationStatus) params.set("verification_status", verificationStatus);
    return request<AdminProfessionalList>(`/admin/professionals?${params.toString()}`, { locale });
  },

  /** Expediente de validacion. Las URLs de los documentos caducan en minutos. */
  verificationDossier(professionalId: string, locale: Locale): Promise<VerificationDossier> {
    return request<VerificationDossier>(`/admin/professionals/${professionalId}/verification`, {
      locale,
    });
  },

  approveProfessional(professionalId: string, locale: Locale): Promise<Professional> {
    return request<Professional>(`/admin/professionals/${professionalId}/approve`, {
      method: "POST",
      locale,
    });
  },

  /** Reembolsa el primer cobro y cancela la recarga. 503 si la pasarela falla. */
  rejectProfessional(professionalId: string, reason: string, locale: Locale): Promise<Rejection> {
    return request<Rejection>(`/admin/professionals/${professionalId}/reject`, {
      method: "POST",
      body: { reason },
      locale,
    });
  },

  /** Abona (centimos positivos) o carga (negativos) saldo. Un abono salda antes la deuda. */
  adjustCredit(
    professionalId: string,
    amountCents: number,
    note: string,
    locale: Locale,
  ): Promise<AdminAccount> {
    return request<AdminAccount>(`/admin/professionals/${professionalId}/credit-adjustments`, {
      method: "POST",
      body: { amount_cents: amountCents, note },
      locale,
    });
  },

  reviewPurchase(purchaseId: string, note: string, locale: Locale): Promise<void> {
    return request<void>(`/admin/purchases/${purchaseId}/reviews`, {
      method: "POST",
      body: { note },
      locale,
    });
  },

  /** Directorio de usuarios: rol y, si lo tienen, resumen del perfil profesional. */
  users(filters: AdminUserFilters, locale: Locale): Promise<AdminUserList> {
    const params = query({
      query: filters.query?.trim(),
      role: filters.role,
      verification_status: filters.verificationStatus,
      limit: filters.limit,
      offset: filters.offset,
    });
    return request<AdminUserList>(`/admin/users?${params}`, { locale });
  },

  /** Surte efecto en la siguiente peticion del usuario: el rol vive en la BD. */
  setUserRole(userId: string, role: UserRole, note: string | null, locale: Locale): Promise<AdminUser> {
    return request<AdminUser>(`/admin/users/${userId}/role`, {
      method: "PUT",
      body: { role, note },
      locale,
    });
  },

  userRoleEvents(userId: string, locale: Locale): Promise<UserRoleEvent[]> {
    return request<UserRoleEvent[]>(`/admin/users/${userId}/role-events`, { locale });
  },

  /** Todas las compras, lo mas reciente primero. Sin PII del cliente. */
  allPurchases(filters: AdminPurchaseFilters, locale: Locale): Promise<AdminPurchaseList> {
    const params = query({
      status: filters.status,
      from: filters.from,
      to: filters.to,
      limit: filters.limit,
      offset: filters.offset,
    });
    return request<AdminPurchaseList>(`/admin/purchases?${params}`, { locale });
  },

  /** Un punto por dia, ambos extremos incluidos (`YYYY-MM-DD`). */
  metricsTimeseries(from: string, to: string, locale: Locale): Promise<MetricsTimeseries> {
    return request<MetricsTimeseries>(`/admin/metrics/timeseries?${query({ from, to })}`, {
      locale,
    });
  },

  /** Tokens personales del admin que llama (solo los suyos), lo mas reciente primero. */
  accessTokens(locale: Locale): Promise<AccessToken[]> {
    return request<AccessTokenList>("/admin/access-tokens", { locale }).then((list) => list.items);
  },

  /** El secreto solo viene en esta respuesta: el API guarda su hash, no el valor. */
  createAccessToken(
    name: string,
    expiresInDays: number,
    locale: Locale,
  ): Promise<CreatedAccessToken> {
    return request<CreatedAccessToken>("/admin/access-tokens", {
      method: "POST",
      body: { name, expires_in_days: expiresInDays },
      locale,
    });
  },

  /** Idempotente: revocar uno ya revocado no falla. */
  revokeAccessToken(tokenId: string, locale: Locale): Promise<void> {
    return request<void>(`/admin/access-tokens/${tokenId}`, { method: "DELETE", locale });
  },
};
