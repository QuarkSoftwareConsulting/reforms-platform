"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { TextField } from "@/components/ui/Field";
import { PasswordToggle } from "@/components/ui/PasswordToggle";
import { useApiError } from "@/hooks/useApiError";
import { useAuth } from "@/hooks/useAuth";
import { path, type AppLocale } from "@/i18n/routing";

type Phase =
  | { name: "checking" }
  | { name: "invalid" }
  | { name: "form"; email: string }
  | { name: "done" };

/**
 * Destino de los enlaces de los correos de cuenta (`?mode=...&oobCode=...`).
 *
 * El codigo es de un solo uso y lo canjea el SDK de Firebase en el navegador; esta
 * pagina nunca lo envia a nuestro API ni lo guarda.
 */
export function AccountActionHandler() {
  const locale = useLocale() as AppLocale;
  const t = useTranslations("accountAction");
  const params = useSearchParams();
  const auth = useAuth();
  const translateError = useApiError();

  const mode = params.get("mode");
  const code = params.get("oobCode");
  const known = (mode === "resetPassword" || mode === "verifyEmail") && Boolean(code);

  const [phase, setPhase] = useState<Phase>(known ? { name: "checking" } : { name: "invalid" });
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [mismatch, setMismatch] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // El codigo se gasta al canjearlo: en desarrollo React monta el efecto dos veces y la
  // segunda llamada fallaria con "enlace ya usado".
  const started = useRef(false);

  useEffect(() => {
    if (!known || !code || started.current) return;
    started.current = true;
    if (mode === "resetPassword") {
      auth
        .checkPasswordResetCode(code)
        .then((email) => setPhase({ name: "form", email }))
        .catch(() => setPhase({ name: "invalid" }));
    } else {
      auth
        .confirmEmail(code)
        .then(() => setPhase({ name: "done" }))
        .catch(() => setPhase({ name: "invalid" }));
    }
  }, [known, mode, code, auth]);

  const submit = async () => {
    if (!code) return;
    // Con el ojo cerrado no se ve lo que se escribe: la repeticion evita fijar una
    // contrasena con una errata que luego nadie sabe.
    if (password !== confirmation) {
      setMismatch(true);
      return;
    }
    setError(null);
    setSubmitting(true);
    try {
      await auth.resetPassword(code, password);
      setPhase({ name: "done" });
    } catch (caught) {
      setError(translateError(caught));
    } finally {
      setSubmitting(false);
    }
  };

  const isReset = mode === "resetPassword";
  const loginLink = (
    <Link href={path(locale, "login")} className="font-semibold text-brand hover:underline">
      {t("goLogin")}
    </Link>
  );

  return (
    <div className="mx-auto max-w-md space-y-6">
      <Card className="space-y-5">
        {phase.name === "checking" && (
          <p role="status" className="text-center text-secondary">
            {t("checking")}
          </p>
        )}

        {phase.name === "invalid" && (
          <div className="space-y-4">
            <h1 className="text-h2 font-bold text-ink">{t("invalidTitle")}</h1>
            <p className="text-secondary">{isReset ? t("invalidResetBody") : t("invalidBody")}</p>
            {isReset ? (
              <Link
                href={path(locale, "forgotPassword")}
                className="font-semibold text-brand hover:underline"
              >
                {t("requestAnother")}
              </Link>
            ) : (
              loginLink
            )}
          </div>
        )}

        {phase.name === "form" && (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void submit();
            }}
            className="space-y-4"
          >
            <header className="space-y-1">
              <h1 className="text-h2 font-bold text-ink">{t("resetTitle")}</h1>
              <p className="text-secondary">{t("resetSubtitle", { email: phase.email })}</p>
            </header>
            <TextField
              label={t("newPasswordLabel")}
              hint={t("passwordHint")}
              type={showPassword ? "text" : "password"}
              value={password}
              onChange={(event) => {
                setPassword(event.target.value);
                setMismatch(false);
              }}
              required
              minLength={6}
              autoComplete="new-password"
              trailing={
                <PasswordToggle
                  visible={showPassword}
                  onToggle={() => setShowPassword((visible) => !visible)}
                  showLabel={t("showPassword")}
                  hideLabel={t("hidePassword")}
                />
              }
            />
            <TextField
              label={t("confirmPasswordLabel")}
              type={showPassword ? "text" : "password"}
              value={confirmation}
              onChange={(event) => {
                setConfirmation(event.target.value);
                setMismatch(false);
              }}
              required
              minLength={6}
              autoComplete="new-password"
              error={mismatch ? t("passwordMismatch") : undefined}
            />
            <Button type="submit" size="lg" fullWidth loading={submitting}>
              {t("resetSubmit")}
            </Button>
            {error && <Alert tone="error">{error}</Alert>}
          </form>
        )}

        {phase.name === "done" && (
          <div className="space-y-4">
            <h1 className="text-h2 font-bold text-ink">
              {isReset ? t("resetDoneTitle") : t("verifiedTitle")}
            </h1>
            <p className="text-secondary">{isReset ? t("resetDoneBody") : t("verifiedBody")}</p>
            {loginLink}
          </div>
        )}
      </Card>
    </div>
  );
}
