import type { PressureState } from './hooks/useForecast';

export type DisplayPressureState = 'moderate' | 'high' | 'critical';

export const DISPLAY_PRESSURE_ORDER: DisplayPressureState[] = ['moderate', 'high', 'critical'];

export const DISPLAY_PRESSURE_COLOR: Record<DisplayPressureState, string> = {
  moderate: '#0072CE',
  high: '#F39800',
  critical: '#E60012',
};

const DISPLAY_PRESSURE_LABEL: Record<DisplayPressureState, string> = {
  moderate: 'MODERATE',
  high: 'HIGH',
  critical: 'CRITICAL',
};

const DISPLAY_PRESSURE_SHORT_LABEL: Record<DisplayPressureState, string> = {
  moderate: 'MOD',
  high: 'HIGH',
  critical: 'CRIT',
};

export function normalizePressureState(state: PressureState): DisplayPressureState {
  if (state === 'critical' || state === 'high') return state;
  return 'moderate';
}

export function pressureStateColor(state: PressureState): string {
  return DISPLAY_PRESSURE_COLOR[normalizePressureState(state)];
}

export function pressureStateLabel(state: PressureState): string {
  return DISPLAY_PRESSURE_LABEL[normalizePressureState(state)];
}

export function pressureStateShortLabel(state: PressureState): string {
  return DISPLAY_PRESSURE_SHORT_LABEL[normalizePressureState(state)];
}

export function pressureStateRank(state: PressureState): number {
  return DISPLAY_PRESSURE_ORDER.indexOf(normalizePressureState(state));
}
