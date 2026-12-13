"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";

import { ADMIN_SECTIONS } from "@/helpers/adminSections";
import { cn } from "@/helpers/cn";
import { useAdminPending } from "@/hooks/useAdminPending";
import { useFeatureFlags } from "@/hooks/useFeatureFlag";
import { path, type AppLocale } from "@/i18n/routing";

/** Pestanas del panel de administracion; la activa sale de la URL. */
export function AdminNav() {
  const locale = useLocale() as AppLocale;
  const t = useTranslations("admin.nav");
  const pathname = usePathname();
  const { count } = useAdminPending();
  const flags = useFeatureFlags();
  // Una pestana con flag solo aparece si esta encendida (mientras cargan, oculta).
  const sections = ADMIN_SECTIONS.filter(
    (section) => !("flag" in section) || flags[section.flag] === true,
  );

  return (
    // En movil las pestanas van en rejilla de 3 columnas (2 filas) para que quepan a 390 px
    // sin desplazamiento horizontal; desde `sm` vuelven a una sola fila.
    <nav aria-label={t("label")} className="border-b border-line">
      <ul className="grid grid-cols-3 gap-1 sm:flex">
        {sections.map((section) => {
          const href = path(locale, "admin", section.suffix);
          // "Resumen" es la raiz: con `startsWith` estaria activa en todas.
          const active = section.suffix === "" ? pathname === href : pathname.startsWith(href);
          const badge = section.key === "professionals" && count ? count : null;
          return (
            <li key={section.key}>
              <Link
                href={href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "-mb-px flex items-center justify-center gap-2 border-b-2 px-2 py-3 text-center text-[14.5px] transition-colors sm:justify-start sm:px-4",
                  active
                    ? "border-brand font-semibold text-ink"
                    : "border-transparent text-secondary hover:text-ink",
                )}
              >
                {t(section.key)}
                {badge !== null && (
                  <span className="rounded-full bg-accent px-2 py-0.5 text-xs font-bold leading-none text-ink">
                    {badge}
                    <span className="sr-only"> {t("pending", { count: badge })}</span>
                  </span>
                )}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
