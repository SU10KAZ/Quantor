import { useState } from 'react';

import { Button } from '@/components/ui';
import type { ISheetPlan } from '@/lib/cad/sheet-building';
import type { ISheetVolumeState } from '@/lib/cad/sheet-building-queries';

import { Disclosure } from './shell/Disclosure';

const drawing = ({ parts }: ISheetPlan) => {
  let left = Infinity,
    right = -Infinity,
    top = Infinity,
    bottom = -Infinity;
  const paths = parts.map((rings) =>
    rings
      .map((ring) => {
        const points = ring.map(([x, y]) => {
          left = Math.min(left, x);
          right = Math.max(right, x);
          top = Math.min(top, -y);
          bottom = Math.max(bottom, -y);
          return `${x} ${-y}`;
        });
        return `M${points.join('L')}Z`;
      })
      .join(''),
  );
  const padding = Math.max(right - left, bottom - top, 1) * 0.03;
  const box = [
    left - padding,
    top - padding,
    right - left + padding * 2,
    bottom - top + padding * 2,
  ].join(' ');
  return { paths, box };
};

interface IProps {
  volumes: readonly ISheetVolumeState[];
  onOpen: (page: number, revisionId: string) => void;
}

/** Планы без полноценных тел остаются плоскими, каждый в системе своего листа. */
export function SheetPlanPreviews({ volumes, onOpen }: IProps) {
  const [picked, setPicked] = useState('');
  const plans = volumes.flatMap(({ source, volume }) =>
    (volume?.plans ?? []).map((plan) => ({
      ...plan,
      revision: source.revisionId,
      key: `${source.revisionId}:${plan.view}`,
      name: `${volumes.length > 1 ? source.name + ' · ' : ''}Лист ${plan.view}`,
    })),
  );
  const below = plans.filter((item) => item.floor !== null && item.floor < 0);
  const selected = plans.find((item) => item.key === picked) ?? below[0] ?? plans[0];
  if (!selected) return null;
  const { paths, box } = drawing(selected);
  return (
    <Disclosure title={`Планы без 3D, ${plans.length}${below.length ? ' · подземные этажи' : ''}`}>
      <div className="grid min-w-0 gap-2 text-xs">
        <select
          aria-label="План без 3D"
          className="min-h-11 w-full min-w-0 rounded-sm border border-border-control bg-surface px-2 text-base text-text"
          value={selected.key}
          onChange={(event) => setPicked(event.target.value)}
        >
          {plans.map((item) => (
            <option key={item.key} value={item.key}>
              {item.name}
              {item.floor !== null ? ` · ${item.floor} этаж` : ''}
            </option>
          ))}
        </select>
        {selected.title && <p className="[overflow-wrap:anywhere]">{selected.title}</p>}
        <svg
          role="img"
          aria-label={`Контуры · ${selected.name}`}
          viewBox={box}
          className="h-44 w-full bg-surface text-accent"
        >
          {paths.map((d, index) => (
            <path
              key={index}
              d={d}
              fill="currentColor"
              fillRule="evenodd"
              fillOpacity="0.22"
              stroke="currentColor"
              strokeWidth="1"
              vectorEffect="non-scaling-stroke"
            />
          ))}
        </svg>
        <p className="text-muted">
          Контуры в осях листа. Для 3D не хватает данных. Высоты и объёмы здесь не определены.
        </p>
        <Button onClick={() => onOpen(selected.page, selected.revision)}>
          Открыть лист {selected.page}
        </Button>
      </div>
    </Disclosure>
  );
}
