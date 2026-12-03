import { KeyboardEvent } from "react";

type Props = {
  sliceCount: number;
  tamperedSlices: number[];
  suspiciousSlices: number[];
  activeIndex: number;
  onSelect: (index: number) => void;
};

export function SliceBar({
  sliceCount,
  tamperedSlices,
  suspiciousSlices,
  activeIndex,
  onSelect,
}: Props) {
  const tamperedSet = new Set(tamperedSlices);
  const suspiciousSet = new Set(suspiciousSlices);

  function colourClass(index: number): string {
    if (tamperedSet.has(index)) return "bg-red-500";
    if (suspiciousSet.has(index)) return "bg-amber-400";
    return "bg-gray-700";
  }

  function tooltipLabel(index: number): string {
    if (tamperedSet.has(index)) return `Slice ${index}: tampered`;
    if (suspiciousSet.has(index)) return `Slice ${index}: suspicious`;
    return `Slice ${index}: normal`;
  }

  function handleKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      onSelect(Math.max(0, activeIndex - 1));
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      onSelect(Math.min(sliceCount - 1, activeIndex + 1));
    }
  }

  return (
    <div
      className="flex overflow-x-auto gap-px py-1"
      role="group"
      aria-label="Slice navigation"
      tabIndex={0}
      onKeyDown={handleKeyDown}
    >
      {Array.from({ length: sliceCount }, (_, i) => (
        <button
          key={i}
          onClick={() => onSelect(i)}
          aria-label={`Slice ${i}`}
          aria-pressed={i === activeIndex}
          title={tooltipLabel(i)}
          className={[
            "flex-shrink-0 min-w-[6px] h-[28px] rounded-sm transition-colors",
            colourClass(i),
            i === activeIndex ? "ring-2 ring-offset-1 ring-blue-500" : "",
          ]
            .filter(Boolean)
            .join(" ")}
        />
      ))}
    </div>
  );
}
