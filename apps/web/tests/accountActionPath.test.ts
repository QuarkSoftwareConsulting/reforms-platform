/**
 * Contrato entre el backend y el frontend: la ruta a la que apuntan los enlaces de los
 * correos de cuenta.
 *
 * El backend la escribe en el enlace (`ACTION_PATH`) y la web la sirve (`routes.accountAction`).
 * Si una cambia y la otra no, cada enlace de "restablecer contrasena" lleva a un 404, y
 * nada lo detecta hasta que un usuario lo pulsa.
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { routes } from "@/i18n/routing";

// `pnpm test` corre desde `apps/web`; bajo jsdom `import.meta.url` no es una URL de archivo.
const BACKEND_USE_CASE = resolve(
  process.cwd(),
  "../api/app/application/use_cases/auth_emails.py",
);

describe("account action link contract", () => {
  it("points the emails to the page the web serves", () => {
    const source = readFileSync(BACKEND_USE_CASE, "utf-8");
    const match = /^ACTION_PATH\s*=\s*"([^"]+)"/m.exec(source);

    expect(match, "no se encontro ACTION_PATH en auth_emails.py").not.toBeNull();
    expect(match?.[1]).toBe(routes.accountAction);
  });
});
