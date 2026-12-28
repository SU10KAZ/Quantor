import { siteTokens } from '@/lib/cad/building-viewer-colors';
import type { ScenePlan } from '@/lib/cad/building-viewer-geometry';

export const MaskPlan = ({ plan }: { plan: ScenePlan }) => {
  const { width, depth } = plan.size;
  const pad = Math.max(width, depth) * 0.05;
  const floor = plan.floors[0];
  const levels = floor?.hideSlab ? [] : (floor?.levels ?? []);
  return (
    <svg
      className="h-full w-full text-accent"
      role="img"
      aria-label="План конструкций по контурам"
      viewBox={`${-width / 2 - pad} ${-depth / 2 - pad} ${width + 2 * pad} ${depth + 2 * pad}`}
    >
      {[...levels, ...(floor?.maskVerticals ?? [])].map((level, i) => (
        <path
          key={i}
          style={{
            color: `var(${siteTokens[level.tone ?? level.probe ?? (i < levels.length ? (floor?.tone ?? 'slab') : 'monolith')]})`,
          }}
          fillRule="evenodd"
          fill="currentColor"
          // Тона близки: плиту, отверстия и вертикали различает обводка.
          stroke={i < levels.length ? 'var(--muted)' : 'var(--text)'}
          strokeWidth={1}
          vectorEffect="non-scaling-stroke"
          d={[level.shell, ...level.holes]
            .map((ring) => `M${ring.map(([x, y]) => `${x} ${-y}`).join('L')}Z`)
            .join(' ')}
        />
      ))}
      {floor?.stairs?.map((step, i) => (
        <polygon
          key={`step-${i}`}
          points={step.shell.map(([x, y]) => `${x},${-y}`).join(' ')}
          fill={`var(${siteTokens[step.inferred ? 'stairGap' : 'step']})`}
          stroke="currentColor"
          strokeWidth={1}
          vectorEffect="non-scaling-stroke"
        />
      ))}
    </svg>
  );
};
