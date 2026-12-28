'use client';

import { useId, useState, type FC } from 'react';

import { BuildingCalcRows } from './BuildingCalcRows';
import type { IBuildingCalc } from './useBuildingCalc';

/** Почему на выбранном этаже нет держателей. */
export const ClipsOverflowNote: FC = () => (
  <p
    role="status"
    className="m-0 rounded-[var(--radius-sm)] border border-border bg-surface px-[var(--s-3)] py-[var(--s-1)] text-xs text-warning"
  >
    Держатели не показаны: их больше 40 000. Количество — в объёмах
  </p>
);

/**
 * Переключатель расчётов TENDER в панели просмотрщика объекта (ADR-0051): список расчётов с геометрией на
 * этажах здания, галочка - показать на этажах. Виды грузятся по включению.
 */
export const BuildingCalcPanel: FC<Pick<IBuildingCalc, 'rows' | 'onToggle'>> = ({
  rows,
  onToggle,
}) => {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const shown = rows.filter((row) => row.selected).length;

  return (
    <div
      data-testid="building-calc"
      className="absolute top-[var(--s-3)] right-[var(--s-3)] z-10 flex max-h-[60%] w-[min(320px,calc(100%-24px))] flex-col overflow-hidden rounded-[var(--radius-sm)] border border-border bg-surface/95 text-sm"
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((value) => !value)}
        className="flex min-h-[44px] items-center justify-between gap-[var(--s-3)] px-[var(--s-3)] text-left font-medium md:min-h-8"
      >
        <span>Расчёты</span>
        <span className="tabular text-xs font-normal text-muted">
          {shown} / {rows.length}
        </span>
      </button>
      <div
        id={bodyId}
        hidden={!open}
        className="flex min-h-0 flex-col overflow-y-auto border-t border-border px-[var(--s-3)] [overscroll-behavior:contain]"
      >
        <BuildingCalcRows rows={rows} onToggle={onToggle} />
      </div>
    </div>
  );
};
