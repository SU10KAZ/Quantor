'use client';

import type { CadFloorSheetRead } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { SheetStatusMark } from '@/components/cad/SheetStatusMark';
import { IconChevronRight } from '@/components/ui/icons';
import { SHEETS_FORMS, countOf } from '@/lib/format';
import { byState, stateGroups } from '@/lib/overview/floor-groups';
import { sheetStatusOf } from '@/lib/sheet-status';

import { SheetsDialog } from './SheetsDialog';

interface IUnknownFloorsProps {
  readonly projectId: string;
  readonly sheets: readonly CadFloorSheetRead[];
  /** Дом рядом есть: вместо списка состояний - одна строка под ним. */
  readonly compact?: boolean;
}

/** Листы, у которых этаж не известен: рисовать по ним нечего, остаётся список состояний. */
export const UnknownFloors: FC<IUnknownFloorsProps> = ({ projectId, sheets, compact = false }) => {
  const [shown, setShown] = useState<readonly CadFloorSheetRead[] | null>(null);

  return (
    <>
      {compact ? (
        <button
          type="button"
          onClick={() => setShown(byState(sheets))}
          className="mx-auto -mt-[var(--s-3)] mb-[var(--s-4)] flex min-h-[44px] flex-none cursor-pointer items-center gap-[var(--s-2)] text-sm text-muted hover:text-accent"
        >
          Без этажа: {countOf(sheets.length, SHEETS_FORMS)}
          <IconChevronRight width={14} height={14} />
        </button>
      ) : (
        <section className="m-auto w-full max-w-[420px] px-[var(--s-5)] py-[var(--s-7)]">
          <h2 className="m-0 mb-[var(--s-4)] text-lg font-semibold">Листы без этажа</h2>
          <ul className="m-0 list-none p-0">
            {stateGroups(sheets).map((group) => (
              <li key={group.state} className="border-b border-border last:border-b-0">
                <button
                  type="button"
                  onClick={() => setShown(group.sheets)}
                  className="flex min-h-[48px] w-full cursor-pointer items-center gap-[var(--s-4)] text-left text-md hover:text-accent"
                >
                  <SheetStatusMark status={sheetStatusOf(group.state)} />
                  <span className="min-w-0 flex-1">{group.note}</span>
                  <IconChevronRight className="flex-none text-muted" />
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      <SheetsDialog
        projectId={projectId}
        title="Листы без этажа"
        sheets={shown}
        onClose={() => setShown(null)}
      />
    </>
  );
};
