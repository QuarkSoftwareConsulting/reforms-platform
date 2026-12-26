/** Configuracion de rutas i18n. */

export const locales = ["es", "en"] as const;
export type AppLocale = (typeof locales)[number];

export const defaultLocale: AppLocale = "es";

export function isAppLocale(value: string): value is AppLocale {
  return (locales as readonly string[]).includes(value);
}

/**
 * Segmentos de URL por idioma.
 *
 * Las rutas en espanol se mantienen en espanol tambien en la version inglesa
 * ("/en/proyectos") para no partir los enlaces ya indexados; traducirlas es un
 * cambio aislado a este mapa cuando el SEO en ingles lo justifique.
 */
export const routes = {
  home: "",
  publish: "/publicar",
  availableJobs: "/trabajos",
  guaranteesPolicy: "/politica-de-garantias-y-devoluciones",
  // El resumen diario enlaza aqui; el backend lo repite en `WEB_LEADS_PATH`.
  projects: "/proyectos",
  myContacts: "/mis-contactos",
  // El resumen diario enlaza aqui; el backend lo repite en `WEB_PROFILE_PATH`.
  profile: "/perfil",
  subscription: "/suscripcion",
  login: "/login",
  register: "/registro",
  forgotPassword: "/recuperar-contrasena",
  // Destino de los enlaces de los correos de cuenta: el backend lo repite en `ACTION_PATH`.
  accountAction: "/cuenta/accion",
  // Destino del enlace de baja del resumen diario; el backend lo repite en `WEB_UNSUBSCRIBE_PATH`.
  unsubscribeDigest: "/baja-resumen",
  admin: "/admin",
} as const;

export function path(locale: AppLocale, route: keyof typeof routes, suffix = ""): string {
  return `/${locale}${routes[route]}${suffix}`;
}
