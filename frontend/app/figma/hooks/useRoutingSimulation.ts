'use client';

import { useCallback, useEffect, useState } from 'react';

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? 'http://127.0.0.1:8000';

export interface RoutingHospitalCoordinate {
  hospital: string;
  lat: number;
  lng: number;
  district: string;
  nameZh: string;
}

export interface RoutingAmbulance {
  ambulance_id: string;
  lat: number;
  lng: number;
  occupied: boolean;
}

export interface RoutingPatientCall {
  patient_id: string;
  lat: number;
  lng: number;
  severity: number;
  complaint: string;
  call_time: string;
}

export interface RoutingAssignment {
  patient_id: string;
  severity: number;
  complaint: string;
  call_time: string;
  ambulance_id: string;
  hospital: string;
  ambulance_to_patient_minutes: number;
  patient_to_hospital_minutes: number;
  current_pressure_state: string;
  predicted_pressure_state_1h: string;
  predicted_pressure_state_3h: string;
  current_pressure_score: number;
  predicted_pressure_score_1h: number;
  predicted_pressure_score_3h: number;
  total_cost: number;
  reason: string;
}

export interface RoutingBundle {
  simulation: true;
  generated_at_utc?: string;
  seed?: number;
  speed_kmh?: number;
  max_severity_5_hospital_travel_minutes?: number;
  bounding_box?: {
    min_lat: number;
    max_lat: number;
    min_lng: number;
    max_lng: number;
  };
  scenario_start_time?: string;
  hospitals: RoutingHospitalCoordinate[];
  ambulances: RoutingAmbulance[];
  patients: RoutingPatientCall[];
  assignments: RoutingAssignment[];
  unassigned_patients: Array<Record<string, unknown>>;
  summary: {
    patients: number;
    ambulances: number;
    assigned: number;
    unassigned: number;
    average_ambulance_to_patient_minutes: number | null;
    average_patient_to_hospital_minutes: number | null;
    average_pressure_score: number | null;
  };
}

interface RunSimulationInput {
  ambulances?: number;
  patients?: number;
  seed?: number;
}

export function useRoutingSimulation() {
  const [data, setData] = useState<RoutingBundle | null>(null);
  const [loading, setLoading] = useState(true);
  const [isRunning, setIsRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [runNonce, setRunNonce] = useState(0);

  const refresh = useCallback(async () => {
    try {
      const response = await fetch(`${API_BASE}/routing/coordinates`, { cache: 'no-store' });
      if (response.status === 503) {
        setData(null);
        setError(null);
        return;
      }
      if (!response.ok) throw new Error(`Backend ${response.status}: ${response.statusText}`);
      const payload = await response.json() as RoutingBundle;
      setData(payload);
      setError(null);
    } catch (err) {
      setError(String((err as Error)?.message ?? err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const runSimulation = useCallback(async (input?: RunSimulationInput) => {
    setIsRunning(true);
    setError(null);
    try {
      const response = await fetch(`${API_BASE}/routing/simulate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ambulances: input?.ambulances ?? 20,
          patients: input?.patients ?? 10,
          ...(input?.seed !== undefined ? { seed: input.seed } : {}),
        }),
      });
      if (!response.ok) throw new Error(`Backend ${response.status}: ${response.statusText}`);
      const payload = await response.json() as RoutingBundle;
      setData(payload);
      setRunNonce((value) => value + 1);
      return payload;
    } catch (err) {
      setError(String((err as Error)?.message ?? err));
      throw err;
    } finally {
      setIsRunning(false);
      setLoading(false);
    }
  }, []);

  return { data, loading, isRunning, error, runNonce, refresh, runSimulation };
}
