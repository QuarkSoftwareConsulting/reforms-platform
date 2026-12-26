/**
 * DTOs del API. Reflejan los schemas Pydantic de `apps/api`.
 *
 * Nota importante sobre `LeadPublic`: no tiene campos para el nombre completo, el
 * telefono ni el email del cliente (solo el nombre de pila). Esa ausencia es
 * intencionada — el explorador no puede mostrar lo que su tipo no contiene.
 */

import type { ProjectSchedule, PropertyType } from "@/helpers/leadOptions";
import type {
  DocumentKind,
  ProfessionalType,
  VerificationStatus,
} from "@/helpers/professionalOptions";

export type Locale = "es" | "en";

export interface Money {
  amount_cents: number;
  currency: string;
  formatted: string;
}

export interface Category {
  id: string;
  slug: string;
  name: string;
  /** Precio de referencia del oficio. El de un lead concreto viene en `LeadPublic.price`. */
  suggested_lead_price: Money;
}

/** Servicio concreto dentro de una categoria (segundo nivel del catalogo). */
export interface Service {
  id: string;
  slug: string;
  name: string;
  /** Tarjeta en la landing; su foto en `leadsService.serviceImageUrl(id)`. */
  featured: boolean;
  /** Nombre de la tarjeta: el corto que fijo el admin o, si no hay, `name`. */
  landing_name: string;
}

/** Servicio tal como lo edita el admin: los dos idiomas y si se ofrece. */
export interface AdminCatalogService {
  id: string;
  /** Sale del nombre al crearlo y no cambia al renombrar. */
  slug: string;
  name_es: string;
  name_en: string;
  sort_order: number;
  active: boolean;
  /** Tarjeta en la landing. Exige foto (`image_key`). */
  featured: boolean;
  image_key: string | null;
  /** Nombre corto de la tarjeta de la landing; `null` usa el nombre del servicio. */
  landing_name_es: string | null;
  landing_name_en: string | null;
  /** Vista previa en el panel. Con GCS caduca en minutos: no se guarda. */
  image_url: string | null;
}

/**
 * Categoria tal como la edita el admin. El listado trae solo `services_count`; los servicios
 * (tambien los desactivados) se piden al desplegarla y hasta entonces `services` es `null`.
 */
export interface AdminCatalogCategory {
  id: string;
  /** Sale del nombre al crearla y no cambia al renombrar: lo usan las URL. */
  slug: string;
  name_es: string;
  name_en: string;
  suggested_lead_price: Money;
  sort_order: number;
  active: boolean;
  services_count: number;
  services: AdminCatalogService[] | null;
}

/** Categoria del catalogo con los servicios que hoy se ofrecen en el formulario. */
export interface CatalogCategory extends Category {
  services: Service[];
}

/** Desglose de un precio con IVA incluido. */
export interface VatBreakdown {
  net: Money;
  vat: Money;
  rate_percent: number;
}

export interface LeadPublic {
  id: string;
  title: string;
  description: string;
  city: string;
  province: string;
  postal_code_prefix: string;
  /** CP completo; `null` si el consentimiento del cliente no cubre mostrarlo. */
  postal_code: string | null;
  /** Nombre de pila; `null` si el consentimiento del cliente no cubre mostrarlo. */
  client_first_name: string | null;
  category: Category;
  /** Servicios de la categoria que eligio el cliente (puede estar vacio). */
  services: Service[];
  /** `null` en solicitudes anteriores al formulario de la Etapa 1. */
  property_type: PropertyType | null;
  schedule: ProjectSchedule | null;
  photo_urls: string[];
  created_at: string;
  remaining_slots: number;
  /** Profesionales que ya compraron el contacto. */
  purchases_count: number;
  max_purchases: number;
  /** Agotado: se muestra como "Cerrado" y no admite compras. */
  is_closed: boolean;
  distance_km: number | null;
  masked_phone: string;
  masked_email: string | null;
  already_purchased: boolean;
  /** Con IVA incluido. */
  price: Money;
  price_breakdown: VatBreakdown;
}

export interface GuestLeadList {
  items: {
    id: string;
    category_name: string;
    service_names: string[];
    city: string;
    price: Money;
  }[];
  total: number;
  limit: number;
  offset: number;
}

export interface LeadList {
  items: LeadPublic[];
  total: number;
  limit: number;
  offset: number;
}

/** Datos de contacto del cliente. Solo llega relleno tras una compra pagada. */
export interface ClientContact {
  name: string;
  phone: string;
  email: string | null;
}

export type PurchaseStatus = "reserved" | "paid" | "expired" | "failed" | "refunded";

export interface Purchase {
  id: string;
  status: PurchaseStatus;
  amount: Money;
  /** Parte pagada con el saldo de la recarga; el resto se cobro en la pasarela. */
  credit_applied?: Money | null;
  created_at: string;
  paid_at: string | null;
  reserved_until: string | null;
}

export interface LeadDetail {
  lead: LeadPublic;
  is_unlocked: boolean;
  contact: ClientContact | null;
  purchase: Purchase | null;
}

export interface CreatedLead {
  id: string;
  status: string;
  city: string;
  province: string;
  created_at: string;
}

/**
 * Resultado de iniciar una compra. Si `paid_with_credit`, el saldo cubrio todo:
 * no hay checkout y el contacto ya esta desbloqueado.
 */
export interface StartPurchase {
  purchase_id: string;
  checkout_url: string | null;
  amount: Money;
  credit_applied: Money;
  amount_due: Money;
  paid_with_credit: boolean;
  expires_at: string | null;
}

export type SubscriptionStatus = "none" | "pending" | "active" | "past_due" | "canceled";

export type CreditEntryKind =
  | "topup"
  | "spend"
  | "spend_reversal"
  | "adjustment_credit"
  | "adjustment_debit"
  | "verification_refund"
  | "chargeback"
  | "chargeback_reversal";

export interface CreditEntry {
  kind: CreditEntryKind;
  amount: Money;
  signed_amount_cents: number;
  created_at: string;
}

/** Recarga mensual y saldo. `is_active` es lo que decide si se puede comprar. */
export interface Account {
  status: SubscriptionStatus;
  is_active: boolean;
  balance: Money;
  /** `null` si el admin aun no fijo la mensualidad: nadie se puede suscribir. */
  topup_amount: Money | null;
  current_period_end: string | null;
  can_manage_billing: boolean;
  entries: CreditEntry[];
  /** Recarga devuelta por el banco ya gastada: con deuda no se compra aunque `is_active`. */
  debt?: Money | null;
}

export interface PurchasedLead {
  lead_id: string;
  title: string;
  city: string;
  province: string;
  category: Category;
  purchase: Purchase;
  is_unlocked: boolean;
  contact: ClientContact | null;
}

export interface Media {
  key: string;
  url: string;
}

/** Documento de alta. Sin URL: solo el admin lo descarga, con firma. */
export interface ProfessionalDocument {
  id: string;
  kind: DocumentKind;
  filename: string;
  uploaded_at: string;
}

export interface Verification {
  status: VerificationStatus;
  submitted_at: string | null;
  reviewed_at: string | null;
  rejection_reason: string | null;
  /** Lo que falta para enviar el alta a revision (claves estables). */
  missing: string[];
}

export interface Professional {
  id: string;
  business_name: string;
  phone: string;
  postal_code: string;
  city: string | null;
  province: string | null;
  service_radius_km: number;
  categories: Category[];
  services: Service[];
  professional_type: ProfessionalType | null;
  legal_name: string | null;
  tax_id: string | null;
  address: string | null;
  profile_photo: Media | null;
  logo: Media | null;
  work_photos: Media[];
  documents: ProfessionalDocument[];
  verification: Verification;
  /** Resumen diario de solicitudes nuevas por email. */
  daily_digest_enabled: boolean;
}

export interface Me {
  user_id: string;
  email: string;
  role: "professional" | "admin";
  display_name: string | null;
  professional: Professional | null;
  /** Solo presente cuando ya existe perfil profesional. */
  account: Account | null;
}

export interface PostalCodeInfo {
  code: string;
  city: string;
  province: string;
  latitude: number;
  longitude: number;
}

export interface PresignedUpload {
  storage_key: string;
  upload_url: string;
  method: string;
  headers: Record<string, string>;
  expires_in_seconds: number;
}

export interface ApiErrorBody {
  code: string;
  message: string;
  details?: Record<string, unknown> | null;
}

export interface AdminLead {
  id: string;
  title: string;
  description: string;
  city: string;
  province: string;
  postal_code_prefix: string;
  category: Category;
  created_at: string;
  /** `null` si nunca se publico. */
  published_at: string | null;
  status: "published" | "exhausted" | "disabled";
  source: "organic" | "admin";
  purchases_count: number;
  max_purchases: number;
  remaining_slots: number;
  price: Money;
}

export interface AdminLeadList {
  items: AdminLead[];
  total: number;
  limit: number;
  offset: number;
}

export interface AdminMetrics {
  leads_total: number;
  leads_published: number;
  leads_exhausted: number;
  leads_disabled: number;
  leads_organic: number;
  leads_admin: number;
  professionals_total: number;
  paid_purchases: number;
  paid_leads: number;
  coverage_rate: number;
  liquidity: number;
  revenue_by_currency: Record<string, Money>;
  active_accounts: number;
  topup_revenue_by_currency: Record<string, Money>;
}

export interface AdminProfessional {
  id: string;
  business_name: string;
  postal_code: string;
  city: string | null;
  province: string | null;
  service_radius_km: number;
  categories: Category[];
  account: AdminAccount | null;
  legal_name: string | null;
  verification_status: VerificationStatus;
  submitted_at: string | null;
}

export interface DocumentDownload extends ProfessionalDocument {
  /** Firmada; caduca en minutos. */
  download_url: string;
}

export interface VerificationEvent {
  from_status: VerificationStatus;
  to_status: VerificationStatus;
  actor_user_id: string | null;
  note: string | null;
  created_at: string;
}

export interface VerificationDossier {
  professional: Professional;
  email: string | null;
  documents: DocumentDownload[];
  events: VerificationEvent[];
}

export interface Rejection {
  professional: Professional;
  refunded: Money | null;
  subscription_canceled: boolean;
}

export interface SubscriptionPrice {
  amount: Money | null;
  updated_at: string | null;
  /** False si el admin aun no la fijo: nadie puede suscribirse ni comprar. */
  configured: boolean;
}

export interface AdminAccount {
  status: SubscriptionStatus;
  is_active: boolean;
  balance: Money;
  debt?: Money | null;
  current_period_end: string | null;
}

export interface AdminProfessionalList {
  items: AdminProfessional[];
  total: number;
  limit: number;
  offset: number;
}

/** Lo justo para saber que se vendio: nunca datos de contacto del cliente. */
export interface AdminPurchaseLead {
  id: string;
  title: string;
  city: string | null;
  province: string | null;
  category: Category | null;
}

export interface AdminPurchase {
  purchase: Purchase;
  professional: AdminProfessional | null;
  review_count: number;
  /** Solo en el listado global de compras. */
  lead?: AdminPurchaseLead | null;
}

export interface AdminPurchaseList {
  items: AdminPurchase[];
  total: number;
  limit: number;
  offset: number;
}

/** El cliente no tiene cuenta: publica como invitado. Solo hay estos dos roles. */
export type UserRole = Me["role"];

export interface AdminUser {
  id: string;
  email: string;
  display_name: string | null;
  role: UserRole;
  created_at: string;
  /** Resumen del perfil profesional, si lo tiene. */
  professional: AdminProfessional | null;
}

export interface AdminUserList {
  items: AdminUser[];
  total: number;
  limit: number;
  offset: number;
}

export interface UserRoleEvent {
  from_role: UserRole;
  to_role: UserRole;
  actor_user_id: string | null;
  note: string | null;
  created_at: string;
}

export interface DailyMetrics {
  /** `YYYY-MM-DD`, en la zona horaria del negocio. */
  day: string;
  leads_created: number;
  paid_purchases: number;
  revenue_by_currency: Record<string, Money>;
  topups: number;
  topup_revenue_by_currency: Record<string, Money>;
}

export interface MetricsTimeseries {
  start: string;
  end: string;
  timezone: string;
  points: DailyMetrics[];
}

/** Token personal de un admin para conectar un asistente IA al servidor MCP. */
export interface AccessToken {
  id: string;
  name: string;
  /** Primeros caracteres del secreto ("rh_pat_ab12"): para reconocerlo, no para usarlo. */
  prefix: string;
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}

export interface AccessTokenList {
  items: AccessToken[];
}

/** Respuesta de crear un token: el secreto solo viaja aqui, una vez. */
export interface CreatedAccessToken {
  token: AccessToken;
  secret: string;
}
