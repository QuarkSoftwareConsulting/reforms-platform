"use client";

/**
 * Tokens personales del admin para conectar un asistente IA al servidor MCP.
 * El secreto recien creado vive solo en este estado: el API no lo vuelve a dar, asi que
 * al recargar la pagina se pierde a proposito.
 */

import { useLocale } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import { useApiError } from "@/hooks/useApiError";
import { adminService } from "@/services/admin.service";
import type { AccessToken, CreatedAccessToken, Locale } from "@/types/api";

export interface AccessTokensState {
  items: AccessToken[];
  loading: boolean;
  error: string | null;
  creating: boolean;
  /** Id del token que se esta revocando, o `null`. */
  revoking: string | null;
  /** El ultimo token creado, con su secreto, hasta que el admin lo oculte. */
  created: CreatedAccessToken | null;
  /** Devuelve `true` si se creo; el error queda en `error`. */
  create: (name: string, expiresInDays: number) => Promise<boolean>;
  revoke: (tokenId: string) => Promise<boolean>;
  dismissCreated: () => void;
}

export function useAccessTokens(): AccessTokensState {
  const locale = useLocale() as Locale;
  const translateError = useApiError();
  const [items, setItems] = useState<AccessToken[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [revoking, setRevoking] = useState<string | null>(null);
  const [created, setCreated] = useState<CreatedAccessToken | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setItems(await adminService.accessTokens(locale));
    } catch (caught) {
      setError(translateError(caught));
    } finally {
      setLoading(false);
    }
  }, [locale, translateError]);

  useEffect(() => {
    void load();
  }, [load]);

  const create = useCallback(
    async (name: string, expiresInDays: number): Promise<boolean> => {
      // Un doble click no crea dos tokens.
      if (creating) return false;
      setCreating(true);
      setError(null);
      try {
        const result = await adminService.createAccessToken(name.trim(), expiresInDays, locale);
        setCreated(result);
        // El nuevo va arriba, como lo ordena el API, sin pedir la lista otra vez.
        setItems((current) => [result.token, ...current]);
        return true;
      } catch (caught) {
        setError(translateError(caught));
        return false;
      } finally {
        setCreating(false);
      }
    },
    [creating, locale, translateError],
  );

  const revoke = useCallback(
    async (tokenId: string): Promise<boolean> => {
      setRevoking(tokenId);
      setError(null);
      try {
        await adminService.revokeAccessToken(tokenId, locale);
        // El 204 no trae la fila: se recarga para tener la fecha de revocacion del servidor.
        await load();
        // Si se revoca el que se acaba de crear, su secreto ya no sirve: se deja de mostrar.
        setCreated((current) => (current?.token.id === tokenId ? null : current));
        return true;
      } catch (caught) {
        setError(translateError(caught));
        return false;
      } finally {
        setRevoking(null);
      }
    },
    [load, locale, translateError],
  );

  const dismissCreated = useCallback(() => setCreated(null), []);

  return { items, loading, error, creating, revoking, created, create, revoke, dismissCreated };
}
