"use client";

import { useLocale, useTranslations } from "next-intl";

import { Alert } from "@/components/ui/Alert";
import { Card, Skeleton } from "@/components/ui/Card";
import { ChipGroup } from "@/components/ui/ChipGroup";
import { ColumnChart, type ColumnDatum } from "@/components/ui/ColumnChart";
import { TextField } from "@/components/ui/Field";
import { formatCount, formatMoney } from "@/helpers/currency";
import { formatDay, inclusiveDays } from "@/helpers/date";
import {
  MAX_RANGE_DAYS,
  RANGE_MODES,
  useAdminDashboard,
  type RangeMode,
} from "@/hooks/useAdminDashboard";
import type { AppLocale } from "@/i18n/routing";
import type { DailyMetrics, Money } from "@/types/api";

const DEFAULT_CURRENCY = "EUR";

/** Divisa a graficar: la primera con importes en el periodo. Nunca se mezclan divisas. */
function chartCurrency(points: DailyMetrics[], key: "revenue_by_currency" | "topup_revenue_by_currency") {
  for (const point of points) {
    const [currency] = Object.keys(point[key]);
    if (currency) return currency;
  }
  return DEFAULT_CURRENCY;
}

function moneyOf(cents: number, currency: string): Money {
  return { amount_cents: cents, currency, formatted: "" };
}

/**
 * Metricas acumuladas y actividad diaria. Cada medida va en su propia grafica: tienen
 * escalas distintas (unidades frente a euros) y un doble eje confunde.
 */
export function AdminDashboard() {
  const locale = useLocale() as AppLocale;
  const t = useTranslations("admin");
  const dashboard = useAdminDashboard();
  const { metrics, series } = dashboard;

  const points = series?.points ?? [];
  const revenueCurrency = chartCurrency(points, "revenue_by_currency");
  const topupCurrency = chartCurrency(points, "topup_revenue_by_currency");
  const count = (pick: (point: DailyMetrics) => number): ColumnDatum[] =>
    points.map((point) => ({
      label: formatDay(point.day, locale),
      value: pick(point),
      display: String(pick(point)),
    }));
  const money = (
    key: "revenue_by_currency" | "topup_revenue_by_currency",
    currency: string,
  ): ColumnDatum[] =>
    points.map((point) => {
      const cents = point[key][currency]?.amount_cents ?? 0;
      return {
        label: formatDay(point.day, locale),
        value: cents,
        display: formatMoney(moneyOf(cents, currency), locale),
      };
    });
  const moneyTick = (currency: string) => (cents: number) =>
    formatMoney(moneyOf(cents, currency), locale);
  // Totales del periodo, sumados en cliente. El dinero se suma por divisa y se muestra
  // cada una por separado: nunca se mezclan. Los dias del rotulo salen de la serie que
  // se suma, no del chip: al pulsar otro periodo (o si la peticion falla) el chip cambia
  // antes que los datos, y el rotulo diria un periodo que la cifra no es.
  const periodDays = series ? inclusiveDays(series.start, series.end) : 0;
  const periodTotal = (total: string) => t("dashboard.periodTotal", { total, days: periodDays });
  const countTotal = (pick: (point: DailyMetrics) => number) =>
    periodTotal(formatCount(points.reduce((sum, point) => sum + pick(point), 0), locale));
  const moneyTotal = (
    key: "revenue_by_currency" | "topup_revenue_by_currency",
    fallbackCurrency: string,
  ) => {
    const sums = new Map<string, number>();
    for (const point of points) {
      for (const [currency, amount] of Object.entries(point[key])) {
        sums.set(currency, (sums.get(currency) ?? 0) + amount.amount_cents);
      }
    }
    if (sums.size === 0) sums.set(fallbackCurrency, 0);
    return periodTotal(
      [...sums.entries()]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([currency, cents]) => formatMoney(moneyOf(cents, currency), locale))
        .join(" · "),
    );
  };
  const tableColumns: [string, string] = [t("dashboard.day"), t("dashboard.value")];

  return (
    <section className="space-y-4">
      <h2 className="text-h2 font-bold text-ink">{t("dashboard.title")}</h2>

      {dashboard.error && <Alert tone="error">{dashboard.error}</Alert>}

      {/* El periodo solo filtra las graficas: sin este rotulo parecia que una grafica en 0
          contradecia un total de 46 EUR. No se rotula "historico" porque varias tarjetas
          (publicados, agotados, cuentas activas) son el estado actual, no un acumulado. */}
      <header>
        <h3 className="text-card-title font-bold text-ink">{t("dashboard.totalsTitle")}</h3>
        <p className="text-help text-secondary">{t("dashboard.totalsHint")}</p>
      </header>

      {!metrics ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 4 }, (_, index) => (
            <Skeleton key={index} className="h-28" />
          ))}
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Metric label={t("metrics.leads")} value={String(metrics.leads_total)} />
          <Metric label={t("dashboard.published")} value={String(metrics.leads_published)} />
          <Metric label={t("dashboard.exhausted")} value={String(metrics.leads_exhausted)} />
          <Metric label={t("metrics.professionals")} value={String(metrics.professionals_total)} />
          <Metric label={t("metrics.paidPurchases")} value={String(metrics.paid_purchases)} />
          <Metric label={t("dashboard.paidLeads")} value={String(metrics.paid_leads)} />
          <Metric label={t("metrics.coverage")} value={formatPercent(metrics.coverage_rate)} />
          <Metric
            label={t("metrics.liquidity")}
            value={metrics.liquidity.toFixed(2)}
            hint={t("metrics.liquidityHint")}
          />
          <Metric
            label={t("metrics.revenue")}
            value={joinMoney(metrics.revenue_by_currency, locale) || t("metrics.none")}
          />
          <Metric
            label={t("dashboard.topupRevenue")}
            value={joinMoney(metrics.topup_revenue_by_currency, locale) || t("metrics.none")}
          />
          <Metric label={t("activeAccounts")} value={String(metrics.active_accounts)} />
          <Metric label={t("metrics.organic")} value={String(metrics.leads_organic)} />
          <Metric label={t("metrics.manual")} value={String(metrics.leads_admin)} />
        </div>
      )}

      <header className="flex flex-wrap items-end justify-between gap-4">
        <h3 className="text-card-title font-bold text-ink">{t("dashboard.activityTitle")}</h3>
        <ChipGroup
          label={t("dashboard.range")}
          name="dashboard-range"
          options={RANGE_MODES.map((mode) => ({
            value: mode,
            label: t(`dashboard.range_${mode}`),
          }))}
          selected={[dashboard.mode]}
          onToggle={(value) => dashboard.setMode(value as RangeMode)}
        />
      </header>

      {dashboard.mode === "custom" && (
        <div className="space-y-3">
          <div className="grid gap-4 sm:grid-cols-2 sm:max-w-md">
            <TextField
              type="date"
              label={t("dashboard.from")}
              value={dashboard.customFrom}
              max={dashboard.customTo || dashboard.today}
              onChange={(event) => dashboard.setCustomFrom(event.target.value)}
            />
            <TextField
              type="date"
              label={t("dashboard.to")}
              value={dashboard.customTo}
              min={dashboard.customFrom || undefined}
              max={dashboard.today}
              onChange={(event) => dashboard.setCustomTo(event.target.value)}
            />
          </div>
          {dashboard.rangeProblem && (
            <Alert tone="error">
              {t(`dashboard.rangeError_${dashboard.rangeProblem}`, { max: MAX_RANGE_DAYS })}
            </Alert>
          )}
        </div>
      )}

      {series && (
        // Al recargar se conserva el dibujo anterior atenuado: sin saltos de maquetacion.
        <div
          className={`grid gap-4 lg:grid-cols-2 ${dashboard.loading ? "opacity-60" : ""}`}
          aria-busy={dashboard.loading}
        >
          <Card>
            <ColumnChart
              title={t("dashboard.leadsChart")}
              data={count((point) => point.leads_created)}
              summary={countTotal((point) => point.leads_created)}
              tableLabel={t("dashboard.showTable")}
              columns={tableColumns}
            />
          </Card>
          <Card>
            <ColumnChart
              title={t("dashboard.purchasesChart")}
              data={count((point) => point.paid_purchases)}
              summary={countTotal((point) => point.paid_purchases)}
              tableLabel={t("dashboard.showTable")}
              columns={tableColumns}
            />
          </Card>
          <Card>
            <ColumnChart
              title={t("dashboard.revenueChart", { currency: revenueCurrency })}
              data={money("revenue_by_currency", revenueCurrency)}
              summary={moneyTotal("revenue_by_currency", revenueCurrency)}
              tableLabel={t("dashboard.showTable")}
              columns={tableColumns}
              formatTick={moneyTick(revenueCurrency)}
            />
          </Card>
          <Card>
            <ColumnChart
              title={t("dashboard.topupsChart", { currency: topupCurrency })}
              data={money("topup_revenue_by_currency", topupCurrency)}
              summary={moneyTotal("topup_revenue_by_currency", topupCurrency)}
              tableLabel={t("dashboard.showTable")}
              columns={tableColumns}
              formatTick={moneyTick(topupCurrency)}
            />
          </Card>
        </div>
      )}
    </section>
  );
}

function Metric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card>
      <p className="text-sm text-secondary">{label}</p>
      <p className="mt-1 text-h2 font-bold text-ink">{value}</p>
      {hint && <p className="mt-1 text-help text-secondary">{hint}</p>}
    </Card>
  );
}

function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

function joinMoney(amounts: Record<string, Money>, locale: AppLocale): string {
  return Object.values(amounts)
    .map((amount) => formatMoney(amount, locale))
    .join(" · ");
}
