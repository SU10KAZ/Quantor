'use client';

import type { FC } from 'react';

import { cx } from '@/components/ui';
import type { SlabTone } from '@/lib/cad/building-viewer-colors';
import { floor3dTokens, type IFloor3dColors } from '@/lib/cad/floor3d-scene';

interface ILegendItem {
  readonly label: string;
  /** Цвет категории в сцене. */
  readonly color: keyof IFloor3dColors;
  /** Осветлена к белому, как подоконная часть, или прозрачна, как стекло: доля цвета, %. */
  readonly mix?: { readonly share: number; readonly to: 'white' | 'transparent' };
}

const WINDOW_LEGEND: readonly ILegendItem[] = [
  { label: 'Подоконная часть', color: 'sill', mix: { share: 60, to: 'white' } },
  { label: 'Окно по фасаду', color: 'glass', mix: { share: 50, to: 'transparent' } },
];

const CANDIDATE_WINDOW_LEGEND: ILegendItem = {
  label: 'Окно — кандидат (вид фасада не принят)',
  color: 'glass',
  mix: { share: 20, to: 'transparent' },
};

const LEGEND: readonly ILegendItem[] = [
  { label: 'Плита', color: 'slab' },
  { label: 'Кладка', color: 'masonry' },
  { label: 'Монолит', color: 'monolith' },
  // Цвет как у кладки (так же в 2D): перегородка отличается штрихом, отдельного токена нет.
  { label: 'Перегородки ГКЛ', color: 'framePartition' },
  { label: 'Перемычки', color: 'lintel' },
  { label: 'Двери', color: 'door' },
  { label: 'Отверстие (кандидат)', color: 'candidate' },
  { label: 'Отверстие (включено)', color: 'enabled' },
  { label: 'Не отверстие', color: 'muted' },
];

interface ICadFloor3dLegendProps {
  /** Тон плиты этажа - тот же, что у сцены. */
  readonly slabTone?: SlabTone;
  /** В модели есть окна по фасаду. */
  readonly hasWindows?: boolean;
  /** Среди окон есть кандидаты (вид фасада не принят). */
  readonly hasCandidateWindows?: boolean;
  /** Стоит в панели узкого экрана, а не поверх сцены. */
  readonly inline?: boolean;
}

/** Условные обозначения 3D-вида этажа: цвета категорий конструкций и отверстий плиты. */
export const CadFloor3dLegend: FC<ICadFloor3dLegendProps> = ({
  slabTone,
  hasWindows = false,
  hasCandidateWindows = false,
  inline = false,
}) => {
  const tokens = floor3dTokens(slabTone);
  const items = [
    ...LEGEND,
    ...(hasWindows ? WINDOW_LEGEND : []),
    ...(hasCandidateWindows ? [CANDIDATE_WINDOW_LEGEND] : []),
  ];
  return (
    <ul
      aria-label="Условные обозначения"
      className={cx(
        'flex flex-wrap gap-x-[var(--s-4)] gap-y-[var(--s-2)] text-xs',
        !inline &&
          'pointer-events-none absolute bottom-[var(--s-4)] left-[var(--s-4)] max-w-[calc(100%-16px)] rounded-[var(--radius-sm)] bg-surface/80 px-[var(--s-3)] py-[var(--s-2)]',
      )}
    >
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-[var(--s-2)]">
          <span
            aria-hidden="true"
            className="h-[10px] w-[10px] rounded-[2px]"
            style={{
              backgroundColor: item.mix
                ? `color-mix(in srgb, var(${tokens[item.color]}) ${item.mix.share}%, ${item.mix.to})`
                : `var(${tokens[item.color]})`,
            }}
          />
          {item.label}
        </li>
      ))}
    </ul>
  );
};
