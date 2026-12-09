/** Correos de cuenta: restablecer contrasena y verificar email (plantillas de la marca). */

import { request } from "@/services/api";
import type { Locale } from "@/types/api";

export const authService = {
  /**
   * Pide el correo para elegir una contrasena nueva. Responde igual exista o no la cuenta:
   * la pagina no debe decir "ese email no esta registrado".
   */
  requestPasswordReset(email: string, locale: Locale): Promise<void> {
    return request<void>("/auth/password-reset", {
      method: "POST",
      body: { email, locale },
      anonymous: true,
    });
  },

  /** Reenvia el correo de verificacion a la direccion de la sesion (la del token, no una del cuerpo). */
  sendEmailVerification(locale: Locale): Promise<void> {
    return request<void>("/auth/email-verification", { method: "POST", body: { locale } });
  },
};
