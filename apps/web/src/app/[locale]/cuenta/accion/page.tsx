import { getTranslations, setRequestLocale } from "next-intl/server";
import { Suspense } from "react";

import { AccountActionHandler } from "@/components/features/AccountActionHandler";
import { Container } from "@/components/ui/Container";
import { isAppLocale, type AppLocale } from "@/i18n/routing";

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }) {
  const { locale } = await params;
  const t = await getTranslations({ locale, namespace: "accountAction" });
  // El enlace lleva un codigo de un solo uso: ni se indexa ni se manda el origen al salir.
  return { title: t("pageTitle"), robots: { index: false }, referrer: "no-referrer" as const };
}

export default async function AccountActionPage({
  params,
}: {
  params: Promise<{ locale: string }>;
}) {
  const { locale: raw } = await params;
  const locale = (isAppLocale(raw) ? raw : "es") as AppLocale;
  setRequestLocale(locale);
  return (
    <Container size="form" className="py-14">
      {/* `useSearchParams` exige Suspense o `next build` falla al prerenderizar. */}
      <Suspense fallback={null}>
        <AccountActionHandler />
      </Suspense>
    </Container>
  );
}
