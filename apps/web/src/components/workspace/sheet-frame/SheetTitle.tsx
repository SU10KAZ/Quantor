'use client';

import type { FC } from 'react';

import { SheetStatusBadge } from '@/components/cad/SheetStatusBadge';
import { StatusBadge } from '@/components/ui';
import { OLD_RUN_STATUS } from '@/lib/sheet-status';

import type { ISheetHeading } from './sheet-heading';

/** Название листа и мелкая строка под ним. */
export const SheetTitle: FC<{ readonly heading: ISheetHeading }> = ({ heading }) => (
  <div className="min-w-0" title={heading.tooltip}>
    <h1 className="m-0 truncate text-md leading-tight font-semibold">{heading.title}</h1>
    <p className="m-0 truncate text-xs leading-snug text-muted">{heading.place}</p>
  </div>
);

/** Состояние листа - одно слово; рядом пометка, если на экране не последний расчёт. */
export const SheetState: FC<{ readonly heading: ISheetHeading }> = ({ heading }) =>
  heading.status && (
    <span
      className="flex flex-none items-center gap-[var(--s-3)]"
      title={heading.detail ?? undefined}
    >
      <SheetStatusBadge status={heading.status} busy={heading.busy} />
      {heading.oldRun && (
        <StatusBadge tone={OLD_RUN_STATUS.tone} dot={false}>
          {OLD_RUN_STATUS.label}
        </StatusBadge>
      )}
    </span>
  );
