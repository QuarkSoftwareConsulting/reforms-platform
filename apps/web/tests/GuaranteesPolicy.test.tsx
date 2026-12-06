import { render, screen, within } from "@testing-library/react";
import { createTranslator } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import GuaranteesPolicyPage from "@/app/[locale]/politica-de-garantias-y-devoluciones/page";
import { locales, type AppLocale } from "@/i18n/routing";

import en from "../messages/en.json";
import es from "../messages/es.json";

const messages = { es, en };

vi.mock("next-intl/server", () => ({
  setRequestLocale: vi.fn(),
  getTranslations: ({ locale, namespace }: { locale: AppLocale; namespace: "guaranteesPolicy" }) =>
    createTranslator({ locale, namespace, messages: messages[locale] }),
}));

describe("GuaranteesPolicyPage", () => {
  it.each(locales)("renders both refund method paragraphs in section 7 (%s)", async (locale) => {
    render(await GuaranteesPolicyPage({ params: Promise.resolve({ locale }) }));

    const { heading, paragraphs } = messages[locale].guaranteesPolicy.sections.refundMethod;
    const refundHeading = screen.getByRole("heading", { level: 2, name: heading });
    expect(screen.getAllByRole("heading", { level: 2 })[6]).toBe(refundHeading);

    const section = within(refundHeading.closest("section")!);
    const rendered = section.getAllByRole("paragraph");
    expect(rendered).toHaveLength(2);
    expect(rendered.map((paragraph) => paragraph.textContent)).toEqual(Object.values(paragraphs));
  });
});
