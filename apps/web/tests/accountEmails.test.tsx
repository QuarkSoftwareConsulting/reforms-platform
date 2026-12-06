/**
 * Correos de cuenta: pedir el enlace para restablecer y canjear el codigo que llega.
 *
 * Lo que importa: el aviso de "enviado" es el mismo exista o no la cuenta, el codigo
 * se canjea una sola vez aunque React monte el efecto dos veces, y un enlace roto
 * lleva a pedir otro en vez de dejar al usuario en una pagina muerta.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

let search = "mode=resetPassword&oobCode=abc123";
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

const requestPasswordReset = vi.fn();
vi.mock("@/services/auth.service", () => ({
  authService: { requestPasswordReset: (...args: unknown[]) => requestPasswordReset(...args) },
}));

const checkPasswordResetCode = vi.fn();
const resetPassword = vi.fn();
const confirmEmail = vi.fn();
const authApi = { checkPasswordResetCode, resetPassword, confirmEmail };
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => authApi }));

const { ForgotPasswordForm } = await import("@/components/features/ForgotPasswordForm");
const { AccountActionHandler } = await import("@/components/features/AccountActionHandler");
const { messages, renderWithIntl } = await import("./render");

const forgot = messages.auth.forgot;
const action = messages.accountAction;

beforeEach(() => {
  vi.clearAllMocks();
  search = "mode=resetPassword&oobCode=abc123";
});

describe("ForgotPasswordForm", () => {
  it("asks for the link and confirms without saying whether the account exists", async () => {
    requestPasswordReset.mockResolvedValue(undefined);
    renderWithIntl(<ForgotPasswordForm />);

    await userEvent.type(screen.getByLabelText(new RegExp(forgot.emailLabel)), "ana@example.com");
    await userEvent.click(screen.getByRole("button", { name: forgot.submit }));

    expect(requestPasswordReset).toHaveBeenCalledWith("ana@example.com", "es");
    expect(await screen.findByText(forgot.sentTitle)).toBeTruthy();
    expect(screen.queryByRole("button", { name: forgot.submit })).toBeNull();
  });

  it("shows the translated error and keeps the form when the request fails", async () => {
    const { ApiError } = await import("@/services/api");
    requestPasswordReset.mockRejectedValue(
      new ApiError(429, { code: "TOO_MANY_AUTH_EMAILS", message: "x" }),
    );
    renderWithIntl(<ForgotPasswordForm />);

    await userEvent.type(screen.getByLabelText(new RegExp(forgot.emailLabel)), "ana@example.com");
    await userEvent.click(screen.getByRole("button", { name: forgot.submit }));

    expect(await screen.findByText(messages.errors.TOO_MANY_AUTH_EMAILS)).toBeTruthy();
    expect(screen.getByRole("button", { name: forgot.submit })).toBeTruthy();
  });
});

async function fillPasswords(password: string, confirmation: string) {
  await userEvent.type(screen.getByLabelText(new RegExp(action.newPasswordLabel)), password);
  await userEvent.type(screen.getByLabelText(new RegExp(action.confirmPasswordLabel)), confirmation);
}

describe("AccountActionHandler", () => {
  it("lets the user choose a new password and then points to login", async () => {
    checkPasswordResetCode.mockResolvedValue("ana@example.com");
    resetPassword.mockResolvedValue(undefined);
    renderWithIntl(<AccountActionHandler />);

    expect(await screen.findByText(/ana@example\.com/)).toBeTruthy();
    await fillPasswords("nueva-clave-1", "nueva-clave-1");
    await userEvent.click(screen.getByRole("button", { name: action.resetSubmit }));

    await waitFor(() => expect(resetPassword).toHaveBeenCalledWith("abc123", "nueva-clave-1"));
    expect(await screen.findByText(action.resetDoneTitle)).toBeTruthy();
    expect(screen.getByRole("link", { name: action.goLogin }).getAttribute("href")).toBe(
      "/es/login",
    );
  });

  it("does not save when the two passwords differ and says so", async () => {
    checkPasswordResetCode.mockResolvedValue("ana@example.com");
    renderWithIntl(<AccountActionHandler />);

    await screen.findByText(/ana@example\.com/);
    await fillPasswords("nueva-clave-1", "nueva-clave-2");
    await userEvent.click(screen.getByRole("button", { name: action.resetSubmit }));

    expect(await screen.findByText(action.passwordMismatch)).toBeTruthy();
    expect(resetPassword).not.toHaveBeenCalled();
  });

  it("lets the user see what they type, in both fields, with the eye", async () => {
    checkPasswordResetCode.mockResolvedValue("ana@example.com");
    renderWithIntl(<AccountActionHandler />);

    await screen.findByText(/ana@example\.com/);
    const first = screen.getByLabelText(new RegExp(action.newPasswordLabel));
    const second = screen.getByLabelText(new RegExp(action.confirmPasswordLabel));
    expect(first.getAttribute("type")).toBe("password");
    expect(second.getAttribute("type")).toBe("password");

    await userEvent.click(screen.getByRole("button", { name: action.showPassword }));
    expect(first.getAttribute("type")).toBe("text");
    expect(second.getAttribute("type")).toBe("text");

    await userEvent.click(screen.getByRole("button", { name: action.hidePassword }));
    expect(first.getAttribute("type")).toBe("password");
  });

  it("offers a new link when the reset code is expired or used", async () => {
    checkPasswordResetCode.mockRejectedValue({ code: "auth/expired-action-code" });
    renderWithIntl(<AccountActionHandler />);

    expect(await screen.findByText(action.invalidTitle)).toBeTruthy();
    expect(screen.getByRole("link", { name: action.requestAnother }).getAttribute("href")).toBe(
      "/es/recuperar-contrasena",
    );
  });

  it("confirms the email and redeems the code only once", async () => {
    search = "mode=verifyEmail&oobCode=zzz";
    confirmEmail.mockResolvedValue(undefined);
    const { unmount } = renderWithIntl(<AccountActionHandler />);

    expect(await screen.findByText(action.verifiedTitle)).toBeTruthy();
    expect(confirmEmail).toHaveBeenCalledTimes(1);
    expect(confirmEmail).toHaveBeenCalledWith("zzz");
    unmount();
  });

  it.each(["mode=resetPassword", "oobCode=abc", "mode=otraCosa&oobCode=abc", ""])(
    "treats an incomplete or unknown link (%s) as invalid without calling Firebase",
    (query) => {
      search = query;
      renderWithIntl(<AccountActionHandler />);

      expect(screen.getByText(action.invalidTitle)).toBeTruthy();
      expect(checkPasswordResetCode).not.toHaveBeenCalled();
      expect(confirmEmail).not.toHaveBeenCalled();
    },
  );
});
