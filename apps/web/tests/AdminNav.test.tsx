/**
 * Pestanas del backoffice: la activa sale de la URL, "Profesionales" cuenta pendientes y
 * "Asistentes IA" solo aparece con su flag encendida.
 */

import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

let pathname = "/es/admin";
vi.mock("next/navigation", () => ({ usePathname: () => pathname }));

const professionals = vi.fn();
vi.mock("@/services/admin.service", () => ({ adminService: { professionals } }));

const flags = vi.fn();
vi.mock("@/services/featureFlags.service", () => ({ featureFlagsService: { list: flags } }));

const { AdminNav } = await import("@/components/features/AdminNav");
const { FeatureFlagsProvider } = await import("@/hooks/useFeatureFlag");
const { AdminPendingProvider } = await import("@/hooks/useAdminPending");
const { renderWithIntl, messages } = await import("./render");

function renderNav() {
  return renderWithIntl(
    <FeatureFlagsProvider>
      <AdminPendingProvider>
        <AdminNav />
      </AdminPendingProvider>
    </FeatureFlagsProvider>,
  );
}

function tab(name: string): HTMLElement {
  return screen.getByRole("link", { name: new RegExp(`^${name}`) });
}

describe("AdminNav", () => {
  beforeEach(() => {
    flags.mockResolvedValue({});
  });

  it("marks only the overview as current at the admin root", () => {
    professionals.mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
    pathname = "/es/admin";
    renderNav();

    expect(tab(messages.admin.nav.overview).getAttribute("aria-current")).toBe("page");
    expect(tab(messages.admin.nav.leads).getAttribute("aria-current")).toBeNull();
  });

  it("marks the section of a subroute and not the overview", () => {
    professionals.mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
    pathname = "/es/admin/solicitudes";
    renderNav();

    expect(tab(messages.admin.nav.leads).getAttribute("aria-current")).toBe("page");
    expect(tab(messages.admin.nav.overview).getAttribute("aria-current")).toBeNull();
    expect(tab(messages.admin.nav.leads).getAttribute("href")).toBe("/es/admin/solicitudes");
  });

  it("shows how many sign-ups are waiting for review", async () => {
    professionals.mockResolvedValue({ items: [], total: 3, limit: 20, offset: 0 });
    pathname = "/es/admin";
    renderNav();

    await waitFor(() =>
      expect(tab(messages.admin.nav.professionals).textContent).toContain("3"),
    );
    expect(professionals).toHaveBeenCalledWith("", "es", "pending");
  });

  it("hides the AI assistants tab while its flag is off", async () => {
    professionals.mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
    flags.mockResolvedValue({ "admin.ai-assistants": false });
    pathname = "/es/admin";
    renderNav();

    await waitFor(() => expect(flags).toHaveBeenCalled());
    expect(screen.queryByRole("link", { name: messages.admin.nav.assistants })).toBeNull();
  });

  it("shows the AI assistants tab once its flag is on", async () => {
    professionals.mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
    flags.mockResolvedValue({ "admin.ai-assistants": true });
    pathname = "/es/admin";
    renderNav();

    expect(await screen.findByRole("link", { name: messages.admin.nav.assistants })).toBeTruthy();
  });
});
