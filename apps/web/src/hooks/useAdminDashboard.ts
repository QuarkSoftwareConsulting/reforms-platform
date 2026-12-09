"use client";

/** Metricas acumuladas y actividad diaria del dashboard del admin. */

import { useLocale } from "next-intl";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  dayRangeProblem,
  lastDaysRange,
  todayInMadrid,
  type DayRangeProblem,
} from "@/helpers/date";
import { useApiError } from "@/hooks/useApiError";
import { adminService } from "@/services/admin.service";
import type { AdminMetrics, Locale, MetricsTimeseries } from "@/types/api";

export const RANGE_MODES = ["today", "week", "custom"] as const;
export type RangeMode = (typeof RANGE_MODES)[number];

/** Tope de la API (`MAX_TIMESERIES_DAYS`): mas dias que esto devuelve un 422. */
export const MAX_RANGE_DAYS = 366;

export interface AdminDashboardState {
  metrics: AdminMetrics | null;
  series: MetricsTimeseries | null;
  mode: RangeMode;
  setMode: (mode: RangeMode) => void;
  /** Dias `YYYY-MM-DD` del rango personalizado; vacios mientras el admin no los elige. */
  customFrom: string;
  customTo: string;
  setCustomFrom: (day: string) => void;
  setCustomTo: (day: string) => void;
  /** Hoy en Madrid: el limite superior de los selectores de fecha. */
  today: string;
  /** Por que el rango personalizado no se puede consultar; con uno, no se llama a la API. */
  rangeProblem: DayRangeProblem | null;
  loading: boolean;
  error: string | null;
  reload: () => Promise<void>;
}

export function useAdminDashboard(): AdminDashboardState {
  const locale = useLocale() as Locale;
  const translateError = useApiError();
  const [metrics, setMetrics] = useState<AdminMetrics | null>(null);
  const [series, setSeries] = useState<MetricsTimeseries | null>(null);
  const [mode, setModeState] = useState<RangeMode>("week");
  const [customFrom, setCustomFrom] = useState("");
  const [customTo, setCustomTo] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // Solo cuenta la respuesta de la ultima peticion: al cambiar de rango rapido, una
  // respuesta lenta anterior pintaria otro periodo con el chip del nuevo marcado.
  const latest = useRef(0);

  const today = todayInMadrid();
  const preset = lastDaysRange(mode === "today" ? 1 : 7);
  const from = mode === "custom" ? customFrom : preset.from;
  const to = mode === "custom" ? customTo : preset.to;
  const complete = Boolean(from && to);
  const rangeProblem =
    mode === "custom" && complete ? dayRangeProblem(from, to, today, MAX_RANGE_DAYS) : null;
  const queryable = complete && !rangeProblem;

  const setMode = useCallback(
    (next: RangeMode) => {
      // Al abrir el rango personalizado se parte de la semana: ya hay algo que ajustar.
      if (next === "custom" && !customFrom && !customTo) {
        const week = lastDaysRange(7);
        setCustomFrom(week.from);
        setCustomTo(week.to);
      }
      setModeState(next);
    },
    [customFrom, customTo],
  );

  const reload = useCallback(async () => {
    const request = ++latest.current;
    if (!queryable) {
      // Rango incompleto o no valido: no se pide nada y se descarta lo que viniera de camino.
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [nextMetrics, nextSeries] = await Promise.all([
        adminService.metrics(locale),
        adminService.metricsTimeseries(from, to, locale),
      ]);
      if (request !== latest.current) return;
      setMetrics(nextMetrics);
      setSeries(nextSeries);
    } catch (caught) {
      if (request === latest.current) setError(translateError(caught));
    } finally {
      if (request === latest.current) setLoading(false);
    }
  }, [queryable, from, to, locale, translateError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  return {
    metrics,
    series,
    mode,
    setMode,
    customFrom,
    customTo,
    setCustomFrom,
    setCustomTo,
    today,
    rangeProblem,
    loading,
    error,
    reload,
  };
}
