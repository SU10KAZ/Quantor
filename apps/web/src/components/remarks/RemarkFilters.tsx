'use client';

import type { FC } from 'react';

import { cx } from '@/components/ui';
import { REMARK_FILTERS, type RemarkFilter } from '@/lib/cad/remark-list';

interface IRemarkFiltersProps {
  value: RemarkFilter;
  /** Числа у фильтров; `null` - ещё не получены. */
  numbers: Readonly<Record<RemarkFilter, number | null>>;
  onChange: (value: RemarkFilter) => void;
}

/** Три списка замечаний и тихая строка об исправленных, которые осталось сверить. */
export const RemarkFilters: FC<IRemarkFiltersProps> = ({ value, numbers, onChange }) => {
  const checking = value === 'check';
  const toCheck = numbers.check ?? 0;
  return (
    <>
      <div
        role="group"
        aria-label="Фильтр замечаний"
        className="flex min-w-0 rounded-[var(--radius-md)] bg-surface-muted p-[3px]"
      >
        {REMARK_FILTERS.map((filter) => {
          const on = filter.value === value || (checking && filter.value === 'open');
          const number = numbers[filter.value];
          return (
            <button
              key={filter.value}
              type="button"
              aria-pressed={on}
              onClick={() => onChange(filter.value)}
              className={cx(
                'press flex h-[32px] min-w-0 flex-1 touch-manipulation items-center justify-center gap-[var(--s-2)] rounded-[var(--radius-sm)] px-[var(--s-2)] text-sm whitespace-nowrap focus-visible:-outline-offset-2 max-lg:h-[44px]',
                on
                  ? 'bg-surface font-medium text-text shadow-[var(--shadow-1)]'
                  : 'text-muted hover:text-text',
              )}
            >
              {filter.label}
              {number !== null && ' '}
              {number !== null && <span className="tabular text-xs text-muted">{number}</span>}
            </button>
          );
        })}
      </div>
      {(checking || (value === 'open' && toCheck > 0)) && (
        <button
          type="button"
          aria-pressed={checking}
          onClick={() => onChange(checking ? 'open' : 'check')}
          className={cx(
            'press flex min-h-[32px] touch-manipulation items-center justify-between gap-[var(--s-3)] rounded-[var(--radius-sm)] px-[var(--s-3)] text-left text-sm focus-visible:-outline-offset-2 max-lg:min-h-[44px]',
            checking ? 'bg-accent-soft font-medium text-accent' : 'text-muted hover:text-text',
          )}
        >
          <span>Исправлено, сверьте: {toCheck}</span>
          {checking && <span className="font-normal">Показать все</span>}
        </button>
      )}
    </>
  );
};
