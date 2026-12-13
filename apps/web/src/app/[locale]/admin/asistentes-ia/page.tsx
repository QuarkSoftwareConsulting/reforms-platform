import { setRequestLocale } from "next-intl/server";

import { AdminAccessTokens } from "@/components/features/AdminAccessTokens";
import { Feature } from "@/components/features/Feature";
import { AI_ASSISTANTS_FLAG } from "@/helpers/adminSections";
import { isAppLocale, type AppLocale } from "@/i18n/routing";

import { adminSectionMetadata } from "../metadata";

export function generateMetadata({ params }: { params: Promise<{ locale: string }> }) {
  return adminSectionMetadata(params, "assistants");
}

export default async function AdminAssistantsPage({
  params,
}: {
  params: Promise<{ locale: string }>;
}) {
  const { locale: raw } = await params;
  setRequestLocale((isAppLocale(raw) ? raw : "es") as AppLocale);
  // Con la flag apagada la pagina queda vacia; el backend tampoco emite tokens ni abre /mcp.
  return (
    <Feature name={AI_ASSISTANTS_FLAG}>
      <AdminAccessTokens />
    </Feature>
  );
}
