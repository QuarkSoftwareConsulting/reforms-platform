"use client";

import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { TextField } from "@/components/ui/Field";
import { useApiError } from "@/hooks/useApiError";
import { path, type AppLocale } from "@/i18n/routing";
import { authService } from "@/services/auth.service";

/** Pide el correo para elegir una contrasena nueva. */
export function ForgotPasswordForm() {
  const locale = useLocale() as AppLocale;
  const t = useTranslations("auth.forgot");
  const translateError = useApiError();

  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [sent, setSent] = useState(false);

  const submit = async () => {
    setError(null);
    setSubmitting(true);
    try {
      await authService.requestPasswordReset(email.trim(), locale);
      setSent(true);
    } catch (caught) {
      setError(translateError(caught));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="mx-auto max-w-md space-y-6">
      <header className="space-y-1 text-center">
        <h1 className="text-h1 font-bold text-ink">{t("title")}</h1>
        <p className="text-secondary">{t("subtitle")}</p>
      </header>

      <Card className="space-y-5">
        {sent ? (
          <Alert tone="success" title={t("sentTitle")}>
            {t("sentBody")}
          </Alert>
        ) : (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void submit();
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
            <Button type="submit" size="lg" fullWidth loading={submitting}>
              {t("submit")}
            </Button>
            {error && <Alert tone="error">{error}</Alert>}
          </form>
        )}
      </Card>

      <p className="text-center text-sm text-secondary">
        <Link href={path(locale, "login")} className="font-semibold text-brand hover:underline">
          {t("backToLogin")}
        </Link>
      </p>
    </div>
  );
}
