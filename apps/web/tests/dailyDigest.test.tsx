/**
 * Resumen diario: la casilla de "Mi perfil" y la pagina de baja del enlace del correo.
 *
 * Lo que importa: la casilla nace desactivada (decision D5), muestra las condiciones para
 * recibir el resumen y lo que se elige viaja al API;
 * la baja NO ocurre al abrir la pagina (un escaner de enlaces la abriria), sino al
 * confirmar; y un enlace sin token o manipulado muestra el error sin dar de baja a nadie.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/services/api";
import type { CatalogCategory, Professional } from "@/types/api";

const upsertProfile = vi.fn();
const unsubscribeDailyDigest = vi.fn();
let search = "token=abc.def";
let professional: Partial<Professional> | null = null;

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));
vi.mock("@/services/professional.service", () => ({
  professionalService: {
    upsertProfile: (...args: unknown[]) => upsertProfile(...args),
    submitForReview: vi.fn(),
  },
}));
vi.mock("@/services/notifications.service", () => ({
  notificationsService: {
    unsubscribeDailyDigest: (...args: unknown[]) => unsubscribeDailyDigest(...args),
  },
}));
vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ me: { professional, account: null }, refreshMe: vi.fn() }),
}));
vi.mock("@/hooks/useProfessionalFiles", () => ({
  useProfessionalFiles: () => ({
    uploading: false,
    error: null,
    rejected: null,
    uploadMedia: vi.fn(),
    uploadDocument: vi.fn(),
    removeDocument: vi.fn(),
  }),
}));

const { ProfileForm } = await import("@/components/features/ProfileForm");
const { DigestUnsubscribe } = await import("@/components/features/DigestUnsubscribe");
const { renderWithIntl, messages } = await import("./render");

const t = messages.profile;
const u = messages.digestUnsubscribe;
const CARPENTRY = "3fa85f64-5717-4562-b3fc-2c963f66afa6";

const CATEGORIES: CatalogCategory[] = [
  {
    id: CARPENTRY,
    slug: "carpinteria",
    name: "Carpinteria",
    suggested_lead_price: { amount_cents: 500, currency: "EUR", formatted: "5.00 €" },
    services: [],
  },
];

const checkbox = () => screen.getByRole("checkbox", { name: t.dailyDigestLabel }) as HTMLInputElement;

function savedProfessional(): Partial<Professional> {
  return {
    business_name: "Reformas Lopez",
    phone: "612345678",
    postal_code: "28001",
    service_radius_km: 25,
    categories: [{ id: CARPENTRY, name: "Carpinteria" } as never],
    services: [],
    professional_type: null,
    legal_name: null,
    tax_id: null,
    address: null,
    profile_photo: null,
    logo: null,
    work_photos: [],
    documents: [],
    verification: { status: "incomplete", missing: [] } as never,
    daily_digest_enabled: false,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  search = "token=abc.def";
  professional = null;
});

describe("Mi perfil: casilla del resumen diario", () => {
  it("is labelled as agreed and starts unchecked for a new profile", () => {
    renderWithIntl(<ProfileForm categories={CATEGORIES} />);

    expect(t.dailyDigestLabel).toBe("Recibir el resumen diario de solicitudes nuevas");
    expect(checkbox().checked).toBe(false);
  });

  it("shows the conditions to receive it next to the checkbox", () => {
    renderWithIntl(<ProfileForm categories={CATEGORIES} />);

    expect(screen.getByText(t.dailyDigestConditionsTitle)).toBeTruthy();
    expect(screen.getByText("Tu alta está aprobada.")).toBeTruthy();
    expect(screen.getByText("Tienes saldo disponible.")).toBeTruthy();
    expect(screen.getByText("No tienes deuda pendiente.")).toBeTruthy();
  });

  it("shows the saved choice after a reload", () => {
    professional = savedProfessional();

    renderWithIntl(<ProfileForm categories={CATEGORIES} />);

    expect(checkbox().checked).toBe(false);
  });

  it("does not send the digest choice when the user did not change it", async () => {
    // Pestana abierta antes de darse de baja por el enlace: guardar otra cosa no puede
    // reactivar el resumen con el valor viejo de la casilla.
    professional = { ...savedProfessional(), daily_digest_enabled: true };
    upsertProfile.mockResolvedValue({ verification: { status: "incomplete", missing: ["documents"] } });
    const user = userEvent.setup();
    renderWithIntl(<ProfileForm categories={CATEGORIES} />);

    await user.click(screen.getByRole("button", { name: messages.common.save }));

    await waitFor(() => expect(upsertProfile).toHaveBeenCalledTimes(1));
    expect(upsertProfile.mock.calls[0]?.[0]).not.toHaveProperty("daily_digest_enabled");
  });

  it("sends the digest choice when the user changed it", async () => {
    professional = savedProfessional();
    upsertProfile.mockResolvedValue({ verification: { status: "incomplete", missing: ["documents"] } });
    const user = userEvent.setup();
    renderWithIntl(<ProfileForm categories={CATEGORIES} />);

    await user.click(checkbox());
    await user.click(screen.getByRole("button", { name: messages.common.save }));

    await waitFor(() => expect(upsertProfile).toHaveBeenCalledTimes(1));
    expect(upsertProfile.mock.calls[0]?.[0]).toMatchObject({ daily_digest_enabled: true });
  });


  it("sends the checked choice to the API when saving", async () => {
    upsertProfile.mockResolvedValue({
      verification: { status: "incomplete", missing: ["documents"] },
    });
    const user = userEvent.setup();
    renderWithIntl(<ProfileForm categories={CATEGORIES} />);
    await user.type(screen.getByLabelText(new RegExp(`^${t.businessNameLabel}`)), "Reformas Lopez");
    await user.type(screen.getByLabelText(new RegExp(`^${t.phoneLabel}`)), "612345678");
    await user.type(screen.getByLabelText(new RegExp(`^${t.postalCodeLabel}`)), "28001");
    await user.click(screen.getByRole("checkbox", { name: /Carpinteria/ }));

    await user.click(checkbox());
    await user.click(screen.getByRole("button", { name: t.create }));

    await waitFor(() => expect(upsertProfile).toHaveBeenCalledTimes(1));
    expect(upsertProfile.mock.calls[0]?.[0]).toMatchObject({ daily_digest_enabled: true });
  });
});

describe("Pagina de baja del resumen diario", () => {
  it("does not unsubscribe just by opening the page", () => {
    renderWithIntl(<DigestUnsubscribe />);

    expect(screen.getByRole("button", { name: u.confirm })).toBeTruthy();
    expect(unsubscribeDailyDigest).not.toHaveBeenCalled();
  });

  it("unsubscribes with the token from the link when confirmed", async () => {
    unsubscribeDailyDigest.mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderWithIntl(<DigestUnsubscribe />);

    await user.click(screen.getByRole("button", { name: u.confirm }));

    expect(unsubscribeDailyDigest).toHaveBeenCalledWith("abc.def");
    expect(await screen.findByText(u.doneTitle)).toBeTruthy();
  });

  it("a temporary failure keeps the link usable and lets the professional retry", async () => {
    unsubscribeDailyDigest
      .mockRejectedValueOnce(new ApiError(503, { code: "SERVICE_UNAVAILABLE", message: "x", details: null }))
      .mockResolvedValueOnce(undefined);
    const user = userEvent.setup();
    renderWithIntl(<DigestUnsubscribe />);

    await user.click(screen.getByRole("button", { name: u.confirm }));

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByText(u.invalidTitle)).toBeNull();

    await user.click(screen.getByRole("button", { name: u.confirm }));

    expect(await screen.findByText(u.doneTitle)).toBeTruthy();
    expect(unsubscribeDailyDigest).toHaveBeenCalledTimes(2);
  });

  it("shows the translated error for a tampered token", async () => {
    unsubscribeDailyDigest.mockRejectedValue(
      new ApiError(400, { code: "INVALID_UNSUBSCRIBE_TOKEN", message: "x", details: null }),
    );
    const user = userEvent.setup();
    renderWithIntl(<DigestUnsubscribe />);

    await user.click(screen.getByRole("button", { name: u.confirm }));

    expect(await screen.findByText(u.invalidTitle)).toBeTruthy();
    expect(screen.getByText(messages.errors.INVALID_UNSUBSCRIBE_TOKEN)).toBeTruthy();
  });

  it("a link without a token is invalid and calls nothing", () => {
    search = "";
    renderWithIntl(<DigestUnsubscribe />);

    expect(screen.getByText(u.invalidTitle)).toBeTruthy();
    expect(screen.queryByRole("button", { name: u.confirm })).toBeNull();
    expect(unsubscribeDailyDigest).not.toHaveBeenCalled();
  });
});
