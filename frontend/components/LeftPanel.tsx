import type { IntegrityReport } from '../lib/api';
import { StatusBadge } from './StatusBadge';
import { SliceBar } from './SliceBar';

type Props = {
  report: IntegrityReport;
  sliceCount: number;
  activeIndex: number;
  onSelect: (index: number) => void;
};

export function LeftPanel({ report, sliceCount, activeIndex, onSelect }: Props) {
  const isTampered = report.status === 'signed_tampered';

  return (
    <aside className="flex flex-col gap-4 p-4">
      {/* Overall integrity status */}
      <div>
        <p className="text-xs uppercase tracking-wide text-gray-500 mb-1">
          Integrity status
        </p>
        <StatusBadge status={report.status} />
      </div>

      {/* Checked slices count */}
      <div>
        <p className="text-xs uppercase tracking-wide text-gray-500 mb-1">
          Checked slices
        </p>
        <span className="text-sm font-semibold text-gray-900 dark:text-gray-100">
          {report.seal.checked_slices}
        </span>
      </div>

      {/* Tampered slice list — only when status is signed_tampered */}
      {isTampered && (
        <div>
          <p className="text-xs uppercase tracking-wide text-gray-500 mb-1">
            Tampered slices
          </p>
          {report.seal.tampered_slices.length === 0 ? (
            <p className="text-sm text-gray-500">None recorded</p>
          ) : (
            <ul className="flex flex-wrap gap-1" aria-label="Tampered slice indices">
              {report.seal.tampered_slices.map((idx) => (
                <li key={idx}>
                  <button
                    onClick={() => onSelect(idx)}
                    className="px-1.5 py-0.5 rounded text-xs font-mono bg-red-100 text-red-800
                               hover:bg-red-200 transition-colors"
                    aria-label={`Jump to tampered slice ${idx}`}
                  >
                    {idx}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Slice bar */}
      <div>
        <p className="text-xs uppercase tracking-wide text-gray-500 mb-1">
          Slice navigator
        </p>
        <SliceBar
          sliceCount={sliceCount}
          tamperedSlices={report.seal.tampered_slices}
          suspiciousSlices={report.physics.suspicious_slices}
          activeIndex={activeIndex}
          onSelect={onSelect}
        />
      </div>
    </aside>
  );
}
