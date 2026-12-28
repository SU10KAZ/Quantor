'use client';

import type { VorObjectSourceRead } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { sheetKey } from '@/lib/vor-fill/sheet-links';

import { SheetLink } from './SheetLink';

/** Листы-источники ссылками на рабочую область; больше пяти - остальные по «ещё N». */

const SHOWN = 5;

const TAP =
  'inline-flex min-h-[44px] items-center [-webkit-tap-highlight-color:transparent] [touch-action:manipulation] md:min-h-[24px]';

interface ISheetLinksProps {
  readonly projectId: string;
  readonly sources: readonly VorObjectSourceRead[];
  /** Группа, которую выбрать на листе; `null` - просто открыть лист. */
  readonly groupFor: (source: VorObjectSourceRead) => string | null;
}

export const SheetLinks: FC<ISheetLinksProps> = ({ projectId, sources, groupFor }) => {
  const [all, setAll] = useState(false);
  if (sources.length === 0) return null;
  const hidden = sources.length - SHOWN;
  return (
    <span className="flex flex-wrap items-center gap-x-[var(--s-4)] md:gap-y-[var(--s-1)]">
      {(all ? sources : sources.slice(0, SHOWN)).map((source) => (
        <SheetLink
          key={sheetKey(source)}
          projectId={projectId}
          source={source}
          groupKey={groupFor(source)}
        />
      ))}
      {hidden > 0 && (
        <button
          type="button"
          aria-expanded={all}
          onClick={() => setAll((value) => !value)}
          className={`${TAP} min-w-[44px] cursor-pointer text-muted hover:text-text`}
        >
          {all ? 'свернуть' : `ещё ${hidden}`}
        </button>
      )}
    </span>
  );
};
