/** Tokens personales de acceso al servidor MCP. Funciones puras. */

import type { AccessToken } from "@/types/api";

/** Caducidades que ofrece el formulario, en dias. El API acepta de 1 a 365. */
export const ACCESS_TOKEN_EXPIRY_DAYS = [30, 90, 180, 365] as const;
export const DEFAULT_ACCESS_TOKEN_EXPIRY_DAYS = 90;
/** Mismo limite que el backend: un nombre vacio o mas largo lo rechazaria el API. */
export const ACCESS_TOKEN_NAME_MAX = 60;

export type AccessTokenStatus = "active" | "expired" | "revoked";

/**
 * Revocado gana a caducado: es una decision del admin y dice mas que la fecha.
 * La caducidad la vuelve a comprobar el backend en cada peticion; esto es solo la etiqueta.
 */
export function accessTokenStatus(token: AccessToken, now = Date.now()): AccessTokenStatus {
  if (token.revoked_at) return "revoked";
  return new Date(token.expires_at).getTime() <= now ? "expired" : "active";
}

/** Comando para registrar el servidor en Claude Code con el token en la cabecera. */
export function claudeMcpAddCommand(url: string, secret: string): string {
  return `claude mcp add --transport http reforma-hub ${url} --header "Authorization: Bearer ${secret}"`;
}
