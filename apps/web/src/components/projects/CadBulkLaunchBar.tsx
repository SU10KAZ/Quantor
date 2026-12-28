'use client';

import { useEffect, useId, useRef, type FC } from 'react';

import { Button } from '@/components/ui';

/**
 * Построение CAD по листам: «выбрать все доступные», кнопка запуска, пересчёт устаревших, ход партии
 * и «Остановить». Только рисует; выбор и партия - у родителя. Узкий экран - колонкой, без
 * горизонтальной прокрутки.
 */

export interface IBulkLaunchFailureView {
  readonly pageIndex: number;
  /** Подпись листа: «Лист 3». */
  readonly label: string;
  readonly message: string;
}

export interface ICadBulkLaunchBarProps {
  /** Способ не главный на странице: кнопка обычная и названа по источнику. */
  readonly secondary?: boolean;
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
}

export const CadBulkLaunchBar: FC<ICadBulkLaunchBarProps> = ({
  secondary = false,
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
}) => {
  const checkId = useId();
  const staleId = useId();
  const checkRef = useRef<HTMLInputElement>(null);
  const allSelected = launchableCount > 0 && selectedCount >= launchableCount;
  const partial = selectedCount > 0 && !allSelected;
  const batchPercent = total > 0 ? Math.min(100, Math.round((finished / total) * 100)) : 0;

  // `indeterminate` задаётся только свойством элемента.
  useEffect(() => {
    if (checkRef.current) checkRef.current.indeterminate = partial;
  }, [partial]);

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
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
              variant={secondary ? 'default' : 'primary'}
              compact
              disabled={selectedCount === 0}
              onClick={onLaunch}
              className="max-md:h-[44px] max-md:w-full"
            >
              {`${secondary ? 'Построить по планам АР' : 'Построить контуры'} (${selectedCount})`}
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
              Только старые расчёты
            </label>
            <Button
              variant="default"
              compact
              disabled={running || staleRecomputableCount === 0}
              onClick={onRecomputeStale}
              className="max-md:h-[44px] max-md:w-full"
            >
              {`Пересчитать старые расчёты (${staleRecomputableCount})`}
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
