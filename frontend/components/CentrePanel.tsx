type Props = {
  activeSliceIndex: number;
  onSliceChange: (index: number) => void;
};

export function CentrePanel({ activeSliceIndex: _activeSliceIndex, onSliceChange: _onSliceChange }: Props) {
  return (
    <div className="flex items-center justify-center h-full min-h-64 rounded-lg border border-dashed border-gray-600 bg-gray-900 text-gray-400">
      <p className="text-sm font-medium">3D Viewer — Phase B</p>
    </div>
  );
}
