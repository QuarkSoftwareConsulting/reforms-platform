import type { Metadata } from "next";
import { getTranslations, setRequestLocale } from "next-intl/server";

import { Container } from "@/components/ui/Container";
import { CLAIMS_EMAIL, LOGO_PATH, LOGO_SIZE } from "@/helpers/site";
import { isAppLocale, locales, path } from "@/i18n/routing";

const SECTIONS = [
  "workGuarantee",
  "contactGuarantee",
  "refundConditions",
  "refundExclusions",
  "claimDeadlines",
  "claimProcedure",
  "refundMethod",
  "support",
] as const;

type PolicySection = {
  heading: string;
  paragraphs: Record<string, string>;
  items?: Record<string, string>;
  afterList?: string;
};

export async function generateMetadata({
  params,
}: {
  params: Promise<{ locale: string }>;
}): Promise<Metadata> {
  const { locale } = await params;
  if (!isAppLocale(locale)) return {};

  const t = await getTranslations({ locale, namespace: "guaranteesPolicy" });
  const tCommon = await getTranslations({ locale, namespace: "common" });
  const title = t("title");
  const description = t("introduction");
  const canonical = path(locale, "guaranteesPolicy");
  const appName = tCommon("appName");

  return {
    title,
    description,
    alternates: {
      canonical,
      languages: Object.fromEntries(
        locales.map((language) => [language, path(language, "guaranteesPolicy")]),
      ),
    },
    openGraph: {
      type: "website",
      siteName: appName,
      title,
      description,
      url: canonical,
      locale,
      images: [{ url: LOGO_PATH, ...LOGO_SIZE, alt: appName }],
    },
    twitter: { card: "summary_large_image", title, description, images: [LOGO_PATH] },
  };
}

export default async function GuaranteesPolicyPage({
  params,
}: {
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations({ locale, namespace: "guaranteesPolicy" });

  return (
    <Container size="form" className="py-12">
      <article className="mx-auto max-w-3xl space-y-8 text-secondary">
        <header className="space-y-4">
          <h1 className="text-h1 font-bold text-ink">{t("title")}</h1>
          <p>{t("introduction")}</p>
        </header>

        {SECTIONS.map((key) => {
          const section = t.raw(`sections.${key}`) as PolicySection;
          return (
            <section key={key} className="space-y-3">
              <h2 className="text-h2 font-semibold text-ink">{section.heading}</h2>
              {Object.keys(section.paragraphs).map((paragraph) => (
                <p key={paragraph}>
                  {t.rich(`sections.${key}.paragraphs.${paragraph}`, {
                    email: CLAIMS_EMAIL,
                    contact: (chunks) => (
                      <a
                        href={`mailto:${CLAIMS_EMAIL}`}
                        className="break-all text-brand underline hover:text-brand-hover"
                      >
                        {chunks}
                      </a>
                    ),
                  })}
                </p>
              ))}
              {section.items && (
                <ul className="list-disc space-y-2 pl-6">
                  {Object.entries(section.items).map(([id, item]) => (
                    <li key={id}>{item}</li>
                  ))}
                </ul>
              )}
              {section.afterList && <p>{section.afterList}</p>}
            </section>
          );
        })}
      </article>
    </Container>
  );
}
