'use client';
import { useState, useEffect, useRef, useCallback } from 'react';

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? 'http://127.0.0.1:8000';

export type PressureState = 'low' | 'moderate' | 'high' | 'critical';

export interface ForecastHorizon {
  horizon_minutes: number;
  predicted_minutes: number;
  predicted_state: PressureState;
  delta_vs_now_minutes: number;
  trend: 'rising' | 'stable' | 'falling';
  ci80_lower_minutes: number;
  ci80_upper_minutes: number;
  confidence: 'high' | 'medium' | 'low';
  model_chosen?: string;
  model_chosen_std?: number;
  model_alt?: string;
  model_alt_std?: number;
  predicted_at_hour?: string;  // e.g. "01:45"
  predicted_at_time?: string;  // e.g. "14/10/2025 01:45"
}

export interface HospitalForecast {
  hospital: string;
  current: {
    minutes: number;
    state: PressureState;
    as_of: string;
    anchor_lag_minutes: number | null;
  };
  forecasts: Record<string, ForecastHorizon>;
  model: string | null;
}

export interface ForecastPayload {
  generated_at_utc: string;
  source_update_time: string;
  replay_simulated_time?: string;
  replay_step_index?: number;
  replay_total_steps?: number;
  replay_start_time?: string;
  target: string;
  horizons: string[];
  is_live: boolean;
  live_source: string;
  context_seed: string;
  data_note: string;
  hospitals: HospitalForecast[];
}

export interface ForecastState {
  data: ForecastPayload | null;
  loading: boolean;
  error: string | null;
  isRefreshing: boolean;
  justUpdated: boolean;
  lastFetchedAt: Date | null;
  secondsSinceUpdate: number;
}

export function useForecast(pollIntervalMs = 30_000): ForecastState {
  const [data, setData]               = useState<ForecastPayload | null>(null);
  const [loading, setLoading]         = useState(true);
  const [error, setError]             = useState<string | null>(null);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [justUpdated, setJustUpdated] = useState(false);
  const [lastFetchedAt, setLastFetchedAt] = useState<Date | null>(null);
  const [secondsSinceUpdate, setSecondsSinceUpdate] = useState(0);

  const prevGeneratedAt = useRef<string | null>(null);
  const timerRef        = useRef<ReturnType<typeof setInterval> | null>(null);

  const doFetch = useCallback(async (isFirst: boolean) => {
    if (!isFirst) setIsRefreshing(true);
    try {
      // Append a timestamp query param so HTTP proxies/browsers never serve a cached response
      const r = await fetch(`${API_BASE}/forecast?_t=${Date.now()}`, { cache: 'no-store' });
      if (!r.ok) throw new Error(`Backend ${r.status}: ${r.statusText}`);
      const d = await r.json() as ForecastPayload;
      const now = new Date();
      setLastFetchedAt(now);
      setSecondsSinceUpdate(0);
      if (d.generated_at_utc !== prevGeneratedAt.current) {
        if (prevGeneratedAt.current !== null) {
          setJustUpdated(true);
          setTimeout(() => setJustUpdated(false), 4000);
        }
        prevGeneratedAt.current = d.generated_at_utc;
        setData(d);
        setError(null);
      }
    } catch (e) {
      setError(String((e as Error)?.message ?? e));
    } finally {
      setLoading(false);
      setIsRefreshing(false);
    }
  }, []);

  // Initial fetch + polling
  useEffect(() => {
    doFetch(true);
    const pollId = setInterval(() => doFetch(false), pollIntervalMs);
    return () => clearInterval(pollId);
  }, [doFetch, pollIntervalMs]);

  // Tick "seconds since update" every second
  useEffect(() => {
    timerRef.current = setInterval(() => {
      setSecondsSinceUpdate(s => s + 1);
    }, 1000);
    return () => { if (timerRef.current) clearInterval(timerRef.current); };
  }, []);

  return { data, loading, error, isRefreshing, justUpdated, lastFetchedAt, secondsSinceUpdate };
}
