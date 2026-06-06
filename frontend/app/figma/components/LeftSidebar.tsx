import React, { useState } from 'react';
import { Activity, TrendingUp, TrendingDown, Minus, ChevronRight, AlertCircle, Loader2, RefreshCw, Zap } from 'lucide-react';
import { motion, AnimatePresence } from 'motion/react';
import { useForecast, type PressureState } from '../hooks/useForecast';
import { HOSPITAL_LOCATIONS } from '../data/hospitalLocations';

const HK = {
  bg: '#0E141B', surface: '#131D27', border: '#1C252E', border2: '#26313D',
  red: '#E60012', orange: '#F39800', yellow: '#FFD100', cyan: '#00A3E0',
  green: '#00A040', text: '#CBD5E1', muted: '#475569', dim: '#334155',
};

const STATE_COLOR: Record<PressureState, string> = {
  critical: HK.red, high: HK.orange, moderate: HK.yellow, low: HK.cyan,
};

const PRESSURE_ORDER: PressureState[] = ['low', 'moderate', 'high', 'critical'];

function StateBadge({ state }: { state: PressureState }) {
  const c = STATE_COLOR[state];
  return (
    <span className="inline-flex items-center rounded px-1.5 py-0.5 text-[9px] font-bold tracking-wide"
      style={{ background: `${c}20`, border: `1px solid ${c}50`, color: c }}>
      {state.toUpperCase()}
    </span>
  );
}

// Simple direction icon — no minutes, used in collapsed row
function TrendIcon({ trend, size = 14 }: { trend: 'rising' | 'stable' | 'falling'; size?: number }) {
  if (trend === 'rising')  return <TrendingUp  width={size} height={size} style={{ color: HK.red   }} />;
  if (trend === 'falling') return <TrendingDown width={size} height={size} style={{ color: HK.cyan  }} />;
  return                          <Minus        width={size} height={size} style={{ color: HK.muted }} />;
}

// Detailed trend chip — shown only in expanded view
function TrendChip({ trend, delta }: { trend: 'rising' | 'stable' | 'falling'; delta: number }) {
  const cfg: Record<string, { color: string; word: string }> = {
    rising:  { color: HK.red,   word: 'Rising'  },
    falling: { color: HK.cyan,  word: 'Falling' },
    stable:  { color: HK.muted, word: 'Stable'  },
  };
  const { color, word } = cfg[trend];
  const sign = delta > 0 ? '+' : '';
  return (
    <span className="inline-flex items-center gap-1 rounded px-2 py-1 text-[10px] font-semibold"
      style={{ background: `${color}18`, color, border: `1px solid ${color}40` }}>
      <TrendIcon trend={trend} size={12} />
      {word} &nbsp;<span className="font-mono">{sign}{delta.toFixed(0)} min</span>
    </span>
  );
}

function PressureBar({ minutes, state }: { minutes: number; state: PressureState }) {
  return (
    <div className="h-1 rounded-full overflow-hidden flex-1" style={{ background: HK.border2 }}>
      <div className="h-full rounded-full" style={{ width: `${Math.min(100, (minutes / 240) * 100)}%`, background: STATE_COLOR[state] }} />
    </div>
  );
}

function UnavailableBadge() {
  return (
    <span className="text-[9px] font-mono px-1.5 py-0.5 rounded"
      style={{ background: `${HK.dim}40`, border: `1px solid ${HK.dim}`, color: HK.muted }}>
      N/A
    </span>
  );
}

export default function LeftSidebar() {
  const { data, loading, error, isRefreshing, justUpdated, secondsSinceUpdate } = useForecast(30_000);
  const [expanded, setExpanded] = useState<string | null>(null);

  // ── Loading ────────────────────────────────────────────────────────────────
  if (loading) {
    return (
      <div className="w-80 flex flex-col shrink-0 z-40 items-center justify-center"
        style={{ background: HK.bg, borderRight: `1px solid ${HK.border}` }}>
        <Loader2 className="w-6 h-6 animate-spin mb-2" style={{ color: HK.cyan }} />
        <p className="text-[11px]" style={{ color: HK.muted }}>Loading forecasts…</p>
      </div>
    );
  }

  // ── Error ──────────────────────────────────────────────────────────────────
  if (error || !data) {
    return (
      <div className="w-80 flex flex-col shrink-0 z-40 p-4"
        style={{ background: HK.bg, borderRight: `1px solid ${HK.border}` }}>
        <div className="flex items-center gap-2 mb-2" style={{ color: HK.red }}>
          <AlertCircle className="w-4 h-4" />
          <span className="text-xs font-semibold">Forecast unavailable</span>
        </div>
        <p className="text-[10px]" style={{ color: HK.muted }}>{error ?? 'No data.'}</p>
      </div>
    );
  }

  const sorted = [...data.hospitals].sort((a, b) =>
    PRESSURE_ORDER.indexOf(b.current.state) - PRESSURE_ORDER.indexOf(a.current.state)
  );

  const critCount   = data.hospitals.filter(h => h.current.state === 'critical').length;
  const highCount   = data.hospitals.filter(h => h.current.state === 'high').length;
  const stableCount = data.hospitals.length - critCount - highCount;

  const col1Key = data.horizons.find(h => h === '1h') ?? data.horizons[1] ?? data.horizons[0] ?? null;
  const col2Key = data.horizons.find(h => h === '3h') ?? data.horizons[2] ?? null;

  const isReplay = data.live_source === 'historical-replay';
  const displayTime = data.replay_simulated_time ?? data.source_update_time;

  return (
    <div className="w-80 flex flex-col shrink-0 z-40" style={{ background: HK.bg, borderRight: `1px solid ${HK.border}` }}>

      {/* ── New prediction flash ─────────────────────────────────────────── */}
      <AnimatePresence>
        {justUpdated && (
          <motion.div key="flash"
            initial={{ opacity: 0, y: -28, scale: 0.96 }}
            animate={{ opacity: 1, y: 0,   scale: 1 }}
            exit={{ opacity: 0, y: -28, scale: 0.96 }}
            transition={{ type: 'spring', stiffness: 380, damping: 26 }}
            className="flex items-center gap-2 px-4 py-2.5 text-[12px] font-bold"
            style={{ background: `${HK.green}28`, borderBottom: `1px solid ${HK.green}60`, color: HK.green }}>
            <Zap className="w-4 h-4" />
            New prediction loaded
            <span className="ml-auto text-[10px] font-mono" style={{ color: `${HK.green}aa` }}>+15 min step</span>
          </motion.div>
        )}
      </AnimatePresence>

      {/* ── Header ───────────────────────────────────────────────────────── */}
      <div className="p-4" style={{ borderBottom: `1px solid ${HK.border}` }}>
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-1.5">
            <Activity className="w-3.5 h-3.5" style={{ color: HK.muted }} />
            <span className="text-xs font-semibold uppercase tracking-wider" style={{ color: HK.muted }}>
              ED Pressure Forecast
            </span>
          </div>
          <div className="flex items-center gap-2">
            {isRefreshing && <RefreshCw className="w-3 h-3 animate-spin" style={{ color: HK.muted }} />}
            <span className="text-[9px] font-mono font-bold px-1.5 py-0.5 rounded"
              style={{
                background: isReplay ? `${HK.orange}20` : `${HK.cyan}15`,
                color: isReplay ? HK.orange : HK.cyan,
                border: `1px solid ${isReplay ? HK.orange : HK.cyan}40`,
              }}>
              {isReplay ? 'REPLAY' : 'LIVE'}
            </span>
          </div>
        </div>

        {/* Time display — the data timestamp (historical or live) */}
        <div className="rounded-lg px-3 py-2.5 mb-3" style={{ background: HK.surface, border: `1px solid ${HK.border2}` }}>
          <div className="flex items-center justify-between">
            <span className="text-[9px] uppercase tracking-widest" style={{ color: HK.dim }}>
              {isReplay ? 'Simulated time' : 'A&E data as of'}
            </span>
            <span className="text-[12px] font-mono font-bold" style={{ color: HK.text }}>{displayTime}</span>
          </div>
          <div className="flex items-center justify-between mt-1">
            <span className="text-[9px] uppercase tracking-widest" style={{ color: HK.dim }}>
              {isReplay ? 'Historical data' : 'Fetched'}
            </span>
            <span className="text-[9px] font-mono" style={{ color: secondsSinceUpdate < 60 ? HK.cyan : HK.muted }}>
              {secondsSinceUpdate < 60 ? `${secondsSinceUpdate}s ago` : `${Math.floor(secondsSinceUpdate / 60)}m ago`}
            </span>
          </div>
        </div>

        {/* KPI — hospital count by current ED pressure state */}
        <div className="rounded-lg overflow-hidden" style={{ border: `1px solid ${HK.border2}` }}>
          <div className="px-2.5 py-1" style={{ background: HK.surface, borderBottom: `1px solid ${HK.border}` }}>
            <span className="text-[8px] uppercase tracking-widest" style={{ color: HK.dim }}>
              {data.hospitals.length} hospitals · current ED pressure
            </span>
          </div>
          <div className="grid grid-cols-3 divide-x" style={{ borderColor: HK.border2 }}>
            {[
              { val: critCount,   label: 'Critical',  note: '>120 min',  color: HK.red    },
              { val: highCount,   label: 'High',      note: '60–120 min', color: HK.orange },
              { val: stableCount, label: 'Mod / Low', note: '<60 min',   color: HK.cyan   },
            ].map(({ val, label, note, color }) => (
              <div key={label} className="flex flex-col items-center py-2 px-1" style={{ background: HK.surface }}>
                <div className="text-xl font-mono font-bold leading-none" style={{ color }}>{val}</div>
                <div className="text-[9px] font-semibold mt-0.5" style={{ color }}>{label}</div>
                <div className="text-[8px] font-mono mt-0.5" style={{ color: HK.dim }}>{note}</div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* ── Column headers ────────────────────────────────────────────────── */}
      <div className="px-3 py-1.5" style={{ borderBottom: `1px solid ${HK.border}` }}>
        <div className="flex text-[9px] font-semibold uppercase tracking-widest" style={{ color: HK.dim }}>
          <span className="flex-1">Hospital · now</span>
          <span className="w-[60px] text-center">{col1Key ? `+${col1Key}` : '—'}</span>
          <span className="w-[60px] text-center">{col2Key ? `+${col2Key}` : '—'}</span>
          <span className="w-5" />
        </div>
      </div>

      {/* ── Hospital list ─────────────────────────────────────────────────── */}
      <div className="flex-1 overflow-y-auto">
        <div className="p-2 space-y-1">
          {sorted.map(h => {
            const loc    = HOSPITAL_LOCATIONS[h.hospital];
            const isOpen = expanded === h.hospital;
            const c      = STATE_COLOR[h.current.state];
            const f1     = col1Key ? h.forecasts[col1Key] : null;
            const f2     = col2Key ? h.forecasts[col2Key] : null;

            return (
              <motion.div key={h.hospital} layout
                className="rounded-lg overflow-hidden cursor-pointer"
                style={{ background: isOpen ? `${c}0e` : HK.surface, border: `1px solid ${isOpen ? `${c}40` : HK.border2}` }}
                onClick={() => setExpanded(isOpen ? null : h.hospital)}>

                {/* ── Collapsed row ─────────────────────────────────────── */}
                <div className="flex items-start px-3 py-2.5 gap-2">
                  {/* Pressure color bar — full height of row */}
                  <div className="w-1 rounded-full shrink-0 mt-0.5" style={{ background: c, minHeight: 36 }} />

                  {/* Name + state badge (2-line wrap allowed) */}
                  <div className="flex-1 min-w-0">
                    <div className="text-[11px] font-medium leading-snug" style={{ color: HK.text }}>
                      {h.hospital}
                    </div>
                    <div className="mt-1">
                      <StateBadge state={h.current.state} />
                    </div>
                  </div>

                  {/* +1h: trend icon + predicted state label */}
                  <div className="w-[60px] flex flex-col items-center gap-0.5 shrink-0 pt-0.5">
                    {f1
                      ? <>
                          <TrendIcon trend={f1.trend} size={15} />
                          <span className="text-[8px] font-bold leading-tight text-center"
                            style={{ color: STATE_COLOR[f1.predicted_state] }}>
                            {f1.predicted_state === 'moderate' ? 'MOD' : f1.predicted_state.toUpperCase()}
                          </span>
                        </>
                      : <UnavailableBadge />}
                  </div>

                  {/* +3h: trend icon + predicted state label */}
                  <div className="w-[60px] flex flex-col items-center gap-0.5 shrink-0 pt-0.5">
                    {col2Key
                      ? f2
                        ? <>
                            <TrendIcon trend={f2.trend} size={15} />
                            <span className="text-[8px] font-bold leading-tight text-center"
                              style={{ color: STATE_COLOR[f2.predicted_state] }}>
                              {f2.predicted_state === 'moderate' ? 'MOD' : f2.predicted_state.toUpperCase()}
                            </span>
                          </>
                        : <UnavailableBadge />
                      : <span className="text-[9px]" style={{ color: HK.dim }}>—</span>}
                  </div>

                  <ChevronRight className="w-3 h-3 shrink-0 mt-1 transition-transform"
                    style={{ color: HK.dim, transform: isOpen ? 'rotate(90deg)' : 'none' }} />
                </div>

                {/* ── Expanded detail ───────────────────────────────────── */}
                {isOpen && (
                  <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: 'auto' }}
                    className="px-3 pb-3 space-y-3" style={{ borderTop: `1px solid ${HK.border}` }}>

                    {/* Current */}
                    <div className="pt-2.5">
                      <div className="flex items-center justify-between mb-1.5">
                        <span className="text-[9px] uppercase tracking-widest" style={{ color: HK.muted }}>Now</span>
                        <div className="flex items-center gap-1.5">
                          <span className="text-[15px] font-mono font-bold" style={{ color: c }}>
                            {h.current.minutes} min
                          </span>
                          <StateBadge state={h.current.state} />
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        <PressureBar minutes={h.current.minutes} state={h.current.state} />
                        <span className="text-[8px] font-mono shrink-0" style={{ color: HK.dim }}>240m</span>
                      </div>
                      <div className="text-[9px] mt-1" style={{ color: HK.dim }}>
                        Data: {isReplay ? displayTime : (h.current.as_of ? new Date(h.current.as_of).toLocaleTimeString('en-HK', { hour: '2-digit', minute: '2-digit', hour12: false }) : '—')}
                      </div>
                    </div>

                    {/* Forecast rows */}
                    {([
                      { key: col1Key, fh: f1 },
                      { key: col2Key, fh: f2 },
                    ] as const).filter(r => r.key).map(({ key, fh }) => (
                      <div key={String(key)} className="rounded-lg p-2.5" style={{ background: HK.bg }}>
                        <div className="flex items-center justify-between mb-1.5">
                          <span className="text-[9px] uppercase tracking-widest font-semibold" style={{ color: HK.muted }}>
                            +{key} forecast
                          </span>
                          {fh
                            ? <div className="flex items-center gap-1.5">
                                <span className="text-[13px] font-mono font-bold" style={{ color: STATE_COLOR[fh.predicted_state] }}>
                                  {fh.predicted_minutes} min
                                </span>
                                <StateBadge state={fh.predicted_state} />
                              </div>
                            : <UnavailableBadge />}
                        </div>
                        {fh && (
                          <div className="flex items-center gap-2">
                            <TrendChip trend={fh.trend} delta={fh.delta_vs_now_minutes} />
                            <span className="text-[9px] font-mono ml-auto" style={{ color: HK.dim }}>
                              {fh.ci80_lower_minutes}–{fh.ci80_upper_minutes}m CI80
                            </span>
                          </div>
                        )}
                      </div>
                    ))}

                    {/* Model */}
                    <div className="pt-0.5" style={{ borderTop: `1px solid ${HK.border}` }}>
                      {f1?.model_chosen && (
                        <div className="flex justify-between text-[9px]">
                          <span style={{ color: HK.dim }}>Model</span>
                          <span className="font-mono" style={{ color: HK.muted }}>{f1.model_chosen}</span>
                        </div>
                      )}
                      {f1?.model_alt && (
                        <div className="flex justify-between text-[9px] mt-0.5">
                          <span style={{ color: HK.dim }}>Alt (σ={f1.model_alt_std})</span>
                          <span className="font-mono" style={{ color: HK.dim }}>{f1.model_alt}</span>
                        </div>
                      )}
                    </div>
                  </motion.div>
                )}
              </motion.div>
            );
          })}
        </div>
      </div>

      {/* ── Footer ───────────────────────────────────────────────────────── */}
      <div className="px-4 py-2 flex items-center justify-between"
        style={{ borderTop: `1px solid ${HK.border}`, background: HK.bg }}>
        <span className="text-[9px]" style={{ color: HK.dim }}>
          t3p95 · Cat 3 semi-urgent · {data.horizons.map(h => `+${h}`).join(' ')}
        </span>
        <span className="text-[9px] font-mono" style={{ color: HK.dim }}>
          {isReplay ? 'historical' : 'live'} · refresh 30s
        </span>
      </div>
    </div>
  );
}
