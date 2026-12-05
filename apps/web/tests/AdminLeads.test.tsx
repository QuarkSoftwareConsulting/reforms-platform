import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const metrics = {
  leads_total: 4,
  leads_published: 3,
  leads_exhausted: 1,
  leads_disabled: 0,
  leads_organic: 2,
  leads_admin: 2,
  professionals_total: 3,
  paid_purchases: 2,
  paid_leads: 2,
  coverage_rate: 0.5,
  liquidity: 0.5,
  revenue_by_currency: { EUR: { amount_cents: 1000, currency: "EUR", formatted: "10,00 €" } },
};

const lead = {
  id: "lead-admin-1",
  title: "Reparar persiana",
  description: "La persiana se atasca cada manana y necesita una reparacion completa.",
  city: "Madrid",
  province: "Madrid",
  postal_code_prefix: "28",
  category: {
    id: "6f1c2a8e-3d5b-4c7a-9e2f-1a2b3c4d5e6f",
    slug: "persianas",
    name: "Persianas",
    suggested_lead_price: { amount_cents: 500, currency: "EUR", formatted: "5,00 €" },
  },
  created_at: "2026-03-01T12:00:00Z",
  published_at: "2026-03-01T12:00:00Z" as string | null,
  status: "published" as const,
  source: "admin" as const,
  purchases_count: 0,
  max_purchases: 3,
  remaining_slots: 3,
  price: { amount_cents: 500, currency: "EUR", formatted: "5,00 €" },
  client_name: "Ana Lopez",
};

vi.mock("@/services/admin.service", () => ({
  adminService: {
    metrics: vi.fn().mockResolvedValue(metrics),
    leads: vi.fn().mockResolvedValue({ items: [lead], total: 1, limit: 20, offset: 0 }),
    professionals: vi.fn().mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 }),
    subscriptionPrice: vi.fn().mockResolvedValue({
      amount: { amount_cents: 1800, currency: "EUR", formatted: "18.00 €" },
      updated_at: null,
      configured: true,
    }),
    setSubscriptionPrice: vi.fn(),
    createLead: vi.fn(),
    disableLead: vi.fn(),
    republishLead: vi.fn(),
    setLeadPrice: vi.fn(),
    purchases: vi.fn(),
    reviewPurchase: vi.fn(),
  },
}));

vi.mock("@/services/leads.service", () => ({
  leadsService: { categories: vi.fn().mockResolvedValue([lead.category]) },
}));

vi.mock("@/services/revalidation.service", () => ({
  revalidationService: { revalidate: vi.fn().mockResolvedValue(undefined) },
}));

const { AdminLeads } = await import("@/components/features/AdminLeads");
const { renderWithIntl, messages } = await import("./render");
const { adminService } = await import("@/services/admin.service");
const { revalidationService } = await import("@/services/revalidation.service");
const { ApiError } = await import("@/services/api");

describe("AdminLeads", () => {
  it("refreshes the landing price after the admin changes a lead price", async () => {
    vi.mocked(adminService.setLeadPrice).mockResolvedValueOnce(undefined);
    vi.mocked(revalidationService.revalidate).mockClear();
    renderWithIntl(<AdminLeads />);
    await waitFor(() => expect(screen.getByText("Reparar persiana")).toBeDefined());

    fireEvent.click(screen.getByRole("button", { name: messages.admin.leads.savePrice }));

    await waitFor(() =>
      expect(revalidationService.revalidate).toHaveBeenCalledWith(["lead-price"]),
    );
  });

  it("shows the lead price in euros instead of cents", async () => {
    renderWithIntl(<AdminLeads />);
    await waitFor(() => expect(screen.getByText("Reparar persiana")).toBeDefined());

    const field = screen.getByLabelText(messages.admin.leads.price) as HTMLInputElement;
    expect(field.value).toBe("5,00");
    const current = messages.admin.leads.currentPrice.replace("{amount}", "");
    expect(screen.getByText(new RegExp(`^${current}5,00`))).toBeDefined();
  });

  it.each([
    ["18", 1800],
    ["18,50", 1850],
    ["0.99", 99],
  ])("sends %s euros as %i cents", async (typed, cents) => {
    vi.mocked(adminService.setLeadPrice).mockClear();
    vi.mocked(adminService.setLeadPrice).mockResolvedValueOnce(undefined);
    renderWithIntl(<AdminLeads />);
    await waitFor(() => expect(screen.getByText("Reparar persiana")).toBeDefined());

    fireEvent.change(screen.getByLabelText(messages.admin.leads.price), {
      target: { value: typed },
    });
    fireEvent.click(screen.getByRole("button", { name: messages.admin.leads.savePrice }));

    await waitFor(() =>
      expect(adminService.setLeadPrice).toHaveBeenCalledWith(lead.id, cents, "es"),
    );
  });

  it.each(["0", "abc", "1000,01", "18,505"])(
    "rejects %s on the field without calling the API",
    async (typed) => {
      vi.mocked(adminService.setLeadPrice).mockClear();
      renderWithIntl(<AdminLeads />);
      await waitFor(() => expect(screen.getByText("Reparar persiana")).toBeDefined());

      const field = screen.getByLabelText(messages.admin.leads.price);
      fireEvent.change(field, { target: { value: typed } });
      fireEvent.click(screen.getByRole("button", { name: messages.admin.leads.savePrice }));

      expect(await screen.findByText(messages.validation.catalogPrice)).toBeDefined();
      expect(field.getAttribute("aria-invalid")).toBe("true");
      expect(adminService.setLeadPrice).not.toHaveBeenCalled();
    },
  );

  it("shows when each lead was published", async () => {
    vi.mocked(adminService.leads).mockResolvedValueOnce({
      items: [lead, { ...lead, id: "lead-admin-2", title: "Pintar salon", published_at: null }],
      total: 2,
      limit: 20,
      offset: 0,
    });
    renderWithIntl(<AdminLeads />);
    await waitFor(() => expect(screen.getByText("Pintar salon")).toBeDefined());

    const published = messages.admin.leads.publishedAt.replace("{date}", "01 mar 2026");
    expect(screen.getByText(new RegExp(`^${published}`))).toBeDefined();
    expect(screen.getByText(new RegExp(`^${messages.admin.leads.unpublished}`))).toBeDefined();
  });

  it("leaves the landing alone when the price could not be saved", async () => {
    vi.mocked(adminService.setLeadPrice).mockRejectedValueOnce(new Error("boom"));
    vi.mocked(revalidationService.revalidate).mockClear();
    renderWithIntl(<AdminLeads />);
    await waitFor(() => expect(screen.getByText("Reparar persiana")).toBeDefined());

    fireEvent.click(screen.getByRole("button", { name: messages.admin.leads.savePrice }));

    await waitFor(() => expect(adminService.setLeadPrice).toHaveBeenCalled());
    expect(revalidationService.revalidate).not.toHaveBeenCalled();
  });

  it("never reads accidental client fields from an admin lead", async () => {
    const { container } = renderWithIntl(<AdminLeads />);

    await waitFor(() => expect(screen.getByText("Reparar persiana")).toBeDefined());

    expect(screen.getAllByText(messages.admin.status.published)).toHaveLength(2);
    expect(container.innerHTML).not.toContain("Ana Lopez");
  });

  it("keeps the manual lead form folded until it is asked for", async () => {
    const { container } = renderWithIntl(<AdminLeads />);
    await waitFor(() => expect(screen.getByText("Reparar persiana")).toBeDefined());

    expect(container.querySelector("form")).toBeNull();
    const toggle = screen.getByRole("button", { name: messages.admin.leads.showManual });
    fireEvent.click(toggle);

    expect(container.querySelector("form")).not.toBeNull();
    expect(screen.getByRole("button", { name: messages.admin.leads.hideManual })).toBeDefined();
  });

  it("opens the purchases of a lead in a dialog", async () => {
    vi.mocked(adminService.purchases).mockResolvedValueOnce([]);
    renderWithIntl(<AdminLeads />);
    await waitFor(() => expect(screen.getByText("Reparar persiana")).toBeDefined());

    fireEvent.click(screen.getByRole("button", { name: messages.admin.leads.purchases }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain(messages.admin.purchases.empty);
  });

  const MANUAL_LEAD: Record<string, string> = {
    category_id: lead.category.id,
    title: "Cambiar la cerradura",
    description: "La cerradura de la puerta principal se ha roto y no cierra bien.",
    postal_code: "28001",
    client_name: "Ana Lopez",
    client_phone: "612345678",
    channel: "Llamada",
    policy_version: "2026-09-v2",
    accepted_at: "2026-03-01T10:00",
  };

  /** Rellena el alta manual (con `overrides` encima) y la envia. */
  async function submitManualLead(overrides: Record<string, string> = {}): Promise<HTMLElement> {
    const { container } = renderWithIntl(<AdminLeads />);
    await waitFor(() =>
      expect(screen.getAllByRole("option", { name: lead.category.name })).not.toHaveLength(0),
    );
    fireEvent.click(screen.getByRole("button", { name: messages.admin.leads.showManual }));
    const form = container.querySelector("form") as HTMLFormElement;
    for (const [name, value] of Object.entries({ ...MANUAL_LEAD, ...overrides })) {
      const control = form.querySelector(`[name="${name}"]`) as HTMLInputElement;
      fireEvent.change(control, { target: { value } });
    }
    fireEvent.submit(form);
    return container;
  }

  it("shows the specific reason on its field when the backend rejects the manual lead", async () => {
    vi.mocked(adminService.createLead).mockRejectedValueOnce(
      new ApiError(422, {
        code: "CONSENT_DATE_IN_FUTURE",
        message: "La fecha del consentimiento no puede estar en el futuro",
        details: null,
      }),
    );

    const container = await submitManualLead();

    expect(await screen.findByText(messages.errors.CONSENT_DATE_IN_FUTURE)).toBeDefined();
    expect(screen.queryByText(messages.errors.VALIDATION_ERROR)).toBeNull();
    const acceptedAt = container.querySelector('[name="accepted_at"]');
    expect(acceptedAt?.getAttribute("aria-invalid")).toBe("true");
  });

  it("hides the form after publishing and lets the admin start another one", async () => {
    vi.mocked(adminService.createLead).mockResolvedValueOnce({ id: "new-lead" } as never);

    const container = await submitManualLead();

    const created = messages.admin.manual.created.replace("{title}", MANUAL_LEAD.title!);
    expect(await screen.findByText(created)).toBeDefined();
    expect(container.querySelector("form")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: messages.admin.manual.another }));
    expect(container.querySelector("form")).not.toBeNull();
    expect(screen.queryByText(created)).toBeNull();
  });

  it("confirms a created lead next to the button instead of a connection error", async () => {
    vi.mocked(adminService.createLead).mockResolvedValueOnce({ id: "new-lead" } as never);

    const container = await submitManualLead();

    const created = messages.admin.manual.created.replace("{title}", MANUAL_LEAD.title!);
    expect(await screen.findByText(created)).toBeDefined();
    expect(container.innerHTML).not.toContain(messages.errors.network);
  });

  it("asks for the acceptance date instead of failing silently", async () => {
    vi.mocked(adminService.createLead).mockClear();

    await submitManualLead({ accepted_at: "" });

    expect(await screen.findByText(messages.validation.acceptedAtRequired)).toBeDefined();
    expect(adminService.createLead).not.toHaveBeenCalled();
  });

  it("lists the missing fields next to the button and moves focus there", async () => {
    vi.mocked(adminService.createLead).mockClear();

    await submitManualLead({ client_phone: "", channel: "" });

    const title = await screen.findByText(/^Revisa 2 campos para continuar$/);
    const summary = title.closest("[tabindex]");
    await waitFor(() => expect(document.activeElement).toBe(summary));
    expect(summary?.textContent).toContain(messages.admin.manual.phone);
    expect(summary?.textContent).toContain(messages.admin.manual.channel);
    expect(adminService.createLead).not.toHaveBeenCalled();
  });
});
