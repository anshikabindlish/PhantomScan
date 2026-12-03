'use client';

import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ReferenceDot,
  ResponsiveContainer,
} from 'recharts';
import type { PhysicsResult } from '../lib/api';

type Props = {
  physics: PhysicsResult;
};

export function PhysicsChart({ physics }: Props) {
  const data = physics.slice_scores.map((score, index) => ({ index, score }));
  const suspiciousSet = new Set(physics.suspicious_slices);

  return (
    <ResponsiveContainer width="100%" height={200}>
      <LineChart
        data={data}
        margin={{ top: 8, right: 8, left: 0, bottom: 4 }}
      >
        <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
        <XAxis
          dataKey="index"
          label={{ value: 'Slice', position: 'insideBottomRight', offset: -4, fontSize: 11 }}
          tick={{ fontSize: 10 }}
        />
        <YAxis
          domain={[0, 1]}
          label={{ value: 'Score', angle: -90, position: 'insideLeft', offset: 8, fontSize: 11 }}
          tick={{ fontSize: 10 }}
          width={36}
        />
        <Tooltip
          formatter={(value) =>
            typeof value === 'number' ? [value.toFixed(4), 'Score'] : [String(value), 'Score']
          }
          labelFormatter={(label) => `Slice ${label}`}
        />
        <Line
          type="monotone"
          dataKey="score"
          stroke="#6b7280"
          dot={false}
          strokeWidth={1.5}
          isAnimationActive={false}
        />
        {physics.suspicious_slices.map((sliceIndex) => (
          <ReferenceDot
            key={sliceIndex}
            x={sliceIndex}
            y={physics.slice_scores[sliceIndex] ?? 0}
            r={5}
            fill="#f59e0b"
            stroke="#d97706"
            strokeWidth={1}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}
