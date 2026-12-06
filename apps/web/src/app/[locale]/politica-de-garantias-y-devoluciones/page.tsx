import type { Metadata } from "next";
import { setRequestLocale } from "next-intl/server";

import { Container } from "@/components/ui/Container";
import { defaultLocale, path } from "@/i18n/routing";

import policy from "../../../../messages/guarantees-policy.es.json";

const canonical = path(defaultLocale, "guaranteesPolicy");

export const metadata: Metadata = {
  title: policy.title,
  description: policy.introduction,
  alternates: { canonical },
  openGraph: {
    title: policy.title,
    description: policy.introduction,
    url: canonical,
    locale: defaultLocale,
  },
};

export default async function GuaranteesPolicyPage({
  params,
}: {
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  setRequestLocale(locale);

  return (
    <Container size="form" className="py-12">
      <article lang="es" className="mx-auto max-w-3xl space-y-8 text-secondary">
        <header className="space-y-4">
          <h1 className="text-h1 font-bold text-ink">{policy.title}</h1>
          <p>{policy.introduction}</p>
        </header>

        {policy.sections.map((section) => (
          <section key={section.heading} className="space-y-3">
            <h2 className="text-h2 font-semibold text-ink">{section.heading}</h2>
            {section.paragraphs.map((paragraph) => (
              <p key={paragraph}>{paragraph}</p>
            ))}
            {section.items && (
              <ul className="list-disc space-y-2 pl-6">
                {section.items.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            )}
            {section.afterList && <p>{section.afterList}</p>}
          </section>
        ))}

        <div className="space-y-3">
          {policy.closing.map((paragraph) => (
            <p key={paragraph}>{paragraph}</p>
          ))}
        </div>
      </article>
    </Container>
  );
}
