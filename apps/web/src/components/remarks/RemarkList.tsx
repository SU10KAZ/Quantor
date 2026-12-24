'use client';

import type { CadRemarkListItem } from '@quantor/api-client';
import type { FC } from 'react';

import { cx } from '@/components/ui';
import { groupRemarks, remarkRef } from '@/lib/cad/remark-list';
import { remarkState, remarkTypeLabel } from '@/lib/cad/remarks';

import { RemarkStateTag } from './RemarkStateTag';

interface IRemarkListProps {
  items: readonly CadRemarkListItem[];
  /** `?remark=` выбранного замечания. */
  selected: string | null;
  onSelect: (item: CadRemarkListItem) => void;
}

export const RemarkList: FC<IRemarkListProps> = ({ items, selected, onSelect }) => (
  <div className="flex min-w-0 flex-col gap-[var(--s-5)]">
    {groupRemarks(items).map((group) => (
      <section
        key={group.key}
        aria-label={group.title}
        className="overflow-hidden rounded-[var(--radius-md)] border border-border-strong bg-surface"
      >
        <h2 className="border-b border-border bg-surface-muted px-[var(--s-5)] py-[var(--s-3)] text-xs font-semibold [overflow-wrap:anywhere]">
          {group.title}
        </h2>
        <ul className="m-0 list-none p-0">
          {group.items.map((item) => {
            const active = remarkRef(item) === selected;
            return (
              <li key={remarkRef(item)} className="border-b border-border last:border-b-0">
                <button
                  type="button"
                  aria-current={active ? 'true' : undefined}
                  onClick={() => onSelect(item)}
                  className={cx(
                    'flex min-h-[44px] w-full min-w-0 flex-col gap-[var(--s-2)] px-[var(--s-5)] py-[var(--s-4)] text-left [overflow-wrap:anywhere]',
                    active ? 'bg-accent-soft' : 'hover:bg-surface-muted',
                  )}
                >
                  <span className="text-sm font-medium">{remarkTypeLabel(item.type)}</span>
                  {item.comment && <span className="line-clamp-2 text-xs">{item.comment}</span>}
                  <span className="flex flex-wrap items-center gap-x-[var(--s-4)] gap-y-[var(--s-2)] text-xs text-muted">
                    <RemarkStateTag state={remarkState(item)} />
                    <span>{item.assignee?.name ?? 'Без исполнителя'}</span>
                    {item.comments_count > 0 && <span>Ответов: {item.comments_count}</span>}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </section>
    ))}
  </div>
);
