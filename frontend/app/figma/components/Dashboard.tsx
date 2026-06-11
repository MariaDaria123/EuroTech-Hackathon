import React, { useState } from 'react';
import TopNav, { ViewMode } from './TopNav';
import LeftSidebar from './LeftSidebar';
import HKMapPanel from './HKMapPanel';
import BottomPanel from './BottomPanel';

export default function Dashboard() {
  const [viewMode, setViewMode] = useState<ViewMode>('map');

  return (
    // Use 100dvh so this fills exactly the visible viewport on all browsers/OS.
    // w-full avoids the 100vw scrollbar-width trap on Windows (100vw > layout width
    // when a vertical scrollbar is visible, which triggers a horizontal scrollbar).
    <div
      className="flex flex-col overflow-hidden text-slate-200 font-sans"
      style={{ background: '#0E141B', width: '100%', height: '100dvh', minHeight: '100vh' }}
    >
      <TopNav viewMode={viewMode} onViewModeChange={setViewMode} />

      <div className="flex overflow-hidden" style={{ flex: 1, minHeight: 0 }}>
        <LeftSidebar />

        <div className="flex flex-col overflow-hidden" style={{ flex: 1, minWidth: 0, minHeight: 0 }}>
          <HKMapPanel tileMode={viewMode === 'street' ? 'satellite' : 'dark'} />
          <BottomPanel />
        </div>
      </div>
    </div>
  );
}
