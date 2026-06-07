import React, { useState } from 'react';
import { ChevronUp, ChevronDown, Activity, TrendingUp, TrendingDown, Minus } from 'lucide-react';
import { motion, AnimatePresence } from 'motion/react';
import { useForecast, type PressureState } from '../hooks/useForecast';
import { pressureStateColor } from '../pressureDisplay';

const HK = {
  bg:      '#0E141B',
  surface: '#131D27',
  border:  '#1C252E',
  border2: '#26313D',
  red:     '#E60012',
  orange:  '#F39800',
  yellow:  '#FFD100',
  cyan:    '#00A3E0',
  text:    '#CBD5E1',
  muted:   '#475569',
  dim:     '#334155',
};

function mean(vals: number[]): number {
  if (!vals.length) return 0;
  return vals.reduce((a, b) => a + b, 0) / vals.length;
}

function TrendIcon({ delta }: { delta: number }) {
  if (delta > 2)  return <TrendingUp  className="w-3.5 h-3.5" style={{ color: HK.red    }} />;
  if (delta < -2) return <TrendingDown className="w-3.5 h-3.5" style={{ color: HK.cyan   }} />;
  return               <Minus         className="w-3.5 h-3.5" style={{ color: HK.muted  }} />;
}

export default function BottomPanel() {
  const [isExpanded, setIsExpanded]   = useState(false);
  const { data, isRefreshing }        = useForecast(30_000);

  // System-level aggregates
  const hospitals = data?.hospitals ?? [];
  const currentVals = hospitals.map(h => h.current.minutes);
  const meanCurrent = mean(currentVals);

  const stateCounts: Record<PressureState, number> = { low: 0, moderate: 0, high: 0, critical: 0 };
  hospitals.forEach(h => { stateCounts[h.current.state]++; });

  const horizons = data?.horizons ?? [];
  const h1key = horizons.includes('1h') ? '1h' : horizons[1] ?? null;
  const h3key = horizons.includes('3h') ? '3h' : horizons[2] ?? null;

  const meanH1 = h1key ? mean(hospitals.map(h => h.forecasts[h1key]?.predicted_minutes ?? h.current.minutes)) : null;
  const meanH3 = h3key ? mean(hospitals.map(h => h.forecasts[h3key]?.predicted_minutes ?? h.current.minutes)) : null;

  const total = hospitals.length || 1;
  const moderateCount = stateCounts.low + stateCounts.moderate;

  return (
    <div
      className="shrink-0 z-40 relative flex flex-col transition-all duration-300"
      style={{ background: HK.bg, borderTop: `1px solid ${HK.border}`, height: isExpanded ? 148 : 40 }}
    >
      {/* Collapsed bar */}
      <div
        className="h-10 flex items-center justify-between px-4 cursor-pointer select-none"
        style={{ borderBottom: isExpanded ? `1px solid ${HK.border}` : 'none' }}
        onClick={() => setIsExpanded(s => !s)}
      >
        <div className="flex items-center gap-3">
          <Activity className="w-3.5 h-3.5" style={{ color: isRefreshing ? HK.cyan : HK.muted }} />
          <span className="text-[11px] font-semibold uppercase tracking-wider" style={{ color: HK.muted }}>
            A&E System Summary
          </span>
          {data && (
            <span className="text-[10px] font-mono" style={{ color: HK.dim }}>
              {total} hospitals · mean {meanCurrent.toFixed(0)} min ·{' '}
              {horizons.length ? horizons.map(h => `+${h}`).join(' & ') + ' forecast' : 'no forecast horizons'}
            </span>
          )}
        </div>
        <div className="flex items-center gap-3">
          {data && (
            <span className="text-[9px] font-mono" style={{ color: HK.dim }}>
              {data.replay_simulated_time ?? data.source_update_time}
              {' · '}{data.live_source === 'historical-replay' ? 'REPLAY' : 'LIVE'}
            </span>
          )}
          {isExpanded
            ? <ChevronDown className="w-4 h-4" style={{ color: HK.muted }} />
            : <ChevronUp   className="w-4 h-4" style={{ color: HK.muted }} />}
        </div>
      </div>

      {/* Expanded content */}
      <AnimatePresence>
        {isExpanded && (
          <motion.div
            initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
            className="flex flex-1 overflow-hidden"
          >
            {/* Pressure distribution */}
            <div className="flex flex-col justify-center px-5 gap-1.5" style={{ borderRight: `1px solid ${HK.border}`, minWidth: 200 }}>
              <div className="text-[9px] font-semibold uppercase tracking-widest mb-0.5" style={{ color: HK.dim }}>
                Current Pressure Distribution
              </div>
              {[
                { label: 'critical', count: stateCounts.critical, color: pressureStateColor('critical') },
                { label: 'high', count: stateCounts.high, color: pressureStateColor('high') },
                { label: 'moderate', count: moderateCount, color: pressureStateColor('moderate') },
              ].map(({ label, count, color }) => {
                const pct   = (count / total) * 100;
                return (
                  <div key={label} className="flex items-center gap-2">
                    <span className="text-[9px] w-14 text-right font-mono capitalize" style={{ color }}>{label}</span>
                    <div className="flex-1 h-1.5 rounded-full overflow-hidden" style={{ background: HK.border2 }}>
                      <div className="h-full rounded-full transition-all" style={{ width: `${pct}%`, background: color }} />
                    </div>
                    <span className="text-[9px] font-mono w-5" style={{ color: HK.muted }}>{count}</span>
                  </div>
                );
              })}
            </div>

            {/* Mean wait by horizon */}
            <div className="flex items-center gap-6 px-6">
              {[
                { label: 'Now', val: meanCurrent, delta: 0 },
                h1key && meanH1 !== null ? { label: `+${h1key}`, val: meanH1, delta: meanH1 - meanCurrent } : null,
                h3key && meanH3 !== null ? { label: `+${h3key}`, val: meanH3, delta: meanH3 - meanCurrent } : null,
              ].filter(Boolean).map((item, i) => {
                const { label, val, delta } = item!;
                const c = val > 120 ? HK.red : val > 60 ? HK.orange : '#0072CE';
                return (
                  <div key={label} className="flex flex-col items-center gap-1">
                    <span className="text-[9px] uppercase tracking-widest" style={{ color: HK.dim }}>{label}</span>
                    <span className="text-2xl font-mono font-bold leading-none" style={{ color: c }}>{val.toFixed(0)}</span>
                    <span className="text-[9px]" style={{ color: HK.dim }}>min avg</span>
                    {i > 0 && (
                      <div className="flex items-center gap-0.5">
                        <TrendIcon delta={delta} />
                        <span className="text-[9px] font-mono" style={{ color: delta > 2 ? HK.red : delta < -2 ? HK.cyan : HK.muted }}>
                          {delta > 0 ? '+' : ''}{delta.toFixed(0)}m
                        </span>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>

            {/* Target info */}
            <div className="flex flex-col justify-center px-5 ml-auto gap-1" style={{ borderLeft: `1px solid ${HK.border}` }}>
              <div className="text-[9px] font-semibold uppercase tracking-widest" style={{ color: HK.dim }}>Model info</div>
              <div className="text-[9px] font-mono" style={{ color: HK.muted }}>
                Target: t3p95_minutes<br />
                Triage Category 3 · Semi-urgent<br />
                {data?.hospitals[0]?.model ?? '—'}
              </div>
              <div className="text-[9px] mt-1" style={{ color: HK.dim }}>
                ● Historical HK HA data (replay)
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
