'use client';

import { useScans } from '../hooks/useScans';
import { ScanRow } from '../components/ScanRow';
import { ErrorMessage } from '../components/ErrorMessage';

function ScanListSkeleton() {
  return (
    <div className="flex flex-col gap-2">
      {[1, 2, 3].map((n) => (
        <div
          key={n}
          className="h-12 rounded-md bg-gray-200 animate-pulse"
          aria-hidden="true"
        />
      ))}
    </div>
  );
}

export default function Home() {
  const { scans, loading, error, retry } = useScans();

  return (
    <main className="mx-auto w-full max-w-3xl px-4 py-8">
      <h1 className="mb-6 text-2xl font-semibold text-gray-100">CT Scans</h1>
      {loading && <ScanListSkeleton />}
      {error && <ErrorMessage error={error} onRetry={retry} />}
      {scans && (
        <div className="flex flex-col gap-2">
          {scans.map((scan) => (
            <ScanRow key={scan.id} scan={scan} />
          ))}
        </div>
      )}
    </main>
  );
}
