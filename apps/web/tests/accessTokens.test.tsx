/** Tokens personales del admin para el servidor MCP: estado, alta con secreto unico y revocacion. */

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminAccessTokens } from "@/components/features/AdminAccessTokens";
import { accessTokenStatus, claudeMcpAddCommand } from "@/helpers/accessTokens";
import { adminService } from "@/services/admin.service";
import { mcpUrl } from "@/services/api";
import type { AccessToken } from "@/types/api";

import { messages, renderWithIntl } from "./render";

vi.mock("@/services/admin.service", () => ({
  adminService: { accessTokens: vi.fn(), createAccessToken: vi.fn(), revokeAccessToken: vi.fn() },
}));

const t = messages.admin.accessTokens;
const DAY = 86_400_000;

function token(overrides: Partial<AccessToken> = {}): AccessToken {
  return {
    id: "tok-1",
    name: "Portatil",
    prefix: "rh_pat_ab12",
    created_at: new Date(Date.now() - DAY).toISOString(),
    expires_at: new Date(Date.now() + 30 * DAY).toISOString(),
    last_used_at: null,
    revoked_at: null,
    ...overrides,
  };
}

// Las etiquetas llevan el asterisco de obligatorio detras: se busca por prefijo.
const label = (text: string) => new RegExp(`^${text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`);

describe("accessTokenStatus", () => {
  const now = Date.parse("2026-12-12T12:00:00Z");

  it("is active before its expiry", () => {
    expect(accessTokenStatus(token({ expires_at: "2026-12-13T00:00:00Z" }), now)).toBe("active");
  });

  it("is expired once the expiry has passed", () => {
    expect(accessTokenStatus(token({ expires_at: "2026-12-12T12:00:00Z" }), now)).toBe("expired");
  });

  it("says revoked even if it has also expired", () => {
    const revoked = token({ expires_at: "2026-01-01T00:00:00Z", revoked_at: "2025-12-01T00:00:00Z" });
    expect(accessTokenStatus(revoked, now)).toBe("revoked");
  });
});

describe("claudeMcpAddCommand", () => {
  it("puts the secret in the Authorization header", () => {
    expect(claudeMcpAddCommand("http://api.test/mcp", "rh_pat_secret")).toBe(
      'claude mcp add --transport http reforma-hub http://api.test/mcp --header "Authorization: Bearer rh_pat_secret"',
    );
  });
});

describe("AdminAccessTokens", () => {
  it("lists the tokens with their status and 'never' when unused", async () => {
    vi.mocked(adminService.accessTokens).mockResolvedValue([
      token(),
      token({ id: "tok-2", name: "Viejo", revoked_at: new Date().toISOString() }),
    ]);
    renderWithIntl(<AdminAccessTokens />);

    const active = (await screen.findByText("Portatil")).closest("tr")!;
    expect(within(active).getByText(t.status.active)).toBeTruthy();
    expect(within(active).getByText(t.never)).toBeTruthy();
    expect(within(active).getByRole("button", { name: /Portatil/ })).toBeTruthy();

    const revoked = screen.getByText("Viejo").closest("tr")!;
    expect(within(revoked).getByText(t.status.revoked)).toBeTruthy();
    // Un token revocado no se puede revocar otra vez.
    expect(within(revoked).queryByRole("button")).toBeNull();
  });

  it("does not call the API without a name", async () => {
    vi.mocked(adminService.accessTokens).mockResolvedValue([]);
    renderWithIntl(<AdminAccessTokens />);
    await screen.findByText(t.empty);

    fireEvent.click(screen.getByRole("button", { name: t.create }));

    expect(await screen.findByText(t.nameRequired)).toBeTruthy();
    expect(adminService.createAccessToken).not.toHaveBeenCalled();
  });

  it("creates with 90 days by default and shows the secret once with the MCP command", async () => {
    vi.mocked(adminService.accessTokens).mockResolvedValue([]);
    vi.mocked(adminService.createAccessToken).mockResolvedValue({
      token: token({ name: "Claude Code" }),
      secret: "rh_pat_supersecret",
    });
    renderWithIntl(<AdminAccessTokens />);
    await screen.findByText(t.empty);

    fireEvent.change(screen.getByLabelText(label(t.nameLabel)), {
      target: { value: "  Claude Code " },
    });
    fireEvent.click(screen.getByRole("button", { name: t.create }));

    expect(await screen.findByText("rh_pat_supersecret")).toBeTruthy();
    expect(adminService.createAccessToken).toHaveBeenCalledWith("Claude Code", 90, "es");
    expect(screen.getByText(t.secretWarning)).toBeTruthy();
    expect(screen.getByText(claudeMcpAddCommand(mcpUrl, "rh_pat_supersecret"))).toBeTruthy();
    // El `<token>` del texto va escapado: sin eso ICU lo lee como etiqueta y no se pinta.
    expect(screen.getByText(/Bearer <token>/)).toBeTruthy();

    // Al ocultarlo el secreto desaparece: no hay forma de volver a verlo.
    fireEvent.click(screen.getByRole("button", { name: t.dismiss }));
    expect(screen.queryByText("rh_pat_supersecret")).toBeNull();
  });

  it("asks for confirmation before revoking and then reloads the list", async () => {
    vi.mocked(adminService.accessTokens)
      .mockResolvedValueOnce([token()])
      .mockResolvedValueOnce([token({ revoked_at: new Date().toISOString() })]);
    vi.mocked(adminService.revokeAccessToken).mockResolvedValue(undefined);
    renderWithIntl(<AdminAccessTokens />);

    const row = (await screen.findByText("Portatil")).closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: /Portatil/ }));
    expect(adminService.revokeAccessToken).not.toHaveBeenCalled();

    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: t.confirm }));

    await waitFor(() => expect(screen.getByText(t.status.revoked)).toBeTruthy());
    expect(adminService.revokeAccessToken).toHaveBeenCalledWith("tok-1", "es");
  });

  it("translates the token limit with its maximum", async () => {
    const { ApiError } = await vi.importActual<typeof import("@/services/api")>("@/services/api");
    vi.mocked(adminService.accessTokens).mockResolvedValue([]);
    vi.mocked(adminService.createAccessToken).mockRejectedValue(
      new ApiError(409, { code: "ACCESS_TOKEN_LIMIT", message: "x", details: { max: 10 } }),
    );
    renderWithIntl(<AdminAccessTokens />);
    await screen.findByText(t.empty);

    fireEvent.change(screen.getByLabelText(label(t.nameLabel)), { target: { value: "Otro" } });
    fireEvent.click(screen.getByRole("button", { name: t.create }));

    expect(
      await screen.findByText(messages.errors.ACCESS_TOKEN_LIMIT.replace("{max}", "10")),
    ).toBeTruthy();
  });
});
