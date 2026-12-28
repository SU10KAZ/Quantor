'use client';

import type { FC } from 'react';

import { cx, StatusBadge } from '@/components/ui';

/** Сводка и фильтры списка листов CAD: одни на оба способа построения. Только рисует. */

export type CadSheetFilter = 'all' | 'launchable' | 'done' | 'failed';

export interface ICadSheetsOverviewProps {
  /** Листов-планов в ревизии. */
  readonly plansCount: number;
  /** Из них без обработки (нет ни преобразования CAD, ни контуров КР). */
  readonly withoutCadCount: number;
  /** Листов, доступных к запуску конвейера. */
  readonly launchableCount: number;
  /** Листов с этапами, выполненными не закреплённой версией движка или генератора. */
  readonly staleCount: number;
  /** Идёт партия, запущенная отсюда. */
  readonly running: boolean;
  /** Всего листов в списке (счётчик фильтра «Все»). */
  readonly totalSheetsCount: number;
  readonly doneCount: number;
  readonly failedCount: number;
  /** Листов в обработке прямо сейчас. */
  readonly runningCount: number;
  readonly filter: CadSheetFilter;
  readonly onFilterChange: (filter: CadSheetFilter) => void;
}

export const CadSheetsOverview: FC<ICadSheetsOverviewProps> = ({
  plansCount,
  withoutCadCount,
  launchableCount,
  staleCount,
  running,
  totalSheetsCount,
  doneCount,
  failedCount,
  runningCount,
  filter,
  onFilterChange,
}) => {
  const processedPlans = Math.max(0, plansCount - withoutCadCount);
  const plansPercent =
    plansCount > 0 ? Math.min(100, Math.round((processedPlans / plansCount) * 100)) : 0;

  const filterOptions: readonly {
    readonly id: CadSheetFilter;
    readonly label: string;
    readonly count: number;
  }[] = [
    { id: 'all', label: 'Все', count: totalSheetsCount },
    { id: 'launchable', label: 'Требуют запуска', count: launchableCount },
    { id: 'done', label: 'Приняты', count: doneCount },
    { id: 'failed', label: 'Ошибка', count: failedCount },
  ];

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
      <div className="flex min-w-0 flex-col gap-[var(--s-2)]">
        <div className="flex flex-wrap items-center justify-between gap-[var(--s-2)]">
          <p className="m-0 text-sm text-muted">
            {withoutCadCount > 0
              ? `Планов: ${plansCount} · запускались: ${processedPlans} · без контуров: ${withoutCadCount}`
              : `Планов: ${plansCount} · запускались все`}
            {staleCount > 0 && ` · доступен пересчёт: ${staleCount}`}
          </p>
          <div className="flex flex-wrap items-center gap-[var(--s-2)]">
            {runningCount > 0 && (
              <StatusBadge tone="accent">{`Считаются: ${runningCount}`}</StatusBadge>
            )}
            {doneCount > 0 && <StatusBadge tone="success">{`Приняты: ${doneCount}`}</StatusBadge>}
            {failedCount > 0 && <StatusBadge tone="danger">{`Ошибка: ${failedCount}`}</StatusBadge>}
            {plansCount > 0 && (
              <span className="font-mono text-xs text-muted tabular">
                {`${processedPlans} / ${plansCount} запускались`}
              </span>
            )}
          </div>
        </div>
        {plansCount > 0 && (
          <div
            className="h-1.5 w-full overflow-hidden rounded-full bg-surface-muted"
            aria-hidden="true"
          >
            <div
              className={cx(
                'h-full rounded-full transition-[width] duration-300 motion-reduce:transition-none',
                running || runningCount > 0 ? 'bg-accent' : 'bg-fill-success',
              )}
              style={{ width: `${plansPercent}%` }}
            />
          </div>
        )}
      </div>

      <div
        role="group"
        aria-label="Фильтр листов по состоянию"
        className="flex flex-wrap items-center gap-[var(--s-2)]"
      >
        {filterOptions.map((option) => {
          const active = filter === option.id;
          return (
            <button
              key={option.id}
              type="button"
              aria-pressed={active}
              onClick={() => onFilterChange(option.id)}
              className={cx(
                'inline-flex h-[30px] items-center max-md:h-[44px] gap-[var(--s-2)] rounded-full border px-[var(--s-3)] text-xs font-medium transition-colors',
                active
                  ? 'border-accent/60 bg-accent-soft text-accent'
                  : 'border-border bg-surface text-muted hover:border-border-strong hover:text-text',
              )}
            >
              <span>{option.label}</span>
              <span className="font-mono text-micro opacity-80 tabular">{option.count}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
};
