import React, { useState, useEffect } from 'react';
import { ShieldAlert, Activity, Map, Eye, Clock } from 'lucide-react';
import { useForecast } from '../hooks/useForecast';

export type ViewMode = 'map' | 'street';

interface TopNavProps {
  viewMode: ViewMode;
  onViewModeChange: (mode: ViewMode) => void;
}

export default function TopNav({ viewMode, onViewModeChange }: TopNavProps) {
  const { data } = useForecast(30_000);
  const [wallClock, setWallClock] = useState(new Date());

  useEffect(() => {
    const id = setInterval(() => setWallClock(new Date()), 1000);
    return () => clearInterval(id);
  }, []);

  const isReplay   = data?.live_source === 'historical-replay';
  const dataTime   = data?.replay_simulated_time ?? data?.source_update_time ?? null;

  return (
    <div className="h-12 flex items-center justify-between px-4 shrink-0 z-50 relative"
      style={{ background: '#0E141B', borderBottom: '1px solid #1C252E' }}>

      {/* Left — brand */}
      <div className="flex items-center gap-3">
        <ShieldAlert className="w-4 h-4" style={{ color: '#0072CE' }} />
        <span className="font-semibold tracking-tight text-white text-sm">FlowGuard</span>
        <span className="text-[10px] font-medium px-1.5 py-0.5 rounded border"
          style={{ color: '#00A3E0', borderColor: '#00A3E040', background: '#00A3E010' }}>
          Hong Kong A&E
        </span>
        <div className="flex items-center gap-1.5 ml-1" style={{ color: '#00A040' }}>
          <Activity className="w-3 h-3 animate-pulse" />
          <span className="text-[10px] font-medium">{isReplay ? 'Historical Replay' : 'Live Data'}</span>
        </div>
      </div>

      {/* Centre — view mode */}
      <div className="absolute left-1/2 -translate-x-1/2 flex items-center p-0.5 rounded-lg gap-0.5"
        style={{ background: '#131D27', border: '1px solid #26313D' }}>
        <button onClick={() => onViewModeChange('map')}
          className="flex items-center gap-1.5 px-4 py-1.5 rounded-md text-xs font-semibold tracking-wide transition-all"
          style={viewMode === 'map'
            ? { background: '#0072CE', color: '#fff', boxShadow: '0 0 12px #0072CE60' }
            : { background: 'transparent', color: '#64748b' }}>
          <Map className="w-3.5 h-3.5" />
          MAP
        </button>
        <button onClick={() => onViewModeChange('street')}
          className="flex items-center gap-1.5 px-4 py-1.5 rounded-md text-xs font-semibold tracking-wide transition-all"
          style={viewMode === 'street'
            ? { background: '#00A3E0', color: '#fff', boxShadow: '0 0 12px #00A3E060' }
            : { background: 'transparent', color: '#64748b' }}>
          <Eye className="w-3.5 h-3.5" />
          STREET VIEW
        </button>
      </div>

      {/* Right — data timestamp (what the model is "seeing") */}
      <div className="flex items-center gap-2">
        {/* Data / simulated time — primary */}
        {dataTime && (
          <div className="flex items-center gap-1.5 px-3 py-1.5 rounded"
            style={{
              background: isReplay ? '#1a1200' : '#0e1a2e',
              border: `1px solid ${isReplay ? '#F3980040' : '#00A3E040'}`,
            }}>
            <Clock className="w-3 h-3 shrink-0" style={{ color: isReplay ? '#F39800' : '#00A3E0' }} />
            <div className="flex flex-col leading-none">
              <span className="text-[8px] uppercase tracking-widest"
                style={{ color: isReplay ? '#F3980088' : '#00A3E088' }}>
                {isReplay ? 'Simulated' : 'A&E data'}
              </span>
              <span className="text-[11px] font-mono font-semibold"
                style={{ color: isReplay ? '#F39800' : '#00A3E0' }}>
                {dataTime}
              </span>
            </div>
          </div>
        )}

        {/* Wall clock — secondary, small */}
        <div className="text-[10px] font-mono px-2 py-1 rounded"
          style={{ background: '#131D27', border: '1px solid #26313D', color: '#334155' }}>
          {wallClock.toLocaleTimeString('en-HK', { hour12: false, hour: '2-digit', minute: '2-digit' })}
        </div>
      </div>
    </div>
  );
}
