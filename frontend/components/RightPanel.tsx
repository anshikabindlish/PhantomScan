import type { IntegrityReport } from '../lib/api';
import { PhysicsChart } from './PhysicsChart';

type Props = {
  report: IntegrityReport;
};

const AI_STATUS_LABELS: Record<IntegrityReport['ai']['status'], string> = {
  ok: 'OK',
  experimental: 'Experimental',
  off: 'Off',
};

export function RightPanel({ report }: Props) {
  const { physics, ai } = report;

  return (
    <aside className="flex flex-col gap-6 p-4">
      {/* Physics chart */}
      <div>
        <p className="text-xs uppercase tracking-wide text-gray-500 mb-2">
          Physics scores
        </p>
        <PhysicsChart physics={physics} />
      </div>

      {/* AI results */}
      <div className="flex flex-col gap-3">
        <p className="text-xs uppercase tracking-wide text-gray-500">
          AI analysis
        </p>

        {/* AI status */}
        <div className="flex items-center justify-between">
          <span className="text-sm text-gray-600 dark:text-gray-400">Status</span>
          <span className="text-sm text-gray-900 dark:text-gray-100">
            {AI_STATUS_LABELS[ai.status]}
          </span>
        </div>

        {/* AI score */}
        <div className="flex items-center justify-between">
          <span className="text-sm text-gray-600 dark:text-gray-400">Score</span>
          <span
            className="text-sm font-mono text-gray-900 dark:text-gray-100"
            data-testid="ai-score"
          >
            {ai.score.toFixed(2)}
          </span>
        </div>

        {/* Bounding box — only when non-null */}
        {ai.box !== null && (
          <div>
            <span className="text-sm text-gray-600 dark:text-gray-400 block mb-1">
              Bounding box
            </span>
            <span
              className="text-xs font-mono bg-gray-100 dark:bg-gray-800 text-gray-900
                         dark:text-gray-100 px-2 py-1 rounded block"
              data-testid="bounding-box"
            >
              ({ai.box.i0}, {ai.box.j0}, {ai.box.k0}) → ({ai.box.i1}, {ai.box.j1},{' '}
              {ai.box.k1})
            </span>
          </div>
        )}
      </div>

      {/* Report text */}
      <div>
        <p className="text-xs uppercase tracking-wide text-gray-500 mb-2">
          Report
        </p>
        <p
          className="text-sm text-gray-800 dark:text-gray-200 whitespace-pre-wrap"
          data-testid="report-text"
        >
          {report.report}
        </p>
        <p className="mt-3 text-xs text-gray-400 dark:text-gray-500">
          Research demo. Not for clinical use.
        </p>
      </div>
    </aside>
  );
}
