import React from 'react';
import { ShieldAlert, Activity, Map, Eye, Clock, Hash } from 'lucide-react';
import { useForecast } from '../hooks/useForecast';

export type ViewMode = 'map' | 'street';

interface TopNavProps {
  viewMode: ViewMode;
  onViewModeChange: (mode: ViewMode) => void;
}

export default function TopNav({ viewMode, onViewModeChange }: TopNavProps) {
  const { data } = useForecast(30_000);

  const dataTime   = data?.replay_simulated_time ?? data?.source_update_time ?? null;
  const stepIndex  = data?.replay_step_index;
  const totalSteps = data?.replay_total_steps;

  return (
    <div className="h-12 flex items-center justify-between px-4 shrink-0 z-50 relative"
      style={{ background: '#0E141B', borderBottom: '1px solid #1C252E' }}>

      {/* Left — brand */}
      <div className="flex items-center gap-3 min-w-0">
        <ShieldAlert className="w-4 h-4 shrink-0" style={{ color: '#0072CE' }} />
        <span className="font-semibold tracking-tight text-white text-sm whitespace-nowrap">FlowGuard</span>
        <span className="text-[10px] font-medium px-1.5 py-0.5 rounded border whitespace-nowrap"
          style={{ color: '#00A3E0', borderColor: '#00A3E040', background: '#00A3E010' }}>
          Hong Kong A&E
        </span>
        <div className="hidden sm:flex items-center gap-1.5 ml-1" style={{ color: '#F39800' }}>
          <Activity className="w-3 h-3" />
          <span className="text-[10px] font-medium whitespace-nowrap">Historical Replay</span>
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
          SATELLITE
        </button>
      </div>

      {/* Right — replay timestamp (what the model is currently "seeing") */}
      <div className="flex items-center gap-2 min-w-0">
        {dataTime && (
          <div className="flex items-center gap-1.5 px-3 py-1.5 rounded"
            style={{ background: '#1a1200', border: '1px solid #F3980040' }}>
            <Clock className="w-3 h-3 shrink-0" style={{ color: '#F39800' }} />
            <div className="flex flex-col leading-none">
              <span className="text-[8px] uppercase tracking-widest" style={{ color: '#F3980088' }}>
                Replay time
              </span>
              <span className="text-[11px] font-mono font-semibold" style={{ color: '#F39800' }}>
                {dataTime}
              </span>
            </div>
          </div>
        )}

        {stepIndex !== undefined && (
          <div className="hidden md:flex items-center gap-1 px-2 py-1 rounded"
            style={{ background: '#131D27', border: '1px solid #26313D' }}>
            <Hash className="w-3 h-3" style={{ color: '#475569' }} />
            <span className="text-[10px] font-mono" style={{ color: '#475569' }}>
              {totalSteps ? `${stepIndex}/${totalSteps}` : `step ${stepIndex}`}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
