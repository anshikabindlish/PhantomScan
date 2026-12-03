import type { ScanStatus } from '../lib/api';

type Props = { status: ScanStatus };

const STATUS_MAP: Record<ScanStatus, { label: string; cls: string }> = {
  signed_ok: { label: 'Sealed', cls: 'bg-green-100 text-green-800' },
  signed_tampered: { label: 'Tampered', cls: 'bg-red-100 text-red-800' },
  unsigned: { label: 'Unsigned', cls: 'bg-amber-100 text-amber-800' },
};

export function StatusBadge({ status }: Props) {
  const { label, cls } = STATUS_MAP[status];
  return (
    <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${cls}`}>
      {label}
    </span>
  );
}
