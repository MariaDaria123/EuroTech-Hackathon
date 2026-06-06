import React, { useState } from 'react';
import TopNav, { ViewMode } from './TopNav';
import LeftSidebar from './LeftSidebar';
import HKMapPanel from './HKMapPanel';
import BottomPanel from './BottomPanel';

export default function Dashboard() {
  const [viewMode, setViewMode] = useState<ViewMode>('map');

  return (
    <div className="flex flex-col h-screen w-screen overflow-hidden text-slate-200 font-sans" style={{ background: '#0E141B' }}>
      <TopNav viewMode={viewMode} onViewModeChange={setViewMode} />

      <div className="flex flex-1 overflow-hidden relative">
        <LeftSidebar />

        <div className="flex flex-col flex-1 relative overflow-hidden">
          <HKMapPanel tileMode={viewMode === 'street' ? 'satellite' : 'dark'} />
          <BottomPanel />
        </div>
      </div>
    </div>
  );
}
