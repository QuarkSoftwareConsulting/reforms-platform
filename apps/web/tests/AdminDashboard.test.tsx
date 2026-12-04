import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminDashboard } from "@/components/features/AdminDashboard";
import { adminService } from "@/services/admin.service";

import { messages, renderWithIntl } from "./render";

vi.mock("@/services/admin.service", () => ({
  adminService: { metrics: vi.fn(), metricsTimeseries: vi.fn() },
}));

const EUR = (cents: number) => ({ amount_cents: cents, currency: "EUR", formatted: "" });

const EMPTY_METRICS = {
  leads_total: 0,
  leads_published: 0,
  leads_exhausted: 0,
  leads_disabled: 0,
  leads_organic: 0,
  leads_admin: 0,
  professionals_total: 0,
  paid_purchases: 0,
  paid_leads: 0,
  coverage_rate: 0,
  liquidity: 0,
  revenue_by_currency: {},
  active_accounts: 0,
  topup_revenue_by_currency: {},
};

const point = (day: string, overrides: object = {}) => ({
  day,
  leads_created: 0,
  paid_purchases: 0,
  revenue_by_currency: {},
  topups: 0,
  topup_revenue_by_currency: {},
  ...overrides,
});

/** 30 dias naturales (26 oct - 24 nov) con actividad en los dos ultimos. */
function series30() {
  return {
    start: "2026-10-26",
    end: "2026-11-24",
    timezone: "Europe/Madrid",
    points: [
      point("2026-11-23", {
        leads_created: 2,
        paid_purchases: 1,
        revenue_by_currency: { EUR: EUR(1000) },
      }),
      point("2026-11-24", {
        leads_created: 3,
        paid_purchases: 6,
        revenue_by_currency: {
          EUR: EUR(3600),
          USD: { amount_cents: 500, currency: "USD", formatted: "" },
        },
      }),
    ],
  };
}

describe("AdminDashboard", () => {
  it("labels the totals as all-time and explains lead liquidity", async () => {
    vi.mocked(adminService.metrics).mockResolvedValue({
      leads_total: 3,
      leads_published: 2,
      leads_exhausted: 0,
      leads_disabled: 1,
      leads_organic: 3,
      leads_admin: 0,
      professionals_total: 2,
      paid_purchases: 2,
      paid_leads: 1,
      coverage_rate: 1 / 3,
      liquidity: 2 / 3,
      revenue_by_currency: { EUR: EUR(4600) },
      active_accounts: 1,
      topup_revenue_by_currency: {},
    });
    vi.mocked(adminService.metricsTimeseries).mockResolvedValue({
      start: "2026-11-18",
      end: "2026-11-24",
      timezone: "Europe/Madrid",
      points: [],
    });
    renderWithIntl(<AdminDashboard />);

    // El periodo solo filtra las graficas: los totales deben decir que no dependen de el.
    expect(
      await screen.findByRole("heading", { name: messages.admin.dashboard.totalsTitle }),
    ).toBeTruthy();
    expect(screen.getByText(messages.admin.dashboard.totalsHint)).toBeTruthy();
    expect(screen.getByText("0.67")).toBeTruthy();
    expect(screen.getByText(messages.admin.metrics.liquidityHint)).toBeTruthy();
  });

  it("shows each chart's period total without mixing currencies", async () => {
    vi.mocked(adminService.metrics).mockResolvedValue(EMPTY_METRICS);
    vi.mocked(adminService.metricsTimeseries).mockResolvedValue(series30());
    renderWithIntl(<AdminDashboard />);

    const days = "en los últimos 30 días";
    // Solicitudes (2 + 3) y compras (1 + 6): cada serie suma lo suyo.
    expect(await screen.findByText(`Total · 5 ${days}`)).toBeTruthy();
    expect(screen.getByText(`Total · 7 ${days}`)).toBeTruthy();
    // Ingresos: 10 + 36 EUR = 46 EUR, y los USD aparte, nunca sumados a los EUR.
    expect(screen.getByText(/Total · 46,00\s€ · 5,00\sUS\$ en los últimos 30 días/)).toBeTruthy();
    // Sin recargas en el periodo: total a cero, no vacio.
    expect(screen.getByText(/Total · 0,00\s€ en los últimos 30 días/)).toBeTruthy();
  });

  it("keeps the label of the data it sums while another period is loading", async () => {
    vi.mocked(adminService.metrics).mockResolvedValue(EMPTY_METRICS);
    vi.mocked(adminService.metricsTimeseries).mockResolvedValueOnce(series30());
    renderWithIntl(<AdminDashboard />);
    expect(await screen.findByText("Total · 5 en los últimos 30 días")).toBeTruthy();

    vi.mocked(adminService.metricsTimeseries).mockReturnValueOnce(new Promise(() => {}));
    fireEvent.click(screen.getByText("Últimos 90 días"));

    // El chip ya dice 90, pero la cifra sigue siendo la de 30: el rotulo no puede decir 90.
    await waitFor(() => expect(adminService.metricsTimeseries).toHaveBeenCalledTimes(2));
    expect(screen.getByText("Total · 5 en los últimos 30 días")).toBeTruthy();
    expect(screen.queryByText(/en los últimos 90 días/)).toBeNull();
  });

  it("keeps the label of the data it sums when the new period fails to load", async () => {
    vi.mocked(adminService.metrics).mockResolvedValue(EMPTY_METRICS);
    vi.mocked(adminService.metricsTimeseries).mockResolvedValueOnce(series30());
    renderWithIntl(<AdminDashboard />);
    expect(await screen.findByText("Total · 5 en los últimos 30 días")).toBeTruthy();

    vi.mocked(adminService.metricsTimeseries).mockRejectedValueOnce(new Error("boom"));
    fireEvent.click(screen.getByText("Últimos 90 días"));

    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(screen.getByText("Total · 5 en los últimos 30 días")).toBeTruthy();
    expect(screen.queryByText(/en los últimos 90 días/)).toBeNull();
  });

  it("formats the count totals like the rest of the numbers in the language", async () => {
    vi.mocked(adminService.metrics).mockResolvedValue(EMPTY_METRICS);
    vi.mocked(adminService.metricsTimeseries).mockResolvedValue({
      ...series30(),
      points: [point("2026-11-24", { leads_created: 12345 })],
    });
    renderWithIntl(<AdminDashboard />);

    expect(await screen.findByText("Total · 12.345 en los últimos 30 días")).toBeTruthy();
  });
});
