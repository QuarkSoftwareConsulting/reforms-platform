"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { TextField } from "@/components/ui/Field";
import { isAuthDismissal, useApiError } from "@/hooks/useApiError";
import { useAuth } from "@/hooks/useAuth";
import { path, type AppLocale } from "@/i18n/routing";

/**
 * Login y registro con Firebase.
 *
 * Tras autenticarse, redirige segun el estado del perfil: al explorador si ya
 * existe, o al onboarding de perfil si aun no lo ha creado.
 */
export function AuthForm({ mode }: { mode: "login" | "register" }) {
  const locale = useLocale() as AppLocale;
  const t = useTranslations("auth");
  const auth = useAuth();
  const router = useRouter();
  const translateError = useApiError();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const isRegister = mode === "register";

  useEffect(() => {
    if (!auth.isAuthenticated || auth.loading) return;
    // Un admin no tiene perfil profesional: sin esta rama el login lo mandaba al
    // onboarding de perfil cada vez.
    const isAdmin = auth.me?.role === "admin";
    router.replace(path(locale, isAdmin ? "admin" : auth.hasProfile ? "projects" : "profile"));
  }, [auth.isAuthenticated, auth.loading, auth.hasProfile, auth.me?.role, router, locale]);

  const run = async (action: () => Promise<void>) => {
    setError(null);
    setSubmitting(true);
    try {
      await action();
      // La redireccion la hace el efecto de arriba cuando llega el perfil.
    } catch (caught) {
      setError(isAuthDismissal(caught) ? null : translateError(caught));
      setSubmitting(false);
    }
  };

  if (!auth.configured) {
    return (
      <div className="mx-auto max-w-md">
        <Alert tone="warning">{t("notConfigured")}</Alert>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-md space-y-6">
      <header className="space-y-1 text-center">
        <h1 className="text-h1 font-bold text-ink">
          {isRegister ? t("registerTitle") : t("loginTitle")}
        </h1>
        <p className="text-secondary">
          {isRegister ? t("registerSubtitle") : t("loginSubtitle")}
        </p>
      </header>

      <Card className="space-y-5">
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void run(() =>
              isRegister
                ? auth.signUpWithEmail(email, password)
                : auth.signInWithEmail(email, password),
            );
          }}
          className="space-y-4"
        >
          <TextField
            label={t("emailLabel")}
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
            autoComplete="email"
          />
          <TextField
            label={t("passwordLabel")}
            hint={isRegister ? t("passwordHint") : undefined}
            type={showPassword ? "text" : "password"}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
            minLength={6}
            autoComplete={isRegister ? "new-password" : "current-password"}
            trailing={
              <button
                type="button"
                onClick={() => setShowPassword((visible) => !visible)}
                aria-label={showPassword ? t("hidePassword") : t("showPassword")}
                aria-pressed={showPassword}
                className="rounded-control p-2 text-muted hover:text-ink focus:outline-none focus-visible:shadow-focus"
              >
                <svg
                  aria-hidden
                  width="20"
                  height="20"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  {showPassword ? (
                    <>
                      <path d="M17.94 17.94A10.94 10.94 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
                      <path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19" />
                      <path d="M14.12 14.12a3 3 0 1 1-4.24-4.24" />
                      <path d="m1 1 22 22" />
                    </>
                  ) : (
                    <>
                      <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                      <circle cx="12" cy="12" r="3" />
                    </>
                  )}
                </svg>
              </button>
            }
          />
          {!isRegister && (
            <p className="text-right text-sm">
              <Link
                href={path(locale, "forgotPassword")}
                className="font-semibold text-brand hover:underline"
              >
                {t("forgotLink")}
              </Link>
            </p>
          )}
          <Button type="submit" size="lg" fullWidth loading={submitting}>
            {isRegister ? t("submitRegister") : t("submitLogin")}
          </Button>
        </form>

        <div className="flex items-center gap-3 text-xs uppercase text-disabled-soft">
          <span className="h-px flex-1 bg-line" />
          {t("or")}
          <span className="h-px flex-1 bg-line" />
        </div>

        <Button
          type="button"
          variant="secondary"
          fullWidth
          onClick={() => void run(() => auth.signInWithGoogle())}
        >
          {t("googleLogin")}
        </Button>

        {error && <Alert tone="error">{error}</Alert>}
      </Card>

      <p className="text-center text-sm text-secondary">
        {isRegister ? t("hasAccount") : t("noAccount")}{" "}
        <Link
          href={path(locale, isRegister ? "login" : "register")}
          className="font-semibold text-brand hover:underline"
        >
          {isRegister ? t("goLogin") : t("goRegister")}
        </Link>
      </p>
    </div>
  );
}
