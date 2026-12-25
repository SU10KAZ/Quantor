'use client';

import { useEffect, useId, useRef, type FC } from 'react';

import { Button, cx, StatusBadge } from '@/components/ui';

/**
 * Панель массового запуска конвейера CAD над списком листов: сводка с прогрессом обработки,
 * быстрые фильтры-чипы, «выбрать все доступные», кнопка запуска, ход партии и «Остановить».
 * Только рисует; выбор и партия - у родителя. Узкий экран - колонкой, без горизонтальной прокрутки.
 */

export type CadSheetFilter = 'all' | 'launchable' | 'done' | 'failed';

export interface IBulkLaunchFailureView {
  readonly pageIndex: number;
  /** Подпись листа: «Лист 3». */
  readonly label: string;
  readonly message: string;
}

export interface ICadBulkLaunchBarProps {
  /** Листов-планов в ревизии. */
  readonly plansCount: number;
  /** Из них без обработки (нет ни преобразования CAD, ни маски КР). */
  readonly withoutCadCount: number;
  /** Листов, доступных к запуску конвейера (чекбокс активен). */
  readonly launchableCount: number;
  readonly selectedCount: number;
  readonly running: boolean;
  /** Размер текущей (или последней) партии и сколько листов в ней закончено. */
  readonly total: number;
  readonly finished: number;
  readonly failures: readonly IBulkLaunchFailureView[];
  /** Листов с этапами, выполненными не закреплённой версией движка или генератора. */
  readonly staleCount: number;
  /** Из них (с учётом поиска) можно пересчитать прямо сейчас. */
  readonly staleRecomputableCount: number;
  /** Показаны только устаревшие листы. */
  readonly staleOnly: boolean;
  readonly onStaleOnlyChange: (checked: boolean) => void;
  readonly onRecomputeStale: () => void;
  readonly onToggleAll: (checked: boolean) => void;
  readonly onLaunch: () => void;
  readonly onStop: () => void;
  /** Всего листов в списке CAD (для счётчика фильтра «Все»). */
  readonly totalSheetsCount?: number;
  /** Полностью готовых листов. */
  readonly doneCount?: number;
  /** Листов с ошибкой. */
  readonly failedCount?: number;
  /** Листов в работе или очереди. */
  readonly runningCount?: number;
  /** Активный фильтр-чип по состоянию. */
  readonly filter?: CadSheetFilter;
  readonly onFilterChange?: (filter: CadSheetFilter) => void;
}

export const CadBulkLaunchBar: FC<ICadBulkLaunchBarProps> = ({
  plansCount,
  withoutCadCount,
  launchableCount,
  selectedCount,
  running,
  total,
  finished,
  failures,
  staleCount,
  staleRecomputableCount,
  staleOnly,
  onStaleOnlyChange,
  onRecomputeStale,
  onToggleAll,
  onLaunch,
  onStop,
  totalSheetsCount,
  doneCount = 0,
  failedCount = 0,
  runningCount = 0,
  filter,
  onFilterChange,
}) => {
  const checkId = useId();
  const staleId = useId();
  const checkRef = useRef<HTMLInputElement>(null);
  const allSelected = launchableCount > 0 && selectedCount >= launchableCount;
  const partial = selectedCount > 0 && !allSelected;
  const processedPlans = Math.max(0, plansCount - withoutCadCount);
  const plansPercent =
    plansCount > 0 ? Math.min(100, Math.round((processedPlans / plansCount) * 100)) : 0;
  const batchPercent = total > 0 ? Math.min(100, Math.round((finished / total) * 100)) : 0;

  // `indeterminate` задаётся только свойством элемента.
  useEffect(() => {
    if (checkRef.current) checkRef.current.indeterminate = partial;
  }, [partial]);

  const filterOptions: readonly {
    readonly id: CadSheetFilter;
    readonly label: string;
    readonly count: number;
  }[] = [
    { id: 'all', label: 'Все', count: totalSheetsCount ?? plansCount },
    { id: 'launchable', label: 'Требуют запуска', count: launchableCount },
    { id: 'done', label: 'Готовые', count: doneCount },
    { id: 'failed', label: 'Ошибки', count: failedCount },
  ];

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-3)] border-b border-border pb-[var(--s-4)]">
      <div className="flex min-w-0 flex-col gap-[var(--s-2)]">
        <div className="flex flex-wrap items-center justify-between gap-[var(--s-2)]">
          <p className="m-0 text-sm text-muted">
            {withoutCadCount > 0
              ? `Планов: ${plansCount} · запускались: ${processedPlans} · без обработки: ${withoutCadCount}`
              : `Планов: ${plansCount} · запускались все`}
            {staleCount > 0 && ` · устарело: ${staleCount}`}
          </p>
          <div className="flex flex-wrap items-center gap-[var(--s-2)]">
            {runningCount > 0 && (
              <StatusBadge tone="accent">{`В работе: ${runningCount}`}</StatusBadge>
            )}
            {doneCount > 0 && <StatusBadge tone="success">{`Готово: ${doneCount}`}</StatusBadge>}
            {failedCount > 0 && <StatusBadge tone="danger">{`Ошибки: ${failedCount}`}</StatusBadge>}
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
                running || runningCount > 0 ? 'bg-accent' : 'bg-success',
              )}
              style={{ width: `${plansPercent}%` }}
            />
          </div>
        )}
      </div>

      {filter !== undefined && onFilterChange && (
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
                  'inline-flex h-[30px] items-center gap-[var(--s-2)] rounded-full border px-[var(--s-3)] text-xs font-medium transition-colors',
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
      )}

      <div className="flex min-w-0 flex-col gap-[var(--s-3)] rounded-[var(--radius-sm)] border border-border bg-surface-muted/35 px-[var(--s-4)] py-[var(--s-2)]">
        <div className="flex min-w-0 flex-col gap-[var(--s-2)] md:flex-row md:items-center md:justify-between">
          <label
            htmlFor={checkId}
            className="flex min-h-[44px] min-w-0 cursor-pointer items-center gap-[var(--s-3)] text-sm text-text"
          >
            <input
              ref={checkRef}
              id={checkId}
              type="checkbox"
              checked={allSelected}
              disabled={launchableCount === 0 || running}
              onChange={(event) => onToggleAll(event.target.checked)}
              className="size-5 flex-none accent-accent"
            />
            Выбрать все доступные
          </label>
          {running ? (
            <Button
              variant="default"
              compact
              onClick={onStop}
              className="max-md:h-[44px] max-md:w-full"
            >
              Остановить
            </Button>
          ) : (
            <Button
              variant="primary"
              compact
              disabled={selectedCount === 0}
              onClick={onLaunch}
              className="max-md:h-[44px] max-md:w-full"
            >
              {`Запустить конвейер (${selectedCount})`}
            </Button>
          )}
        </div>
        {(staleCount > 0 || staleOnly) && (
          <div className="flex min-w-0 flex-col gap-[var(--s-2)] border-t border-border pt-[var(--s-2)] md:flex-row md:items-center md:justify-between">
            <label
              htmlFor={staleId}
              className="flex min-h-[44px] min-w-0 cursor-pointer items-center gap-[var(--s-3)] text-sm text-text"
            >
              <input
                id={staleId}
                type="checkbox"
                checked={staleOnly}
                onChange={(event) => onStaleOnlyChange(event.target.checked)}
                className="size-5 flex-none accent-accent"
              />
              Только устаревшие
            </label>
            <Button
              variant="default"
              compact
              disabled={running || staleRecomputableCount === 0}
              onClick={onRecomputeStale}
              className="max-md:h-[44px] max-md:w-full"
            >
              {`Пересчитать устаревшие (${staleRecomputableCount})`}
            </Button>
          </div>
        )}
      </div>

      {total > 0 && (
        <div className="flex flex-col gap-[var(--s-1)]">
          <p role="status" className="m-0 font-mono text-xs text-muted tabular">
            {running
              ? `Листов: закончено ${finished} из ${total}, идёт ${total - finished}`
              : `Листов: закончено ${finished} из ${total}`}
          </p>
          {running && (
            <div
              className="h-1 w-full overflow-hidden rounded-full bg-surface-muted"
              aria-hidden="true"
            >
              <div
                className="h-full rounded-full bg-accent transition-[width] duration-300 motion-safe:animate-pulse motion-reduce:transition-none"
                style={{ width: `${Math.max(8, batchPercent)}%` }}
              />
            </div>
          )}
        </div>
      )}

      {failures.length > 0 && (
        <div
          role="alert"
          className="flex min-w-0 flex-col gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-danger/35 bg-danger-soft/60 px-[var(--s-4)] py-[var(--s-3)]"
        >
          <p className="m-0 text-xs font-medium text-danger">{`Листов с ошибкой: ${failures.length}`}</p>
          <ul className="m-0 list-none p-0">
            {failures.map((failure) => (
              <li key={failure.pageIndex} className="text-xs text-danger [overflow-wrap:anywhere]">
                {`${failure.label}: ${failure.message}`}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
};
