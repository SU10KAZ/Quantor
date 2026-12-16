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

const field =
  'min-h-8 min-w-0 max-w-full rounded border border-border bg-surface px-[var(--s-3)] max-md:min-h-[44px]';

const contourLabel = (el: CadMonolithSheetMasksRead['elements'][number]): string => {
  const parts = [el.id];
  if (typeof el.details?.mm === 'number') parts.push(`${el.details.mm} мм`);
  if (el.details?.outside === true) parts.push('вне плиты');
  if (el.details?.vertical_overlap === true) parts.push('пересечение с вертикалью');
  return parts.join(' · ');
};

export function MaskReviewQueue({ masks, focusId, onFocusMask, onRelatedMask, onFitMask }: Props) {
  const [filter, setFilter] = useState('');
  const classes = new Map<string, number>();
  for (const el of masks.elements)
    classes.set(el.element_class, (classes.get(el.element_class) ?? 0) + 1);
  const gaps = masks.elements.filter(hasLocalGap);
  const canFilter = classes.size > 1 || gaps.length > 0;
  const items =
    !canFilter || !filter
      ? masks.elements
      : filter === 'gaps'
        ? gaps
        : masks.elements.filter((el) => el.element_class === filter);
  const firstItem = items[0];
  const at = items.findIndex((el) => el.id === focusId);
  const selected = items[at];
  const links = selected ? maskLinks(selected) : [];
  const reason = selected?.details?.reason;
  const notes = selected?.details?.opening_notes;
  const choose = (id: string) => {
    onFocusMask?.(id);
    onFitMask?.(id);
  };
  return (
    <>
      {canFilter && (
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
      )}
      {items.length > 1 && (
        <select
          aria-label="Выделить одну маску"
          className={field}
          value={selected?.id ?? ''}
          onChange={(event) => choose(event.target.value)}
        >
          <option value="">Выберите контур</option>
          {items.map((el) => (
            <option key={el.id} value={el.id}>
              {contourLabel(el)}
            </option>
          ))}
        </select>
      )}
      {items.length === 1 && firstItem && (
        <span className="text-muted [overflow-wrap:anywhere]">
          {labelForClass(firstItem.element_class)} · {contourLabel(firstItem)}
        </span>
      )}
      <div className="flex flex-wrap items-center gap-[var(--s-2)]">
        {at === -1 && firstItem ? (
          <Button compact onClick={() => choose(firstItem.id)}>
            {items.length === 1 ? 'Показать контур' : `Начать проверку (${items.length})`}
          </Button>
        ) : (
          items.length > 1 && (
            <>
              <Button
                compact
                aria-label="Предыдущая маска"
                disabled={at <= 0}
                onClick={() => choose(items[at - 1]!.id)}
              >
                ←
              </Button>
              <span className="px-[var(--s-2)] tabular" aria-live="polite">
                {at + 1} из {items.length}
              </span>
              <Button
                compact
                aria-label="Следующая маска"
                disabled={at + 1 >= items.length}
                onClick={() => choose(items[at + 1]!.id)}
              >
                →
              </Button>
            </>
          )
        )}
        {selected && (
          <Button compact onClick={() => onFitMask?.(selected.id)}>
            К контуру
          </Button>
        )}
        {focusId && (
          <Button compact onClick={() => choose('')}>
            Весь лист
          </Button>
        )}
      </div>
      {typeof reason === 'string' && Object.hasOwn(reasons, reason) && (
        <span>{reasons[reason]}</span>
      )}
      {selected?.element_class === 'shaft_review' && (
        <p className="text-xs text-muted [overflow-wrap:anywhere]">
          {selected.details?.opening_review === 'location_confirmed'
            ? 'Расположение проёма подтверждено.'
            : 'Возможный проём.'}{' '}
          Не вычтен из плиты.
          {Array.isArray(notes) &&
            ` Подписи внутри контура: ${notes.filter((s) => typeof s === 'string').join(' · ')}`}
        </p>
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
