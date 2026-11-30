import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminDashboard } from "@/components/features/AdminDashboard";
import { adminService } from "@/services/admin.service";

import { messages, renderWithIntl } from "./render";

vi.mock("@/services/admin.service", () => ({
  adminService: { metrics: vi.fn(), metricsTimeseries: vi.fn() },
}));

const EUR = (cents: number) => ({ amount_cents: cents, currency: "EUR", formatted: "" });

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
    vi.mocked(adminService.metrics).mockResolvedValue({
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
    });
    vi.mocked(adminService.metricsTimeseries).mockResolvedValue({
      start: "2026-11-23",
      end: "2026-11-24",
      timezone: "Europe/Madrid",
      points: [
        {
          day: "2026-11-23",
          leads_created: 2,
          paid_purchases: 1,
          revenue_by_currency: { EUR: EUR(1000) },
          topups: 0,
          topup_revenue_by_currency: {},
        },
        {
          day: "2026-11-24",
          leads_created: 3,
          paid_purchases: 6,
          revenue_by_currency: {
            EUR: EUR(3600),
            USD: { amount_cents: 500, currency: "USD", formatted: "" },
          },
          topups: 0,
          topup_revenue_by_currency: {},
        },
      ],
    });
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
});
