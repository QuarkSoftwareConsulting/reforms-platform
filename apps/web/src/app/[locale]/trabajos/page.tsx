import Link from "next/link";
import { getTranslations, setRequestLocale } from "next-intl/server";

import { Alert } from "@/components/ui/Alert";
import { Card } from "@/components/ui/Card";
import { Container } from "@/components/ui/Container";
import { formatMoney } from "@/helpers/currency";
import { isAppLocale, path } from "@/i18n/routing";
import { leadsService } from "@/services/leads.service";

interface AvailableJobsProps {
  params: Promise<{ locale: string }>;
  searchParams: Promise<{ offset?: string | string[] }>;
}

export async function generateMetadata({ params }: Pick<AvailableJobsProps, "params">) {
  const { locale } = await params;
  const t = await getTranslations({ locale, namespace: "availableJobs" });
  return { title: t("title"), robots: { index: false, follow: false } };
}

export default async function AvailableJobsPage({ params, searchParams }: AvailableJobsProps) {
  const { locale: rawLocale } = await params;
  const locale = isAppLocale(rawLocale) ? rawLocale : "es";
  setRequestLocale(locale);

  const rawOffset = Number((await searchParams).offset ?? 0);
  const offset = Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0;
  const [t, common, jobs] = await Promise.all([
    getTranslations("availableJobs"),
    getTranslations("common"),
    leadsService.available(offset, locale).catch(() => null),
  ]);
  const jobsUrl = path(locale, "availableJobs");

  return (
    <Container className="space-y-6 py-10">
      <header className="space-y-2">
        <h1 className="text-h1 font-bold text-ink">{t("title")}</h1>
        <p className="text-secondary">{t("subtitle")}</p>
        <Link className="font-semibold text-brand underline" href={path(locale, "projects")}>
          {t("professionalAccess")}
        </Link>
      </header>

      {!jobs && <Alert tone="error">{t("loadError")}</Alert>}
      {jobs?.items.length === 0 && <Alert tone="info">{t("empty")}</Alert>}
      {jobs && jobs.items.length > 0 && (
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {jobs.items.map((job) => (
            <li key={job.id}>
              <Card className="h-full space-y-2">
                <h2 className="text-card-title font-semibold text-ink">{job.category_name}</h2>
                {job.service_names.length > 0 && (
                  <p className="text-secondary">{job.service_names.join(", ")}</p>
                )}
                <p className="text-secondary">{job.city}</p>
                <p>{t("price", { price: formatMoney(job.price, locale) })}</p>
              </Card>
            </li>
          ))}
        </ul>
      )}

      {jobs && (offset > 0 || offset + jobs.limit < jobs.total) && (
        <nav aria-label={t("pagination")} className="flex gap-5">
          {offset > 0 && (
            <Link
              className="font-semibold text-brand underline"
              href={`${jobsUrl}?offset=${Math.max(0, offset - jobs.limit)}`}
            >
              {common("back")}
            </Link>
          )}
          {offset + jobs.limit < jobs.total && (
            <Link
              className="font-semibold text-brand underline"
              href={`${jobsUrl}?offset=${offset + jobs.limit}`}
            >
              {common("next")}
            </Link>
          )}
        </nav>
      )}
    </Container>
  );
}
