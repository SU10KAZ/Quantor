'use client';

import type { CadFloorSheetRead } from '@quantor/api-client';
import type { FC } from 'react';

import { SectionMark } from '@/components/cad/SectionMark';
import { SheetStatusMark } from '@/components/cad/SheetStatusMark';
import { IconChevronRight } from '@/components/ui/icons';
import { sheetKey, sheetTitle } from '@/lib/overview/floor-groups';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { sheetStatusOf } from '@/lib/sheet-status';

interface ISheetsListProps {
  readonly projectId: string;
  readonly sheets: readonly CadFloorSheetRead[];
}

/** Листы строками: название, раздел, состояние; строка открывает лист. */
export const SheetsList: FC<ISheetsListProps> = ({ projectId, sheets }) => {
  const { open, pending } = useOpenSheet(projectId);
  return (
    <ul className="m-0 list-none p-0">
      {sheets.map((sheet) => {
        const key = sheetKey(sheet);
        const status = sheetStatusOf(sheet.state);
        return (
          <li key={key} className="border-b border-border last:border-b-0">
            <button
              type="button"
              disabled={pending !== null}
              aria-busy={pending === key || undefined}
              onClick={() => open(sheet)}
              className="flex min-h-[48px] w-full cursor-pointer items-center gap-[var(--s-4)] py-[var(--s-3)] text-left text-md hover:text-accent disabled:cursor-default"
            >
              <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{sheetTitle(sheet)}</span>
              <SectionMark section={sheet.section} />
              <span className="flex w-[104px] flex-none items-center gap-[var(--s-3)] text-sm text-muted">
                <SheetStatusMark status={status} />
                {pending === key ? 'Открываем…' : status.label}
              </span>
              <IconChevronRight className="flex-none text-muted" />
            </button>
          </li>
        );
      })}
    </ul>
  );
};
