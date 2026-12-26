/** Avisos por correo: la baja del resumen diario con el token firmado del enlace. */

import { request } from "@/services/api";

export const notificationsService = {
  /**
   * POST, nunca GET: los escaneres de enlaces de los correos abren los GET y darian de
   * baja a todo el mundo. Sin sesion: el token firmado es lo unico que identifica.
   */
  unsubscribeDailyDigest(token: string): Promise<void> {
    return request<void>(
      `/notifications/daily-digest/unsubscribe?token=${encodeURIComponent(token)}`,
      { method: "POST", anonymous: true },
    );
  },
};
