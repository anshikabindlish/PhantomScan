import Link from 'next/link';
import type { Scan } from '../lib/api';
import { StatusBadge } from './StatusBadge';

type Props = {
  scan: Scan;
};

export function ScanRow({ scan }: Props) {
  return (
    <Link
      href={`/scans/${scan.id}`}
      className="flex items-center justify-between gap-4 rounded-md border border-gray-200
                 bg-white px-4 py-3 text-sm hover:bg-gray-50 transition-colors"
    >
      <span className="font-medium text-gray-900 truncate">{scan.name}</span>
      <span className="shrink-0 text-gray-500">{scan.slices} slices</span>
      <StatusBadge status={scan.status} />
    </Link>
  );
}
