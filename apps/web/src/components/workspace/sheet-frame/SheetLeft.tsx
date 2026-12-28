'use client';

import type { ComponentProps, FC } from 'react';

import { cx } from '@/components/ui';
import { SheetList } from '@/components/workspace/SheetList';
import { TakeoffPanel } from '@/components/workspace/TakeoffPanel';
import { useWorkspaceStore, type LeftTab } from '@/store/workspace';

import { RecognitionPanel } from './RecognitionPanel';

export interface ISheetLeftTab {
  readonly id: LeftTab;
  readonly label: string;
  /** Почему раздел закрыт; нет - открыт. */
  readonly hint?: string;
}

interface ISheetLeftProps {
  /** Разделы панели; один - ряда вкладок нет. */
  readonly tabs: readonly ISheetLeftTab[];
  readonly active: LeftTab;
  readonly list: ComponentProps<typeof SheetList>;
  readonly recognition: ComponentProps<typeof RecognitionPanel>;
  readonly takeoff: ComponentProps<typeof TakeoffPanel>;
}

/** Левая панель: листы, а при обмере и показе распознавания - ещё их разделы. */
export const SheetLeft: FC<ISheetLeftProps> = ({ tabs, active, list, recognition, takeoff }) => {
  const setLeftTab = useWorkspaceStore((state) => state.setLeftTab);
  return (
    <>
      {tabs.length > 1 && (
        <div
          role="tablist"
          aria-label="Разделы панели"
          className="scroll-area flex flex-none overflow-x-auto border-b border-border"
        >
          {tabs.map(({ id, label, hint }) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={active === id}
              disabled={hint !== undefined}
              title={hint ? `${label} — ${hint}` : label}
              onClick={() => setLeftTab(id)}
              className={cx(
                'flex-1 border-r border-border px-[var(--s-3)] py-[var(--s-3)] text-xs whitespace-nowrap transition-colors last:border-r-0 hover:text-text focus-visible:-outline-offset-2 disabled:cursor-not-allowed disabled:opacity-40 max-lg:min-h-[44px]',
                active === id ? 'text-text shadow-[inset_0_-2px_0_var(--accent)]' : 'text-muted',
              )}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-auto overscroll-contain">
        {active === 'documents' && <SheetList {...list} />}
        {active === 'recognition' && <RecognitionPanel {...recognition} />}
        {active === 'takeoff' && <TakeoffPanel {...takeoff} />}
      </div>
    </>
  );
};
