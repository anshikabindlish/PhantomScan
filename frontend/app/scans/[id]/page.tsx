'use client';

import { useState, use } from 'react';
import { useIntegrity } from '../../../hooks/useIntegrity';
import { CentrePanel } from '../../../components/CentrePanel';
import { ErrorMessage } from '../../../components/ErrorMessage';
import { LeftPanel } from '../../../components/LeftPanel';
import { RightPanel } from '../../../components/RightPanel';

type Props = {
  params: Promise<{ id: string }>;
};

export default function ScanDetailPage({ params }: Props) {
  const { id } = use(params);
  const { report, loading, error, retry } = useIntegrity(id);
  const [activeSliceIndex, setActiveSliceIndex] = useState(0);

  const heading = report?.scan_id ?? (loading ? 'Loading…' : id);

  return (
    <main className="flex flex-col gap-4 p-6 min-h-screen">
      {/* Page heading */}
      <h1 className="text-xl font-semibold text-gray-100">{heading}</h1>

      {/* Error banner — shown above the grid but does not collapse it */}
      {error && (
        <ErrorMessage error={error} onRetry={retry} />
      )}

      {/* Three-column layout */}
      <div className="grid grid-cols-[260px_1fr_280px] gap-4 flex-1">
        {/* Left panel */}
        {loading ? (
          <div className="animate-pulse rounded-lg bg-gray-800 h-96" aria-label="Loading left panel" />
        ) : report ? (
          <LeftPanel
            report={report}
            sliceCount={report.physics.slice_scores.length}
            activeIndex={activeSliceIndex}
            onSelect={setActiveSliceIndex}
          />
        ) : (
          /* Error state: keep column present but empty */
          <div />
        )}

        {/* Centre panel */}
        {loading ? (
          <div className="animate-pulse rounded-lg bg-gray-800 h-96" aria-label="Loading centre panel" />
        ) : (
          <CentrePanel
            id={id}
            maskUrl={report?.mask_url ?? null}
            activeSliceIndex={activeSliceIndex}
            onSliceChange={setActiveSliceIndex}
          />
        )}

        {/* Right panel */}
        {loading ? (
          <div className="animate-pulse rounded-lg bg-gray-800 h-96" aria-label="Loading right panel" />
        ) : report ? (
          <RightPanel report={report} />
        ) : (
          <div />
        )}
      </div>
    </main>
  );
}
