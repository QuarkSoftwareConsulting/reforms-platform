"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";

import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { useApiError } from "@/hooks/useApiError";
import { path, type AppLocale } from "@/i18n/routing";
import { ApiError } from "@/services/api";
import { notificationsService } from "@/services/notifications.service";

type Phase = "ask" | "done" | "failed";

/**
 * Destino del enlace de baja del resumen diario (`?token=...`).
 *
 * Funciona sin iniciar sesion. Pide una confirmacion en vez de dar de baja al abrir la
 * pagina: asi un escaner de enlaces del correo no puede desactivar el aviso de nadie.
 */
export function DigestUnsubscribe() {
  const locale = useLocale() as AppLocale;
  const t = useTranslations("digestUnsubscribe");
  const translateError = useApiError();
  const token = useSearchParams().get("token");

  const [phase, setPhase] = useState<Phase>(token ? "ask" : "failed");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const confirm = async () => {
    if (!token) return;
    setSubmitting(true);
    setError(null);
    try {
      await notificationsService.unsubscribeDailyDigest(token);
      setPhase("done");
    } catch (caught) {
      setError(translateError(caught));
      // Solo un token rechazado por el servidor invalida el enlace. Un fallo pasajero (sin
      // red, servidor caido) deja la pagina como estaba para poder reintentar.
      if (caught instanceof ApiError && caught.code === "INVALID_UNSUBSCRIBE_TOKEN") {
        setPhase("failed");
      }
    } finally {
      setSubmitting(false);
    }
  };

  if (phase === "done") {
    return (
      <Card className="space-y-4 text-center">
        <h1 className="text-h1 font-bold text-ink">{t("doneTitle")}</h1>
        <p className="text-secondary">{t("doneBody")}</p>
        <Link href={path(locale, "profile")} className="font-semibold text-brand hover:underline">
          {t("goProfile")}
        </Link>
      </Card>
    );
  }

  if (phase === "failed") {
    return (
      <Card className="space-y-4 text-center">
        <h1 className="text-h1 font-bold text-ink">{t("invalidTitle")}</h1>
        <p className="text-secondary">{t("invalidBody")}</p>
        {error && <Alert tone="error">{error}</Alert>}
        <Link href={path(locale, "profile")} className="font-semibold text-brand hover:underline">
          {t("goProfile")}
        </Link>
      </Card>
    );
  }

  return (
    <Card className="space-y-4 text-center">
      <h1 className="text-h1 font-bold text-ink">{t("title")}</h1>
      <p className="text-secondary">{t("body")}</p>
      {error && <Alert tone="error">{error}</Alert>}
      <Button size="lg" loading={submitting} onClick={() => void confirm()}>
        {t("confirm")}
      </Button>
    </Card>
  );
}
