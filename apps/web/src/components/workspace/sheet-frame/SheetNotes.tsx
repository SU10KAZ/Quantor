'use client';

import type { FC } from 'react';

import { Button } from '@/components/ui';
import type { IWorkspaceSheetApproval } from '@/components/workspace/cad/types';

export interface ISheetNote {
  readonly tone: 'note' | 'alert';
  readonly text: string;
}

interface ISheetNotesProps {
  readonly notes: readonly ISheetNote[];
  readonly approval: Pick<
    IWorkspaceSheetApproval,
    'justApproved' | 'onBack' | 'hasOpenRemarks' | 'reviewed' | 'onOpenRemarks'
  > | null;
  /** Замечания, которые закроет приёмка. */
  readonly closes: readonly string[];
}

/** Строка под листом: появляется, только когда есть что сказать - причина, отказ, предупреждение. */
export const SheetNotes: FC<ISheetNotesProps> = ({ notes, approval, closes }) => {
  const remarks = approval !== null && !approval.reviewed && approval.hasOpenRemarks;
  const done = approval?.justApproved ?? null;
  if (notes.length === 0 && !remarks && done === null && closes.length === 0) return null;
  return (
    <div
      data-testid="sheet-notes"
      className="scroll-area flex max-h-[96px] min-w-0 flex-none flex-wrap items-center gap-x-[var(--s-5)] gap-y-[var(--s-2)] overflow-auto overscroll-contain border-b border-border bg-surface px-[var(--s-5)] py-[var(--s-3)] text-xs"
    >
      {done !== null && approval && (
        <span role="status" className="flex items-center gap-[var(--s-3)] text-muted">
          {done}: принят
          <Button compact className="max-lg:h-[44px]" onClick={approval.onBack}>
            Вернуться
          </Button>
        </span>
      )}
      {notes.map(({ tone, text }) => (
        <p
          key={text}
          role={tone === 'alert' ? 'alert' : 'note'}
          className={`m-0 min-w-0 [overflow-wrap:anywhere] ${tone === 'alert' ? 'text-danger' : 'text-muted'}`}
        >
          {text}
        </p>
      ))}
      {remarks && (
        <Button compact className="max-lg:h-[44px]" onClick={approval.onOpenRemarks}>
          Открыть замечания
        </Button>
      )}
      {closes.length > 0 && (
        <div role="group" aria-label="Приёмка закроет замечания" className="min-w-0">
          <strong className="text-warning">{`Приёмка закроет замечания: ${closes.length}`}</strong>
          <ul className="m-0 list-none p-0 text-muted">
            {closes.map((text) => (
              <li key={text} className="[overflow-wrap:anywhere]">
                {text}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
};
