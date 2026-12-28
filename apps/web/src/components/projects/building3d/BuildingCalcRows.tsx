'use client';

import type { FC } from 'react';

import { cx } from '@/components/ui';
import { systemColorToken } from '@/lib/tender/systems';

import type { IBuildingCalc } from './useBuildingCalc';

/** Расчёты TENDER с геометрией на этажах здания (ADR-0051): галочка показывает расчёт на модели. */
export const BuildingCalcRows: FC<Pick<IBuildingCalc, 'rows' | 'onToggle'>> = ({
  rows,
  onToggle,
}) =>
  rows.map((row) => (
    <label
      key={row.layer.calc_id}
      className="flex min-h-[44px] flex-none items-center gap-[var(--s-3)] py-[var(--s-1)] text-sm"
    >
      <input
        type="checkbox"
        checked={row.selected}
        onChange={(event) => onToggle(row.layer.calc_id, event.target.checked)}
        className="size-5 shrink-0"
      />
      <span
        aria-hidden="true"
        // Цвет системы - динамическое значение: токен темы.
        style={{ backgroundColor: `var(${systemColorToken(row.layer.system)})` }}
        className={cx(
          'size-4 shrink-0 rounded-[var(--radius-xs)] border border-border-strong',
          !row.selected && 'opacity-30',
        )}
      />
      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
        {row.layer.title} · №{row.layer.number} {row.layer.label}
      </span>
      <span className="tabular flex-none text-xs text-muted">
        {row.selected ? `${row.loaded} / ${row.floors}` : `${row.floors} эт.`}
        {row.failed > 0 ? ` · ошибок ${row.failed}` : ''}
      </span>
    </label>
  ));
