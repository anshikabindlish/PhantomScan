'use client';

/**
 * CentrePanel — Phase B implementation.
 *
 * Task 12.4: Removes the Phase A placeholder and wires in VolumeViewer and
 * SliceViewers, loaded client-side only via next/dynamic with ssr: false.
 *
 * Requirements: 5.1, 7.1, 7.3
 */

import dynamic from 'next/dynamic';
import { volumeUrl } from '../lib/api';

// Load VTK.js components client-side only (they use browser WebGL APIs).
const VolumeViewer = dynamic(
  () => import('./VolumeViewer').then((m) => ({ default: m.VolumeViewer })),
  { ssr: false },
);

const SliceViewers = dynamic(
  () => import('./SliceViewers').then((m) => ({ default: m.SliceViewers })),
  { ssr: false },
);

type Props = {
  id: string;
  maskUrl: string | null;
  activeSliceIndex: number;
  onSliceChange: (index: number) => void;
};

export function CentrePanel({
  id,
  maskUrl,
  activeSliceIndex,
  onSliceChange: _onSliceChange,
}: Props) {
  const url = volumeUrl(id);

  return (
    <div className="grid grid-cols-2 gap-2 h-full min-h-64">
      {/* 3D volume viewer — left half */}
      <div className="rounded-lg overflow-hidden border border-gray-700 h-full min-h-64">
        <VolumeViewer id={id} volumeUrl={url} maskUrl={maskUrl} />
      </div>

      {/* Orthogonal slice viewers — right half */}
      <div className="rounded-lg overflow-hidden border border-gray-700 h-full min-h-64">
        <SliceViewers volumeUrl={url} activeSliceIndex={activeSliceIndex} />
      </div>
    </div>
  );
}
