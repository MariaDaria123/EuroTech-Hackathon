import React, { useEffect, useRef, useState, useCallback } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { motion, AnimatePresence } from 'motion/react';
import {
  Layers, X, ChevronLeft, ChevronRight, Navigation2,
  Plus, Minus, Eye, Activity,
  Compass, LocateFixed, Flame, Ambulance, Loader2, Route,
} from 'lucide-react';
import { hkAmbulances, hkIncidents, streetViewScenes, type HKIncident, type StreetViewScene } from '../data/hkData';
import { useForecast, type HospitalForecast, type PressureState } from '../hooks/useForecast';
import { useRoutingSimulation, type RoutingAssignment } from '../hooks/useRoutingSimulation';
import { HOSPITAL_LOCATIONS } from '../data/hospitalLocations';
import { pressureStateColor, pressureStateLabel } from '../pressureDisplay';
import { ImageWithFallback } from './figma/ImageWithFallback';

// ─── Design tokens ────────────────────────────────────────────────────────────
const HK = {
  bg:      '#0E141B',
  surface: '#131D27',
  border:  '#1C252E',
  border2: '#26313D',
  red:     '#E60012',
  orange:  '#F39800',
  blue:    '#0072CE',
  green:   '#00A040',
  purple:  '#7A3E9D',
  yellow:  '#FFD100',
  cyan:    '#00A3E0',
  text:    '#CBD5E1',
  muted:   '#475569',
  dim:     '#334155',
};

const STATE_COLOR: Record<PressureState, string> = {
  critical: HK.red,
  high:     HK.orange,
  moderate: HK.blue,
  low:      HK.blue,
};

const SIMULATION_STAGE_MS = {
  show_incidents: 1800,
  show_matching: 3800,
  show_assigned: 6800,
} as const;

const AMBULANCE_TRAVEL_MS = 3000;
const AMBULANCE_TRAVEL_TICK_MS = 100;

interface MapHospital {
  name: string;
  nameZh: string;
  district: string;
  lat: number;
  lng: number;
  forecast: HospitalForecast;
}

// ─── Heatmap field ────────────────────────────────────────────────────────────

function pressureToRGBA(minutes: number): [number, number, number, number] {
  const stops: [number, number, number, number, number][] = [
    [   0,   0, 114, 206, 128 ],
    [  60,   0, 114, 206, 144 ],
    [  90, 243, 152,   0, 152 ],
    [ 120, 243, 152,   0, 160 ],
    [ 180, 230,   0,  18, 168 ],
    [ 240, 230,   0,  18, 176 ],
  ];
  const t = Math.max(0, Math.min(240, minutes));
  for (let i = 0; i < stops.length - 1; i++) {
    const [m0, r0, g0, b0, a0] = stops[i];
    const [m1, r1, g1, b1, a1] = stops[i + 1];
    if (t <= m1) {
      const f = (t - m0) / (m1 - m0);
      return [Math.round(r0 + f * (r1 - r0)), Math.round(g0 + f * (g1 - g0)), Math.round(b0 + f * (b1 - b0)), Math.round(a0 + f * (a1 - a0))];
    }
  }
  return [230, 0, 18, 162];
}

function buildHeatField(
  offscreen: HTMLCanvasElement,
  map: L.Map,
  points: { lat: number; lng: number; minutes: number }[],
) {
  if (points.length === 0) return;
  const FW = offscreen.width, FH = offscreen.height;
  const ctx = offscreen.getContext('2d');
  if (!ctx) return;
  const container = map.getContainer();
  const CW = container.clientWidth, CH = container.clientHeight;
  const pts = points.map(p => {
    const pt = map.latLngToContainerPoint([p.lat, p.lng]);
    return { sx: (pt.x / CW) * FW, sy: (pt.y / CH) * FH, minutes: p.minutes };
  });
  const imgData = ctx.createImageData(FW, FH);
  const POWER = 1.8;
  for (let py = 0; py < FH; py++) {
    for (let px = 0; px < FW; px++) {
      let wSum = 0, vSum = 0;
      for (const p of pts) {
        const dx = px - p.sx, dy = py - p.sy;
        const d2 = dx * dx + dy * dy;
        if (d2 < 0.25) { vSum = p.minutes; wSum = 1; break; }
        const w = 1 / Math.pow(d2, POWER / 2);
        wSum += w; vSum += w * p.minutes;
      }
      const [r, g, b, a] = pressureToRGBA(vSum / wSum);
      const idx = (py * FW + px) * 4;
      imgData.data[idx] = r; imgData.data[idx + 1] = g; imgData.data[idx + 2] = b; imgData.data[idx + 3] = a;
    }
  }
  ctx.putImageData(imgData, 0, 0);
}

// ─── District labels ──────────────────────────────────────────────────────────
const DISTRICTS = [
  { en: 'CENTRAL',          lat: 22.2816, lng: 114.1589, size: 'lg' },
  { en: 'WAN CHAI',         lat: 22.2796, lng: 114.1830, size: 'md' },
  { en: 'TSIM SHA TSUI',    lat: 22.2960, lng: 114.1680, size: 'md' },
  { en: 'MONG KOK',         lat: 22.3220, lng: 114.1694, size: 'md' },
  { en: 'KOWLOON',          lat: 22.3600, lng: 114.1900, size: 'xl' },
  { en: 'HONG KONG ISLAND', lat: 22.2480, lng: 114.1820, size: 'xl' },
  { en: 'SHA TIN',          lat: 22.3830, lng: 114.1880, size: 'sm' },
  { en: 'TUEN MUN',         lat: 22.3900, lng: 113.9700, size: 'sm' },
];

function districtLabelIcon(en: string, size: string) {
  const fs = size === 'xl' ? '11px' : size === 'lg' ? '10px' : size === 'md' ? '9px' : '8px';
  const op = size === 'xl' ? '0.50' : size === 'lg' ? '0.45' : '0.35';
  return L.divIcon({
    className: '',
    iconSize: [120, 18],
    iconAnchor: [60, 9],
    html: `<div style="pointer-events:none;text-align:center;user-select:none;font-size:${fs};font-weight:700;letter-spacing:0.12em;color:rgba(180,210,255,${op});text-shadow:0 1px 4px #000;font-family:Inter,sans-serif;">${en}</div>`,
  });
}

// ─── Map marker icons ─────────────────────────────────────────────────────────
//
// Hospital markers intentionally keep the same size, cross glyph, and glow
// structure so every site reads consistently. Pressure is communicated by
// color, not by changing hospital marker geometry.

function hospitalIcon(state: PressureState, selected: boolean): L.DivIcon {
  const c = STATE_COLOR[state];
  const sel = selected;
  const cfg = {
    outer: 66,
    marker: 34,
    borderWidth: '2.5px',
    svgSize: 15,
    aura: 58,
    bodyStyle: `border-color:${c};background:${HK.surface};box-shadow:0 0 22px ${c}80,0 2px 8px #0009;`,
  };
  const half = cfg.outer / 2;
  const selStyle = sel
    ? `transform:scale(1.18);box-shadow:0 0 0 2px ${c},0 0 26px ${c}95,0 2px 10px #000a !important;`
    : '';

  return L.divIcon({
    className: '',
    iconSize:   [cfg.outer, cfg.outer],
    iconAnchor: [half, half],
    html: `
      <div style="position:relative;width:${cfg.outer}px;height:${cfg.outer}px;display:flex;align-items:center;justify-content:center;">
        <div style="position:absolute;width:${cfg.aura}px;height:${cfg.aura}px;border-radius:50%;
          box-shadow:0 0 24px 10px ${c}48;pointer-events:none;
          animation:fg-aura-breathe 3.2s ease-in-out infinite;"></div>
        <div style="position:absolute;width:${cfg.aura}px;height:${cfg.aura}px;border-radius:50%;
          box-shadow:0 0 16px 6px ${c}30;pointer-events:none;
          animation:fg-aura-expand 3s ease-out infinite;"></div>
        <div style="
          position:relative;z-index:1;
          width:${cfg.marker}px;height:${cfg.marker}px;
          border:${cfg.borderWidth} solid;
          border-radius:50%;
          display:flex;align-items:center;justify-content:center;
          cursor:pointer;transition:transform .15s;
          ${cfg.bodyStyle}
          ${selStyle}
        ">
          <svg width="${cfg.svgSize}" height="${cfg.svgSize}" viewBox="0 0 24 24" fill="none"
               stroke="${c}" stroke-width="2.8" stroke-linecap="round">
            <path d="M12 2v20M2 12h20"/>
          </svg>
        </div>
      </div>`,
  });
}

// ─── Feature flags ────────────────────────────────────────────────────────────
// Set STREET_VIEW_ENABLED = true when connected to real street-level imagery.
// All street-view code is preserved below so it can be re-activated in one change.
const STREET_VIEW_ENABLED = false;

function ambulanceIcon(status: string, selected: boolean) {
  const isAtHospital = status === 'At hospital';
  const c =
    status === 'Available' ? HK.green
      : status === 'En route' ? HK.blue
      : status === 'Transporting' ? HK.purple
      : status === 'At hospital' ? HK.orange
      : HK.muted;
  return L.divIcon({
    className: '',
    iconSize: [20, 20],
    iconAnchor: [10, 10],
    html: `<div style="width:20px;height:20px;background:${isAtHospital ? `${c}18` : HK.surface};border:1.6px solid ${c};border-radius:5px;display:flex;align-items:center;justify-content:center;${selected ? `transform:scale(1.15);box-shadow:0 0 0 2px ${c}40;` : ''}cursor:pointer;box-shadow:${isAtHospital ? `0 0 9px ${c}42` : `0 0 5px ${c}24`};">
      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="${c}" stroke-width="${isAtHospital ? '1.9' : '2.0'}" stroke-linecap="round" stroke-linejoin="round">
        <rect x="1.5" y="4.5" width="13.5" height="10.5" rx="1.8"/>
        <path d="M15 8h3.5l3 3v4H15"/>
        <circle cx="6" cy="17.5" r="1.8"/>
        <circle cx="18.2" cy="17.5" r="1.8"/>
        ${isAtHospital ? `<path d="M8.5 7.4v5.2M5.9 10h5.2" stroke="#F8FAFC" stroke-width="2.4"/>` : ''}
      </svg>
    </div>`,
  });
}

function incidentIcon(severity: string, selected: boolean) {
  const c = severity === 'Critical' ? HK.red : severity === 'High' ? HK.orange : HK.yellow;
  const pulse = severity === 'Critical' ? 'animation:pulse 1.4s infinite;' : '';
  return L.divIcon({
    className: '',
    iconSize: [34, 34],
    iconAnchor: [17, 17],
    html: `<div style="width:34px;height:34px;background:${c}20;border:2px solid ${c};border-radius:50%;display:flex;align-items:center;justify-content:center;${selected ? `transform:scale(1.2);box-shadow:0 0 0 4px ${c}40;` : ''}cursor:pointer;${pulse}box-shadow:0 0 12px ${c}40;">
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#F8FAFC" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
        <circle cx="12" cy="7" r="3.2"/>
        <path d="M6.5 20c0-3.4 2.7-6.2 6-6.2s6 2.8 6 6.2"/>
      </svg>
    </div>`,
  });
}

function simulationSeverityLabel(severity: number): 'Critical' | 'High' | 'Moderate' {
  if (severity >= 5) return 'Critical';
  if (severity >= 4) return 'High';
  return 'Moderate';
}

function assignedAmbulancePosition(
  hospital: { lat: number; lng: number },
  index: number,
  total: number,
): { lat: number; lng: number } {
  const slotsPerRing = 6;
  const ring = Math.floor(index / slotsPerRing);
  const indexInRing = index % slotsPerRing;
  const ringCount = Math.min(slotsPerRing, Math.max(1, total - ring * slotsPerRing));
  const angle = (-Math.PI / 2) + (indexInRing / ringCount) * Math.PI * 2;
  const radius = 0.0032 + ring * 0.0019;
  const latScale = 0.88;

  return {
    lat: hospital.lat + Math.cos(angle) * radius * latScale,
    lng: hospital.lng + Math.sin(angle) * radius,
  };
}

function interpolatePosition(
  start: { lat: number; lng: number },
  end: { lat: number; lng: number },
  progress: number,
): { lat: number; lng: number } {
  return {
    lat: start.lat + (end.lat - start.lat) * progress,
    lng: start.lng + (end.lng - start.lng) * progress,
  };
}

function animatedAmbulancePosition(
  ambulance: { lat: number; lng: number },
  patient: { lat: number; lng: number },
  destination: { lat: number; lng: number },
  progress: number,
): { lat: number; lng: number } {
  const pickupPhaseShare = 0.4;

  if (progress <= pickupPhaseShare) {
    return interpolatePosition(ambulance, patient, progress / pickupPhaseShare);
  }

  return interpolatePosition(
    patient,
    destination,
    (progress - pickupPhaseShare) / (1 - pickupPhaseShare),
  );
}

// ─── Street View helpers — preserved, gated by STREET_VIEW_ENABLED flag ─────────
// Set STREET_VIEW_ENABLED = true to re-activate. Code is active but never called
// while the flag is false, preventing any undefined-variable runtime errors.

function svDotIcon() {
  return L.divIcon({
    className: '',
    iconSize: [18, 18],
    iconAnchor: [9, 9],
    html: `<div style="width:18px;height:18px;background:${HK.cyan};border:2px solid #fff;border-radius:50%;box-shadow:0 0 8px ${HK.cyan}80;cursor:pointer;"></div>`,
  });
}

function nearestScene(lat: number, lng: number): StreetViewScene {
  let best = streetViewScenes[0], d2 = Infinity;
  for (const sv of streetViewScenes) {
    const d = (sv.lat - lat) ** 2 + (sv.lng - lng) ** 2;
    if (d < d2) { d2 = d; best = sv; }
  }
  return best;
}

// ─── Street View panel — preserved, gated by STREET_VIEW_ENABLED ─────────────
function StreetViewPanel({ scene, onClose }: { scene: StreetViewScene; onClose: () => void }) {
  const [idx, setIdx] = useState(0);
  const [fading, setFading] = useState(false);
  const nav = useCallback((dir: 1 | -1) => {
    if (fading) return;
    setFading(true);
    setTimeout(() => { setIdx(i => (i + dir + scene.photos.length) % scene.photos.length); setFading(false); }, 200);
  }, [fading, scene.photos.length]);
  useEffect(() => { setIdx(0); }, [scene.id]);
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === 'ArrowLeft') nav(-1); if (e.key === 'ArrowRight') nav(1); if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', h); return () => window.removeEventListener('keydown', h);
  }, [nav, onClose]);
  const photo = scene.photos[idx];
  return (
    <motion.div initial={{ y: '100%' }} animate={{ y: 0 }} exit={{ y: '100%' }} transition={{ type: 'spring', damping: 30, stiffness: 300 }}
      className="absolute bottom-0 left-0 right-0 z-[2000] flex flex-col" style={{ height: '42%', minHeight: 260 }}>
      <div className="absolute -top-5 left-1/2 -translate-x-1/2 w-24 h-5 flex items-center justify-center">
        <div className="w-10 h-1.5 rounded-full" style={{ background: 'rgba(255,255,255,0.25)' }} />
      </div>
      <div className="relative flex-1 overflow-hidden bg-black">
        <motion.div key={photo.url} initial={{ opacity: 0, scale: 1.04 }} animate={{ opacity: fading ? 0 : 1, scale: fading ? 1.04 : 1 }} transition={{ duration: 0.25 }} className="absolute inset-0">
          <ImageWithFallback src={photo.url} alt={photo.caption} className="w-full h-full object-cover" />
        </motion.div>
        <div className="absolute inset-0 pointer-events-none" style={{ background: 'linear-gradient(to top, rgba(14,20,27,0.9) 0%, rgba(14,20,27,0.1) 40%, rgba(14,20,27,0.25) 100%)' }} />
        <button onClick={onClose} className="absolute top-3 right-3 w-8 h-8 rounded-full flex items-center justify-center z-10" style={{ background: 'rgba(14,20,27,0.7)', border: `1px solid ${HK.border2}`, color: HK.text }}><X className="w-4 h-4" /></button>
        <div className="absolute top-3 left-3 flex items-center gap-2 z-10">
          <div className="flex items-center gap-1 text-[10px] font-bold px-2 py-1 rounded" style={{ background: `${HK.cyan}E0`, color: '#000' }}><Compass className="w-3 h-3" /> {photo.heading}</div>
          <div className="text-[10px] px-2 py-1 rounded" style={{ background: 'rgba(14,20,27,0.7)', border: `1px solid ${HK.border2}`, color: HK.text }}>{scene.district}</div>
        </div>
        <button onClick={() => nav(-1)} className="absolute left-3 top-1/2 -translate-y-1/2 w-9 h-9 rounded-full flex items-center justify-center z-10" style={{ background: 'rgba(14,20,27,0.65)', border: `1px solid ${HK.border2}`, color: HK.text }}><ChevronLeft className="w-5 h-5" /></button>
        <button onClick={() => nav(1)} className="absolute right-3 top-1/2 -translate-y-1/2 w-9 h-9 rounded-full flex items-center justify-center z-10" style={{ background: 'rgba(14,20,27,0.65)', border: `1px solid ${HK.border2}`, color: HK.text }}><ChevronRight className="w-5 h-5" /></button>
        <div className="absolute bottom-0 left-0 right-0 px-4 pb-3 z-10 flex items-end justify-between gap-3">
          <div>
            <p className="font-semibold text-white text-sm">{scene.name}</p>
            <p className="text-[11px]" style={{ color: 'rgba(255,255,255,0.6)' }}>{photo.caption}</p>
          </div>
          <div className="flex gap-1.5 pb-0.5">
            {scene.photos.map((_, i) => (<button key={i} onClick={() => setIdx(i)} className="rounded-full" style={{ width: i === idx ? 20 : 8, height: 8, background: i === idx ? HK.cyan : 'rgba(255,255,255,0.35)' }} />))}
          </div>
        </div>
      </div>
      <div className="px-4 py-2 flex items-center gap-4" style={{ background: `${HK.surface}F5`, borderTop: `1px solid ${HK.border}`, backdropFilter: 'blur(16px)' }}>
        <div className="flex items-center gap-1.5 shrink-0" style={{ color: HK.cyan }}><Eye className="w-3.5 h-3.5" /><span className="text-[11px] font-semibold uppercase tracking-wide">Street View</span></div>
        <div className="h-3 w-px" style={{ background: HK.border2 }} />
        <span className="text-[11px] truncate" style={{ color: HK.muted }}>{scene.nameZh} · {scene.lat.toFixed(4)}°N, {scene.lng.toFixed(4)}°E</span>
        <div className="ml-auto text-[10px] shrink-0" style={{ color: HK.dim }}>{idx + 1}/{scene.photos.length}</div>
      </div>
    </motion.div>
  );
}

// ─── Hospital card (real forecast data) ───────────────────────────────────────
function HospitalCard({ hosp, onClose }: { hosp: MapHospital; onClose: () => void }) {
  const f = hosp.forecast;
  const c = pressureStateColor(f.current.state);
  const horizonKeys = Object.keys(f.forecasts);

  return (
    <motion.div initial={{ opacity: 0, x: 14 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: 14 }}
      className="absolute top-16 right-4 z-[1500] w-72 rounded-xl shadow-2xl overflow-hidden"
      style={{ background: `${HK.surface}F0`, border: `1px solid ${HK.border2}`, backdropFilter: 'blur(20px)' }}>
      <div className="p-4">
        <div className="flex items-start justify-between mb-2">
          <div>
            <h3 className="font-semibold text-sm text-white leading-tight">{hosp.name}</h3>
            <p className="text-[11px] mt-0.5" style={{ color: HK.muted }}>{hosp.district}</p>
          </div>
          <button onClick={onClose} style={{ color: HK.muted }} className="hover:text-white ml-2"><X className="w-4 h-4" /></button>
        </div>

        <div className="inline-flex items-center gap-1.5 text-[10px] font-bold px-2 py-1 rounded border mb-3"
          style={{ color: c, borderColor: `${c}50`, background: `${c}15` }}>
          <Activity className="w-3 h-3" />
          ED Pressure: {pressureStateLabel(f.current.state)}
        </div>

        {/* Current value */}
        <div className="rounded-lg p-3 mb-3" style={{ background: HK.bg }}>
          <div className="text-[9px] uppercase tracking-widest mb-1" style={{ color: HK.muted }}>Current t3p95 Wait</div>
          <div className="text-2xl font-mono font-bold" style={{ color: c }}>{f.current.minutes} min</div>
          <div className="h-1 rounded-full overflow-hidden mt-2" style={{ background: HK.border2 }}>
            <div className="h-full rounded-full" style={{ width: `${Math.min(100, (f.current.minutes / 240) * 100)}%`, background: c }} />
          </div>
        </div>

        {/* Forecast rows */}
        {horizonKeys.length > 0 ? (
          <div className="space-y-2 mb-3">
            {horizonKeys.map(key => {
              const fh = f.forecasts[key];
              const fc = pressureStateColor(fh.predicted_state);
              const trendCfg = {
                rising:  { icon: '↑', color: HK.red,    text: 'Rising'  },
                falling: { icon: '↓', color: '#00A3E0',  text: 'Falling' },
                stable:  { icon: '→', color: HK.muted,  text: 'Stable'  },
              }[fh.trend];
              const sign = fh.delta_vs_now_minutes > 0 ? '+' : '';
              return (
                <div key={key} className="rounded-lg p-2.5" style={{ background: HK.bg }}>
                  <div className="flex items-center justify-between mb-1.5">
                    <span className="text-[9px] uppercase tracking-widest font-semibold" style={{ color: HK.muted }}>
                      +{key}{fh.predicted_at_hour ? <span style={{ color: HK.dim }}> → {fh.predicted_at_hour}</span> : ''}
                    </span>
                    <div className="flex items-center gap-1.5">
                      <span className="text-[12px] font-mono font-bold" style={{ color: fc }}>{fh.predicted_minutes} min</span>
                      <span className="text-[9px] px-1.5 py-0.5 rounded font-bold" style={{ background: `${fc}20`, color: fc }}>{pressureStateLabel(fh.predicted_state)}</span>
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <span className="text-[11px] font-bold" style={{ color: trendCfg.color }}>{trendCfg.icon} {trendCfg.text}</span>
                    <span className="text-[10px] font-mono font-semibold" style={{ color: trendCfg.color }}>
                      {sign}{fh.delta_vs_now_minutes.toFixed(0)} min
                    </span>
                    <span className="text-[9px] font-mono ml-auto" style={{ color: HK.dim }}>
                      {fh.ci80_lower_minutes}–{fh.ci80_upper_minutes}m CI80
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <p className="text-[10px] mb-3" style={{ color: HK.muted }}>No forecast horizons available.</p>
        )}

        <div className="pt-2 flex items-center justify-between" style={{ borderTop: `1px solid ${HK.border}` }}>
          <span className="text-[9px]" style={{ color: HK.dim }}>
            {f.forecasts[horizonKeys[0]]?.model_chosen ?? f.model ?? '—'}
          </span>
          <span className="text-[9px] font-mono" style={{ color: HK.dim }}>
            Data: {f.current.as_of ? new Date(f.current.as_of).toLocaleTimeString('en-HK', { hour: '2-digit', minute: '2-digit' }) : '—'}
          </span>
        </div>
      </div>
    </motion.div>
  );
}

// ─── Incident card ────────────────────────────────────────────────────────────
function IncidentCard({ inc, onClose }: { inc: HKIncident; onClose: () => void }) {
  const c = inc.severity === 'Critical' ? HK.red : inc.severity === 'High' ? HK.orange : HK.yellow;
  return (
    <motion.div initial={{ opacity: 0, x: 14 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: 14 }}
      className="absolute top-16 right-4 z-[1500] w-72 rounded-xl shadow-2xl overflow-hidden"
      style={{ background: `${HK.surface}F0`, border: `1px solid ${HK.border2}`, backdropFilter: 'blur(20px)' }}>
      <div className="p-4">
        <div className="flex items-start justify-between mb-2">
          <div>
            <div className="flex items-center gap-1.5 mb-1">
              <div className="text-[10px] font-bold uppercase tracking-wider" style={{ color: c }}>{inc.severity}</div>
              <span className="text-[8px] px-1 py-0.5 rounded font-mono" style={{ background: `${HK.orange}20`, color: HK.orange, border: `1px solid ${HK.orange}40` }}>SIMULATION</span>
            </div>
            <h3 className="font-semibold text-sm text-white">{inc.type}</h3>
          </div>
          <button onClick={onClose} style={{ color: HK.muted }} className="hover:text-white"><X className="w-4 h-4" /></button>
        </div>
        <div className="flex items-center gap-1.5 text-[11px] mb-3" style={{ color: HK.muted }}><span>📍</span><span>{inc.locationName}</span></div>
        <div className="grid grid-cols-3 gap-2 mb-3">
          {[{ label: 'ID', val: inc.id.split('-')[1] }, { label: 'ETA', val: inc.eta, color: HK.cyan }, { label: 'Age', val: inc.timeSince }].map(({ label, val, color }) => (
            <div key={label} className="rounded-lg p-2 text-center" style={{ background: HK.bg }}>
              <div className="text-[10px] mb-0.5" style={{ color: HK.muted }}>{label}</div>
              <div className="text-[11px] font-mono font-bold" style={{ color: (color as string) || HK.text }}>{val}</div>
            </div>
          ))}
        </div>
        <div className="pt-2 flex items-center gap-2" style={{ borderTop: `1px solid ${HK.border}` }}>
          <span className="text-[10px] font-semibold px-2 py-0.5 rounded" style={{ background: inc.status === 'Dispatched' ? '#0e2a4a' : '#1a1200', color: inc.status === 'Dispatched' ? HK.blue : HK.yellow }}>{inc.status}</span>
          <span className="ml-auto text-[10px]" style={{ color: HK.dim }}>{inc.locationNameZh}</span>
        </div>
      </div>
    </motion.div>
  );
}

// ─── Layer panel ──────────────────────────────────────────────────────────────
interface MapLayers { hospitals: boolean; ambulances: boolean; incidents: boolean; routes: boolean; districtLabels: boolean; }

function LayerPanel({ layers, onChange, onClose }: { layers: MapLayers; onChange: (l: MapLayers) => void; onClose: () => void }) {
  const toggle = (k: keyof MapLayers) => onChange({ ...layers, [k]: !layers[k] });
  const items: { key: keyof MapLayers; label: string; color: string }[] = [
    { key: 'hospitals',      label: 'Hospital markers',  color: HK.green },
    { key: 'ambulances',     label: 'Ambulances',        color: HK.blue  },
    { key: 'incidents',      label: 'Patient calls',     color: HK.orange },
    { key: 'routes',         label: 'Routes',            color: HK.yellow },
    { key: 'districtLabels', label: 'District labels',   color: HK.cyan  },
  ];
  return (
    <motion.div initial={{ opacity: 0, scale: 0.95, y: -8 }} animate={{ opacity: 1, scale: 1, y: 0 }} exit={{ opacity: 0, scale: 0.95, y: -8 }}
      className="absolute top-14 right-4 z-[1500] rounded-xl shadow-2xl overflow-hidden" style={{ width: 248, background: `${HK.surface}F5`, border: `1px solid ${HK.border2}`, backdropFilter: 'blur(20px)' }}>
      <div className="flex items-center justify-between px-3 py-2.5" style={{ borderBottom: `1px solid ${HK.border}` }}>
        <span className="text-[10px] font-semibold uppercase tracking-widest" style={{ color: HK.muted }}>Map Layers</span>
        <button onClick={onClose} className="hover:text-white" style={{ color: HK.muted }}><X className="w-3.5 h-3.5" /></button>
      </div>
      <div className="p-2 space-y-0.5">
        {items.map(({ key, label, color }) => (
          <button key={key} onClick={() => toggle(key)} className="w-full flex items-center gap-2.5 px-2 py-2 rounded-lg transition-colors hover:bg-white/5">
            <div className="w-4 h-4 rounded border-2 flex items-center justify-center flex-shrink-0" style={layers[key] ? { background: color, borderColor: color } : { borderColor: HK.dim, background: 'transparent' }}>
              {layers[key] && <svg width="10" height="10" viewBox="0 0 12 12"><path d="M2 6l3 3 5-5" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" fill="none"/></svg>}
            </div>
            <span className="text-xs text-left flex-1" style={{ color: HK.text }}>{label}</span>
          </button>
        ))}
      </div>
    </motion.div>
  );
}

// ─── Tile configs ─────────────────────────────────────────────────────────────
const TILES = {
  dark: {
    url: 'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png',
    options: { subdomains: 'abcd', maxZoom: 20, minZoom: 9 },
    attribution: '© <a href="https://carto.com" style="color:#334155">CARTO</a> © <a href="https://openstreetmap.org" style="color:#334155">OSM</a>',
    overlay: null as string | null,
  },
  satellite: {
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    options: { maxZoom: 20, minZoom: 9, attribution: '' },
    attribution: '© <a href="https://www.esri.com" style="color:#555">Esri</a>, Maxar',
    overlay: 'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}' as string | null,
  },
};

// ─── Main component ───────────────────────────────────────────────────────────
interface HKMapPanelProps { tileMode?: 'dark' | 'satellite'; }

export default function HKMapPanel({ tileMode = 'dark' }: HKMapPanelProps) {
  const { data: forecast, justUpdated, secondsSinceUpdate } = useForecast(30_000);
  const routingSimulation = useRoutingSimulation();
  const [simulationPhase, setSimulationPhase] = useState<'idle' | 'clusters' | 'incidents' | 'matching' | 'assigned'>('idle');

  // Build map hospitals from real forecast + known locations
  const mapHospitals: MapHospital[] = React.useMemo(() => {
    if (!forecast) return [];
    return forecast.hospitals
      .map(f => {
        const loc = HOSPITAL_LOCATIONS[f.hospital];
        if (!loc) return null;
        return { name: f.hospital, nameZh: loc.nameZh, district: loc.district, lat: loc.lat, lng: loc.lng, forecast: f };
      })
      .filter(Boolean) as MapHospital[];
  }, [forecast]);

  const simulationHospitalByName = React.useMemo(() => {
    const pairs = (routingSimulation.data?.hospitals ?? []).map((hospital) => [hospital.hospital, hospital] as const);
    return new Map(pairs);
  }, [routingSimulation.data]);

  const simulationPatientById = React.useMemo(() => {
    const pairs = (routingSimulation.data?.patients ?? []).map((patient) => [patient.patient_id, patient] as const);
    return new Map(pairs);
  }, [routingSimulation.data]);

  const simulationAssignmentByAmbulance = React.useMemo(() => {
    const pairs = (routingSimulation.data?.assignments ?? []).map((assignment) => [assignment.ambulance_id, assignment] as const);
    return new Map(pairs);
  }, [routingSimulation.data]);

  const assignedAmbulancePositions = React.useMemo(() => {
    const grouped = new Map<string, RoutingAssignment[]>();

    for (const assignment of routingSimulation.data?.assignments ?? []) {
      const bucket = grouped.get(assignment.hospital) ?? [];
      bucket.push(assignment);
      grouped.set(assignment.hospital, bucket);
    }

    const positions = new Map<string, { lat: number; lng: number }>();
    for (const [hospitalName, assignments] of grouped.entries()) {
      const hospital = simulationHospitalByName.get(hospitalName);
      if (!hospital) continue;
      assignments.forEach((assignment, index) => {
        positions.set(
          assignment.ambulance_id,
          assignedAmbulancePosition(hospital, index, assignments.length),
        );
      });
    }

    return positions;
  }, [routingSimulation.data, simulationHospitalByName]);

  const containerRef   = useRef<HTMLDivElement>(null);
  const mapRef         = useRef<L.Map | null>(null);
  const baseTileRef    = useRef<L.TileLayer | null>(null);
  const overlayTileRef = useRef<L.TileLayer | null>(null);
  const markersRef     = useRef<L.Marker[]>([]);
  const linesRef       = useRef<L.Polyline[]>([]);
  const labelsRef      = useRef<L.Marker[]>([]);

  // Heatmap canvas
  const heatCanvasRef  = useRef<HTMLCanvasElement | null>(null);
  const offscreenRef   = useRef<HTMLCanvasElement | null>(null);
  const fieldDirtyRef  = useRef(true);
  const rafRef         = useRef<number>(0);
  const heatEnabledRef = useRef(true);
  // Ref for latest heatmap points so the RAF closure can read current data
  const heatPointsRef  = useRef<{ lat: number; lng: number; minutes: number }[]>([]);

  type SelKind = { kind: 'hospital'; name: string } | { kind: 'incident'; id: string } | null;
  const [selected, setSelected]       = useState<SelKind>(null);
  const [svScene, setSvScene]         = useState<StreetViewScene | null>(null);
  const [svMode, setSvMode]           = useState(false);
  const [showLayers, setShowLayers]   = useState(false);
  const [layers, setLayers]           = useState<MapLayers>({
    hospitals: true, ambulances: true, incidents: true,
    routes: true, districtLabels: true,
  });
  const [zoom, setZoom]               = useState(13);
  const [ready, setReady]             = useState(false);
  const [simulationVisible, setSimulationVisible] = useState(false);
  const [transportProgress, setTransportProgress] = useState(0);
  const runRequestRef = useRef(0);
  const phaseTimeoutsRef = useRef<number[]>([]);
  const transportTimerRef = useRef<number | null>(null);

  const selectedHosp = selected?.kind === 'hospital' ? mapHospitals.find(h => h.name === selected.name) : null;
  const selectedInc  = selected?.kind === 'incident'  ? hkIncidents.find(i => i.id === selected.id) : null;
  const clearPhaseTimers = useCallback(() => {
    for (const timeout of phaseTimeoutsRef.current) {
      window.clearTimeout(timeout);
    }
    phaseTimeoutsRef.current = [];
  }, []);

  const clearTransportTimer = useCallback(() => {
    if (transportTimerRef.current !== null) {
      window.clearInterval(transportTimerRef.current);
      transportTimerRef.current = null;
    }
  }, []);

  const stopSimulation = useCallback(() => {
    runRequestRef.current += 1;
    clearPhaseTimers();
    clearTransportTimer();
    setSimulationVisible(false);
    setSimulationPhase('idle');
    setTransportProgress(0);
  }, [clearPhaseTimers, clearTransportTimer]);

  const runSimulation = useCallback(async () => {
    const requestId = runRequestRef.current + 1;
    runRequestRef.current = requestId;
    clearPhaseTimers();
    clearTransportTimer();
    setSimulationVisible(false);
    setSimulationPhase('idle');
    setTransportProgress(0);
    try {
      await routingSimulation.runSimulation({ ambulances: 20, patients: 10 });
      if (runRequestRef.current === requestId) {
        setSimulationVisible(true);
        setSimulationPhase('clusters');
        phaseTimeoutsRef.current = [
          window.setTimeout(() => setSimulationPhase('incidents'), SIMULATION_STAGE_MS.show_incidents),
          window.setTimeout(() => setSimulationPhase('matching'), SIMULATION_STAGE_MS.show_matching),
          window.setTimeout(() => setSimulationPhase('assigned'), SIMULATION_STAGE_MS.show_assigned),
        ];
      }
    } catch {
      // The hook already stores the error state for the UI.
    }
  }, [clearPhaseTimers, clearTransportTimer, routingSimulation]);

  useEffect(() => {
    return () => {
      clearPhaseTimers();
      clearTransportTimer();
    };
  }, [clearPhaseTimers, clearTransportTimer]);

  useEffect(() => {
    clearTransportTimer();

    if (simulationPhase !== 'assigned' || !simulationVisible || !routingSimulation.data) {
      if (simulationPhase !== 'assigned') {
        setTransportProgress(0);
      }
      return;
    }

    const startedAt = performance.now();
    setTransportProgress(0);

    transportTimerRef.current = window.setInterval(() => {
      const elapsed = performance.now() - startedAt;
      const nextProgress = Math.min(1, elapsed / AMBULANCE_TRAVEL_MS);
      setTransportProgress(nextProgress);
      if (nextProgress >= 1) {
        clearTransportTimer();
      }
    }, AMBULANCE_TRAVEL_TICK_MS);

    return clearTransportTimer;
  }, [
    clearTransportTimer,
    routingSimulation.data,
    routingSimulation.runNonce,
    simulationPhase,
    simulationVisible,
  ]);

  // Heatmap is always enabled — not a user toggle
  useEffect(() => { heatEnabledRef.current = true; }, []);

  // Inject marker animation keyframes once into <head>
  useEffect(() => {
    if (document.getElementById('fg-pressure-css')) return;
    const s = document.createElement('style');
    s.id = 'fg-pressure-css';
    s.textContent = `
      /* Soft aura breathe — scale gently in/out like a weather-intensity glow */
      @keyframes fg-aura-breathe {
        0%, 100% { opacity: 0.45; transform: scale(0.90); }
        50%       { opacity: 1.00; transform: scale(1.10); }
      }
      /* Expanding wave — diffuse ring grows outward and fades, no hard edge */
      @keyframes fg-aura-expand {
        0%   { opacity: 0.80; transform: scale(0.80); }
        100% { opacity: 0.00; transform: scale(1.85); }
      }
    `;
    document.head.appendChild(s);
  }, []);

  // Update heatmap points whenever forecast changes
  useEffect(() => {
    heatPointsRef.current = mapHospitals.map(h => ({ lat: h.lat, lng: h.lng, minutes: h.forecast.current.minutes }));
    fieldDirtyRef.current = true;
  }, [mapHospitals]);

  // ── Init Leaflet + heatmap canvas ──────────────────────────────────────────
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const map = L.map(containerRef.current, {
      center: [22.3080, 114.1694],
      zoom: 13,
      zoomControl: false,
      attributionControl: false,
    });

    const cfg = TILES.dark;
    baseTileRef.current = L.tileLayer(cfg.url, cfg.options).addTo(map);
    L.control.attribution({ position: 'bottomright', prefix: '' }).addAttribution(cfg.attribution).addTo(map);
    map.on('zoomend', () => setZoom(map.getZoom()));
    mapRef.current = map;

    const canvas = document.createElement('canvas');
    canvas.style.cssText = 'position:absolute;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:250;';
    containerRef.current.appendChild(canvas);
    heatCanvasRef.current = canvas;

    const offscreen = document.createElement('canvas');
    offscreen.width  = 96;
    offscreen.height = 54;
    offscreenRef.current = offscreen;

    const markDirty = () => { fieldDirtyRef.current = true; };
    map.on('moveend zoomend', markDirty);

    function resizeCanvas() {
      if (!containerRef.current || !heatCanvasRef.current) return;
      const { clientWidth: w, clientHeight: h } = containerRef.current;
      heatCanvasRef.current.width  = w;
      heatCanvasRef.current.height = h;
      fieldDirtyRef.current = true;
    }
    resizeCanvas();

    const startTime = performance.now();
    function renderLoop() {
      if (!heatCanvasRef.current || !mapRef.current) { rafRef.current = requestAnimationFrame(renderLoop); return; }
      const ctx = heatCanvasRef.current.getContext('2d')!;
      const { width: W, height: H } = heatCanvasRef.current;
      ctx.clearRect(0, 0, W, H);

      if (heatEnabledRef.current && offscreenRef.current) {
        if (fieldDirtyRef.current && heatPointsRef.current.length > 0) {
          buildHeatField(offscreenRef.current, mapRef.current, heatPointsRef.current);
          fieldDirtyRef.current = false;
        }
        if (!fieldDirtyRef.current) {
          const t = (performance.now() - startTime) / 1000;
          const pulse = 0.88 + 0.12 * Math.sin(t * 1.05);
          ctx.globalAlpha = pulse;
          ctx.imageSmoothingEnabled = true;
          ctx.imageSmoothingQuality = 'high';
          ctx.drawImage(offscreenRef.current, 0, 0, W, H);
          ctx.globalAlpha = 1;
        }
      }

      rafRef.current = requestAnimationFrame(renderLoop);
    }
    rafRef.current = requestAnimationFrame(renderLoop);

    const ro = new ResizeObserver(resizeCanvas);
    ro.observe(containerRef.current);
    setReady(true);

    return () => {
      cancelAnimationFrame(rafRef.current);
      ro.disconnect();
      canvas.remove();
      heatCanvasRef.current = null;
      offscreenRef.current  = null;
      map.off('moveend zoomend', markDirty);
      map.remove();
      mapRef.current = null;
    };
  }, []);

  // ── Swap tile layers ───────────────────────────────────────────────────────
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const cfg = TILES[tileMode];
    if (baseTileRef.current)    { map.removeLayer(baseTileRef.current);    baseTileRef.current    = null; }
    if (overlayTileRef.current) { map.removeLayer(overlayTileRef.current); overlayTileRef.current = null; }
    baseTileRef.current = L.tileLayer(cfg.url, cfg.options).addTo(map);
    baseTileRef.current.setZIndex(0);
    if (cfg.overlay) {
      overlayTileRef.current = L.tileLayer(cfg.overlay, { maxZoom: 20, opacity: 0.85 }).addTo(map);
      overlayTileRef.current.setZIndex(1);
    }
  }, [tileMode, ready]);

  // ── Render markers ─────────────────────────────────────────────────────────
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    markersRef.current.forEach(m => m.remove()); markersRef.current = [];
    linesRef.current.forEach(l => l.remove());   linesRef.current   = [];

    if (layers.hospitals) {
      for (const h of mapHospitals) {
        const sel = selected?.kind === 'hospital' && selected.name === h.name;
        markersRef.current.push(
          L.marker([h.lat, h.lng], {
            icon: hospitalIcon(h.forecast.current.state, sel),
            zIndexOffset: sel ? 1040 : 980,
          })
            .addTo(map)
            .on('click', () => setSelected(s => s?.kind === 'hospital' && s.name === h.name ? null : { kind: 'hospital', name: h.name }))
        );
      }
    }
    if (layers.ambulances && simulationVisible && routingSimulation.data) {
      for (const ambulance of routingSimulation.data.ambulances) {
        const assignment = simulationAssignmentByAmbulance.get(ambulance.ambulance_id);
        const patient = assignment ? simulationPatientById.get(assignment.patient_id) : null;
        const parkedPosition = assignment ? assignedAmbulancePositions.get(ambulance.ambulance_id) : null;
        const isTransporting = Boolean(
          assignment &&
          patient &&
          parkedPosition &&
          simulationPhase === 'assigned' &&
          transportProgress < 1,
        );
        const status = !assignment
          ? 'Available'
          : isTransporting
            ? 'Transporting'
            : simulationPhase === 'assigned'
            ? 'At hospital'
            : simulationPhase === 'matching'
              ? 'En route'
              : 'Available';
        const animatedPosition = assignment && patient && parkedPosition && simulationPhase === 'assigned'
          ? animatedAmbulancePosition(ambulance, patient, parkedPosition, transportProgress)
          : null;
        const lat = animatedPosition?.lat ?? ambulance.lat;
        const lng = animatedPosition?.lng ?? ambulance.lng;
        markersRef.current.push(
          L.marker([lat, lng], {
            icon: ambulanceIcon(status, false),
            zIndexOffset: simulationPhase === 'assigned' ? 760 : 360,
          })
            .addTo(map)
            .bindTooltip(`${ambulance.ambulance_id} · ${status}`, { direction: 'top', offset: [0, -10] })
        );
      }
    }

    if (layers.incidents && simulationVisible && routingSimulation.data && simulationPhase !== 'clusters') {
      for (const patient of routingSimulation.data.patients) {
        const severityLabel = simulationSeverityLabel(patient.severity);
        markersRef.current.push(
          L.marker([patient.lat, patient.lng], {
            icon: incidentIcon(severityLabel, false),
            zIndexOffset: 280,
          })
            .addTo(map)
            .bindTooltip(`${patient.patient_id} · severity ${patient.severity} · ${patient.complaint}`, { direction: 'top', offset: [0, -10] })
        );
      }
    }

    if (layers.routes && simulationVisible && routingSimulation.data && (simulationPhase === 'matching' || simulationPhase === 'assigned')) {
      for (const assignment of routingSimulation.data.assignments) {
        const ambulance = routingSimulation.data.ambulances.find((item) => item.ambulance_id === assignment.ambulance_id);
        const patient = simulationPatientById.get(assignment.patient_id);
        const hospital = simulationHospitalByName.get(assignment.hospital);
        if (!ambulance || !patient || !hospital) continue;

        linesRef.current.push(
          L.polyline(
            [[ambulance.lat, ambulance.lng], [patient.lat, patient.lng]],
            {
              color: assignment.severity >= 4 ? HK.blue : '#93C5FD',
              weight: assignment.severity >= 4 ? 2.5 : 2,
              opacity: simulationPhase === 'matching' ? 0.92 : 0.42,
              dashArray: '6 6',
            }
          ).addTo(map)
        );

        linesRef.current.push(
          L.polyline(
            [[patient.lat, patient.lng], [hospital.lat, hospital.lng]],
            {
              color: pressureStateColor((assignment.predicted_pressure_state_1h as PressureState) ?? 'moderate'),
              weight: assignment.severity >= 4 ? 3.5 : 2.75,
              opacity: simulationPhase === 'matching' ? 0.7 : 0.95,
            }
          ).addTo(map)
        );
      }
    }

    // Street view dots — gated; re-enable by setting STREET_VIEW_ENABLED = true
    if (STREET_VIEW_ENABLED /* && !svMode */) {
      /* for (const sv of streetViewScenes) {
        markersRef.current.push(
          L.marker([sv.lat, sv.lng], { icon: svDotIcon(), zIndexOffset: 200 })
            .addTo(map)
            .on('click', (e) => { L.DomEvent.stopPropagation(e); setSvScene(sv); })
        );
      } */
    }
  }, [
    ready,
    layers.hospitals,
    layers.ambulances,
    layers.incidents,
    layers.routes,
    selected,
    mapHospitals,
    routingSimulation.data,
    assignedAmbulancePositions,
    simulationAssignmentByAmbulance,
    simulationHospitalByName,
    simulationPatientById,
    simulationPhase,
    simulationVisible,
    transportProgress,
  ]);

  // ── District labels ────────────────────────────────────────────────────────
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    labelsRef.current.forEach(m => m.remove()); labelsRef.current = [];
    if (!layers.districtLabels) return;
    for (const d of DISTRICTS) {
      labelsRef.current.push(L.marker([d.lat, d.lng], { icon: districtLabelIcon(d.en, d.size), interactive: false, zIndexOffset: 100 }).addTo(map));
    }
  }, [ready, layers.districtLabels]);

  // ── Street view click — disabled (STREET_VIEW_ENABLED = false) ───────────────
  // Re-enable by setting STREET_VIEW_ENABLED = true above.
  /* useEffect(() => {
    if (!STREET_VIEW_ENABLED) return;
    const map = mapRef.current;
    if (!map) return;
    const h = (e: L.LeafletMouseEvent) => { if (svMode) { setSvScene(nearestScene(e.latlng.lat, e.latlng.lng)); setSvMode(false); } };
    map.on('click', h);
    return () => { map.off('click', h); };
  }, [svMode]);
  useEffect(() => {
    if (containerRef.current) containerRef.current.style.cursor = svMode ? 'crosshair' : '';
  }, [svMode]); */

  const flyTo = (lat: number, lng: number, z = 16) => mapRef.current?.flyTo([lat, lng], z, { duration: 1.2 });

  // Pressure summary from real data
  const critCount  = mapHospitals.filter(h => h.forecast.current.state === 'critical').length;
  const highCount  = mapHospitals.filter(h => h.forecast.current.state === 'high').length;
  const stableCount = mapHospitals.length - critCount - highCount;
  const simulationSummary = routingSimulation.data?.summary ?? null;
  const simulationPhaseText =
    simulationPhase === 'clusters' ? 'Staging ambulances'
      : simulationPhase === 'incidents' ? 'Generating incidents'
      : simulationPhase === 'matching' ? 'Matching routes'
      : simulationPhase === 'assigned' ? (transportProgress < 1 ? 'Transporting to hospitals' : 'Simulation active')
      : 'Simulation idle';

  return (
    <div style={{ flex: 1, position: 'relative', overflow: 'hidden', background: HK.bg, minHeight: 0 }}>
      {/* Leaflet canvas */}
      <div ref={containerRef} className="absolute inset-0" style={{ zIndex: 0 }} />

      {/* Top-right toolbar */}
      <div className="absolute top-3 right-4 z-[1000] flex items-center gap-2">
        <button onClick={() => setShowLayers(s => !s)} className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium transition-colors shadow-lg"
          style={showLayers ? { background: `${HK.cyan}30`, border: `1px solid ${HK.cyan}80`, color: HK.cyan, backdropFilter: 'blur(16px)' } : { background: `${HK.surface}E0`, border: `1px solid ${HK.border2}`, color: HK.text, backdropFilter: 'blur(16px)' }}>
          <Layers className="w-4 h-4" /><span>Layers</span>
        </button>
        {/* Street View button — shown only when STREET_VIEW_ENABLED */}
        {STREET_VIEW_ENABLED && (
          <button onClick={() => { setSvMode(m => !m); setSvScene(null); }} className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium transition-colors shadow-lg"
            style={svMode ? { background: HK.cyan, border: `1px solid ${HK.cyan}`, color: '#000', backdropFilter: 'blur(16px)' } : { background: `${HK.surface}E0`, border: `1px solid ${HK.border2}`, color: HK.text, backdropFilter: 'blur(16px)' }}>
            <Eye className="w-4 h-4" /><span>Street View</span>
          </button>
        )}
        {/* Heatmap is always on — not a toggle */}
      </div>

      <AnimatePresence>{showLayers && <LayerPanel layers={layers} onChange={setLayers} onClose={() => setShowLayers(false)} />}</AnimatePresence>
      <AnimatePresence>
        {selectedHosp && !showLayers && <HospitalCard hosp={selectedHosp} onClose={() => setSelected(null)} />}
        {/* Incident card removed — incidents hidden until routing sim is re-enabled */}
      </AnimatePresence>

      {/* Top-left KPI bar (real data) */}
      <div className="absolute top-3 left-4 z-[1000] flex flex-col gap-2" style={{ maxWidth: 260 }}>
        <motion.div
          animate={justUpdated ? { boxShadow: [`0 0 0px #00A3E000`, `0 0 18px #00A3E080`, `0 0 0px #00A3E000`] } : {}}
          transition={{ duration: 1.2 }}
          className="rounded-xl px-3 py-2.5 shadow-lg"
          style={{ background: `${HK.surface}F0`, border: `1px solid ${justUpdated ? HK.cyan : HK.border2}`, backdropFilter: 'blur(16px)', transition: 'border-color 0.4s' }}>
          <div className="flex items-center justify-between mb-2">
            <div className="text-[9px] font-semibold uppercase tracking-widest" style={{ color: HK.cyan }}>Hospitals by ED pressure now</div>
            {forecast && (
              <div className="flex items-center gap-1 text-[8px] font-mono" style={{ color: HK.orange }}>
                <span className="w-1.5 h-1.5 rounded-full inline-block" style={{ background: HK.orange, opacity: 0.8 }} />
                {forecast.replay_step_index
                  ? forecast.replay_total_steps
                    ? `${forecast.replay_step_index}/${forecast.replay_total_steps}`
                    : `Step ${forecast.replay_step_index}`
                  : 'REPLAY'}
              </div>
            )}
          </div>
          <div className="flex items-center gap-3">
            {[
              { val: critCount,   label: 'Critical',  sub: '>120 min wait',  color: HK.red    },
              { val: highCount,   label: 'High',      sub: '60–120 min',     color: HK.orange },
              { val: stableCount, label: 'Moderate',  sub: 'under 60 min',   color: HK.blue   },
            ].map(({ val, label, sub, color }, i) => (
              <React.Fragment key={label}>
                {i > 0 && <div className="h-8 w-px" style={{ background: HK.border2 }} />}
                <div className="text-center">
                  <div className="text-xl font-mono font-bold leading-none" style={{ color }}>{val}</div>
                  <div className="text-[9px] font-semibold mt-0.5 leading-none" style={{ color }}>{label}</div>
                  <div className="text-[8px] font-mono leading-none mt-0.5" style={{ color: HK.dim }}>{sub}</div>
                </div>
              </React.Fragment>
            ))}
          </div>
        </motion.div>

        {/* Replay status chip */}
        {forecast?.replay_simulated_time && (
          <div className="rounded-lg px-2.5 py-1.5 flex items-center justify-between gap-2"
            style={{ background: `${HK.surface}E8`, border: `1px solid ${HK.border2}`, backdropFilter: 'blur(12px)' }}>
            <div className="flex items-center gap-1.5">
              <Flame className="w-3 h-3 shrink-0" style={{ color: HK.orange }} />
              <span className="text-[9px] font-mono font-semibold" style={{ color: HK.orange }}>
                {forecast.replay_simulated_time}
              </span>
            </div>
            <span className="text-[8px] font-mono" style={{ color: HK.dim }}>
              {secondsSinceUpdate < 60 ? `${secondsSinceUpdate}s ago` : `${Math.floor(secondsSinceUpdate / 60)}m ago`}
            </span>
          </div>
        )}

        {/* Hospital list */}
        <div className="rounded-xl shadow-lg overflow-hidden" style={{ background: `${HK.surface}F0`, border: `1px solid ${HK.border2}`, backdropFilter: 'blur(16px)', maxHeight: 220 }}>
          <div className="px-3 py-1.5" style={{ borderBottom: `1px solid ${HK.border}` }}>
            <span className="text-[9px] font-semibold uppercase tracking-widest" style={{ color: HK.muted }}>
              A&E Hospitals ({mapHospitals.length})
            </span>
          </div>
          <div className="overflow-y-auto" style={{ maxHeight: 200 }}>
            {mapHospitals
              .slice()
              .sort((a, b) => b.forecast.current.minutes - a.forecast.current.minutes)
              .map(h => {
                const c = pressureStateColor(h.forecast.current.state);
                return (
                  <button key={h.name} onClick={() => { flyTo(h.lat, h.lng, 16); setSelected({ kind: 'hospital', name: h.name }); }}
                    className="w-full flex items-center gap-2 px-3 py-1.5 text-left transition-colors hover:bg-white/5"
                    style={{ borderBottom: `1px solid ${HK.border}40`, background: selected?.kind === 'hospital' && selected.name === h.name ? '#ffffff08' : 'transparent' }}>
                    <div className="w-2 h-2 rounded-full shrink-0" style={{ background: c, boxShadow: `0 0 5px ${c}90` }} />
                    <span className="text-[11px] flex-1 truncate" style={{ color: HK.text }}>{h.name}</span>
                    <span className="text-[10px] font-mono shrink-0" style={{ color: c }}>{h.forecast.current.minutes}m</span>
                  </button>
                );
              })}
          </div>
        </div>

        <div className="rounded-xl shadow-lg overflow-hidden"
          style={{ background: `${HK.surface}F0`, border: `1px solid ${HK.border2}`, backdropFilter: 'blur(16px)' }}>
          <div className="px-3 py-2" style={{ borderBottom: `1px solid ${HK.border}` }}>
            <div className="flex items-center gap-2">
              <Ambulance className="w-4 h-4" style={{ color: HK.blue }} />
              <span className="text-[9px] font-semibold uppercase tracking-widest" style={{ color: HK.muted }}>
                Ambulance Simulation
              </span>
            </div>
          </div>
          <div className="p-3">
            <div className="flex gap-2">
              <button
                onClick={() => { void runSimulation(); }}
                disabled={routingSimulation.isRunning}
                className="flex-1 flex items-center justify-center gap-2 rounded-lg px-3 py-2.5 text-xs font-semibold transition-colors disabled:opacity-70"
                style={{
                  background: routingSimulation.isRunning ? `${HK.blue}70` : `${HK.blue}`,
                  color: '#F8FAFC',
                  border: `1px solid ${HK.blue}`,
                }}
              >
                {routingSimulation.isRunning ? <Loader2 className="w-4 h-4 animate-spin" /> : <Route className="w-4 h-4" />}
                {routingSimulation.isRunning ? 'Running…' : 'Run Simulation'}
              </button>

              <button
                onClick={stopSimulation}
                disabled={!simulationVisible && !routingSimulation.isRunning}
                className="flex-1 flex items-center justify-center rounded-lg px-3 py-2.5 text-xs font-semibold transition-colors disabled:opacity-50"
                style={{
                  background: `${HK.surface}`,
                  color: simulationVisible || routingSimulation.isRunning ? HK.text : HK.muted,
                  border: `1px solid ${simulationVisible || routingSimulation.isRunning ? HK.border2 : HK.border}`,
                }}
              >
                Stop Simulation
              </button>
            </div>

            {routingSimulation.error && (
              <div className="mt-2 rounded-lg px-2.5 py-2 text-[10px]"
                style={{ background: `${HK.red}15`, border: `1px solid ${HK.red}40`, color: '#FCA5A5' }}>
                {routingSimulation.error}
              </div>
            )}

            {simulationVisible && simulationSummary && (
              <div className="mt-3 rounded-lg p-2.5" style={{ background: HK.bg, border: `1px solid ${HK.border}` }}>
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-[9px] uppercase tracking-widest" style={{ color: HK.dim }}>
                    {simulationPhaseText}
                  </span>
                </div>
                <div className="grid grid-cols-3 gap-2 text-center">
                  <div>
                    <div className="text-sm font-mono font-bold" style={{ color: HK.text }}>{simulationSummary.ambulances}</div>
                    <div className="text-[8px]" style={{ color: HK.dim }}>Ambulances</div>
                  </div>
                  <div>
                    <div className="text-sm font-mono font-bold" style={{ color: HK.text }}>{simulationSummary.patients}</div>
                    <div className="text-[8px]" style={{ color: HK.dim }}>Calls</div>
                  </div>
                  <div>
                    <div className="text-sm font-mono font-bold" style={{ color: HK.green }}>{simulationSummary.assigned}</div>
                    <div className="text-[8px]" style={{ color: HK.dim }}>Assigned</div>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Zoom controls */}
      <div className="absolute right-4 bottom-8 z-[1000] flex flex-col gap-1 items-center">
        {[{ icon: <Plus className="w-4 h-4" />, fn: () => mapRef.current?.zoomIn() },
          { icon: <Minus className="w-4 h-4" />, fn: () => mapRef.current?.zoomOut() },
          { icon: <LocateFixed className="w-4 h-4" />, fn: () => mapRef.current?.flyTo([22.3080, 114.1694], 13, { duration: 1.2 }) },
        ].map((btn, i) => (
          <button key={i} onClick={btn.fn} className="w-9 h-9 rounded-lg flex items-center justify-center transition-colors hover:bg-white/10 shadow-lg"
            style={{ background: `${HK.surface}E8`, border: `1px solid ${HK.border2}`, color: HK.text, backdropFilter: 'blur(12px)' }}>
            {btn.icon}
          </button>
        ))}
        <div className="text-[9px] font-mono mt-0.5" style={{ color: HK.dim }}>z{zoom}</div>
      </div>

      <div className="absolute right-16 bottom-8 z-[1000]">
        <div className="w-9 h-9 rounded-full flex items-center justify-center shadow-lg" style={{ background: `${HK.surface}E8`, border: `1px solid ${HK.border2}`, backdropFilter: 'blur(12px)' }}>
          <Navigation2 className="w-4 h-4" style={{ color: HK.muted }} />
        </div>
      </div>

      {/* Street View active banner — only shown when STREET_VIEW_ENABLED */}
      <AnimatePresence>
        {STREET_VIEW_ENABLED && svMode && (
          <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 8 }}
            className="absolute bottom-8 left-1/2 -translate-x-1/2 z-[1000] flex items-center gap-2.5 px-5 py-2.5 rounded-full shadow-2xl text-sm font-semibold"
            style={{ background: `${HK.cyan}E8`, color: '#000', backdropFilter: 'blur(12px)' }}>
            <Eye className="w-4 h-4" />
            Click anywhere to open Street View
            <button onClick={() => setSvMode(false)} className="ml-1 w-6 h-6 rounded-full flex items-center justify-center" style={{ background: 'rgba(0,0,0,0.2)' }}><X className="w-3.5 h-3.5" /></button>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Heatmap legend — always visible, bottom-right above zoom controls */}
      <div className="absolute bottom-24 right-4 z-[1000] rounded-lg px-3 py-2 shadow-lg"
        style={{ background: `${HK.surface}EE`, border: `1px solid ${HK.border2}`, backdropFilter: 'blur(12px)' }}>
        <div className="text-[8px] uppercase tracking-widest mb-1.5" style={{ color: HK.dim }}>ED pressure heatmap</div>
        <div className="flex items-center gap-2">
          {[
            { label: 'Blue\n<60m',      color: HK.blue },
            { label: 'Orange\n60–120m', color: HK.orange },
            { label: 'Red\n>120m',      color: HK.red },
          ].map(({ label, color }) => (
            <div key={label} className="flex flex-col items-center gap-1">
              <div className="w-4 h-4 rounded" style={{ background: color, opacity: 0.85 }} />
              {label.split('\n').map((line, i) => (
                <span key={i} className="text-[7px] font-mono text-center leading-none" style={{ color: i === 0 ? color : HK.dim }}>{line}</span>
              ))}
            </div>
          ))}
        </div>
      </div>

      <div className="absolute bottom-1 left-1/2 -translate-x-1/2 z-[1000] text-[9px] pointer-events-none" style={{ color: HK.dim }}>
        © OpenStreetMap contributors · CartoDB
      </div>

      {/* StreetViewPanel — only mounts when STREET_VIEW_ENABLED */}
      <AnimatePresence>{STREET_VIEW_ENABLED && svScene && <StreetViewPanel scene={svScene} onClose={() => setSvScene(null)} />}</AnimatePresence>
    </div>
  );
}
