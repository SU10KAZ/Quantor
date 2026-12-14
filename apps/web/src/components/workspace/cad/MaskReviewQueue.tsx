'use client';

import type { CadMonolithSheetMasksRead } from '@quantor/api-client';
import { useState } from 'react';

import { Button } from '@/components/ui';
import { hasLocalGap, maskLinks } from '@/lib/cad/mask-review';

import { labelForClass } from './CadMonolithSheetSpec';
import type { IWorkspaceCadMonolith } from './types';

interface Props extends Pick<
  IWorkspaceCadMonolith,
  'focusId' | 'onFocusMask' | 'onRelatedMask' | 'onFitMask'
> {
  masks: CadMonolithSheetMasksRead;
}

const reasons: Readonly<Record<string, string>> = {
  small_component: 'Малая часть контура',
  small_ring: 'Малое внутреннее кольцо',
  outside_grid: 'За границей сетки',
  vertical_contact: 'Примыкание к вертикали',
};

const field = 'min-w-0 max-w-full rounded border border-border bg-surface p-1';

export function MaskReviewQueue({ masks, focusId, onFocusMask, onRelatedMask, onFitMask }: Props) {
  const [filter, setFilter] = useState('');
  const classes = new Map<string, number>();
  for (const el of masks.elements)
    classes.set(el.element_class, (classes.get(el.element_class) ?? 0) + 1);
  const gaps = masks.elements.filter(hasLocalGap);
  const items =
    filter === 'gaps'
      ? gaps
      : filter
        ? masks.elements.filter((el) => el.element_class === filter)
        : masks.elements;
  const at = items.findIndex((el) => el.id === focusId);
  const selected = items[at];
  const links = selected ? maskLinks(selected) : [];
  const reason = selected?.details?.reason;
  const choose = (id: string) => {
    onFocusMask?.(id);
    onFitMask?.(id);
  };
  return (
    <>
      <select
        aria-label="Группа масок"
        className={field}
        value={filter}
        onChange={(event) => {
          const key = event.target.value;
          setFilter(key);
          const first =
            key === 'gaps' ? gaps[0] : masks.elements.find((el) => el.element_class === key);
          choose(first?.id ?? '');
        }}
      >
        <option value="">Все группы ({masks.elements.length})</option>
        {Array.from(classes, ([key, count]) => (
          <option key={key} value={key}>
            {labelForClass(key)} ({count})
          </option>
        ))}
        {gaps.length > 0 && <option value="gaps">Зазоры у капителей ({gaps.length})</option>}
      </select>
      <select
        aria-label="Выделить одну маску"
        className={field}
        value={selected?.id ?? ''}
        onChange={(event) => choose(event.target.value)}
      >
        <option value="">Все включённые слои</option>
        {items.map((el) => (
          <option key={el.id} value={el.id}>
            {el.id}
            {typeof el.details?.mm === 'number' ? ` · ${el.details.mm} мм` : ''}
            {el.details?.outside === true ? ' · вне плиты' : ''}
            {el.details?.vertical_overlap === true ? ' · пересечение с вертикалью' : ''}
          </option>
        ))}
      </select>
      <div className="flex flex-wrap items-center gap-1">
        <Button
          compact
          aria-label="Предыдущая маска"
          disabled={at <= 0}
          onClick={() => choose(items[at - 1]!.id)}
        >
          ←
        </Button>
        <span className="tabular">
          {at + 1} / {items.length}
        </span>
        <Button
          compact
          aria-label="Следующая маска"
          disabled={at + 1 >= items.length}
          onClick={() => choose(items[at + 1]!.id)}
        >
          →
        </Button>
        {selected && (
          <Button compact onClick={() => onFitMask?.(selected.id)}>
            К контуру
          </Button>
        )}
        <Button compact onClick={() => choose('')}>
          Весь лист
        </Button>
      </div>
      {typeof reason === 'string' && Object.hasOwn(reasons, reason) && (
        <span>{reasons[reason]}</span>
      )}
      {selected?.details?.state === 'ambiguous_intersection' && (
        <span className="text-warning">Пересечение соседних зон. Толщина не назначена.</span>
      )}
      {links.length > 0 && (
        <div className="flex flex-wrap items-center gap-1">
          Связанные контуры:
          {links.map(({ target, label }) => (
            <Button
              compact
              key={`${target.view}:${target.index}`}
              onClick={() => {
                setFilter('');
                onRelatedMask?.(target);
              }}
            >
              {label}
            </Button>
          ))}
        </div>
      )}
    </>
  );
}
