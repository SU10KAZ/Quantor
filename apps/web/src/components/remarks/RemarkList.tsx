'use client';

import type { CadRemarkListItem } from '@quantor/api-client';
import type { FC } from 'react';

import { cx } from '@/components/ui';
import { remarkRef } from '@/lib/cad/remark-list';
import { REMARK_STATE_LABELS, remarkState, remarkTypeLabel } from '@/lib/cad/remarks';

import { RemarkPerson } from './RemarkPerson';
import { RemarkStateTag } from './RemarkStateTag';

interface IRemarkListProps {
  items: readonly CadRemarkListItem[];
  /** `?remark=` выбранного замечания. */
  selected: string | null;
  /** Этаж, а если он не определён - лист. */
  placeOf: (item: CadRemarkListItem) => string;
  onSelect: (item: CadRemarkListItem) => void;
}

export const RemarkList: FC<IRemarkListProps> = ({ items, selected, placeOf, onSelect }) => (
  <ul className="m-0 list-none p-0">
    {items.map((item) => {
      const active = remarkRef(item) === selected;
      const state = remarkState(item);
      return (
        <li key={remarkRef(item)} className="border-b border-border">
          <button
            type="button"
            aria-current={active ? 'true' : undefined}
            onClick={() => onSelect(item)}
            className={cx(
              'flex min-h-[56px] w-full min-w-0 touch-manipulation items-center gap-[var(--s-4)] px-[var(--s-5)] py-[var(--s-4)] text-left [overflow-wrap:anywhere] focus-visible:-outline-offset-2',
              active ? 'bg-accent-soft' : 'hover:bg-surface-muted',
            )}
          >
            <span className="flex min-w-0 flex-1 flex-col gap-[var(--s-2)]">
              <span className="line-clamp-2 text-sm font-semibold">
                {item.comment || remarkTypeLabel(item.type)}
              </span>
              <span className="flex flex-wrap items-center gap-x-[var(--s-4)] gap-y-[var(--s-2)] text-xs text-muted">
                <span>{placeOf(item)}</span>
                {/* Открытых большинство: цветом отмечено только то, что требует другого действия. */}
                {state === 'open' ? (
                  <span>{REMARK_STATE_LABELS.open}</span>
                ) : (
                  <RemarkStateTag state={state} />
                )}
                {item.comments_count > 0 && <span>Ответов: {item.comments_count}</span>}
              </span>
            </span>
            {item.assignee ? (
              <RemarkPerson name={item.assignee.name} />
            ) : (
              <span className="flex-none text-xs text-muted">Без исполнителя</span>
            )}
          </button>
        </li>
      );
    })}
  </ul>
);
