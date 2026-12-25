'use client';

import type { VorObjectSourceRead } from '@quantor/api-client';
import Link from 'next/link';
import { useState, type FC } from 'react';

import { sheetPosition } from '@/lib/cad/workspace-url';
import { useSheets } from '@/lib/queries';
import { sheetHref, sheetKey } from '@/lib/vor-fill/sheet-links';

/** Листы-источники ссылками на рабочую область; больше пяти - остальные по «ещё N». */

const SHOWN = 5;

const TAP =
  'inline-flex min-h-[44px] items-center [-webkit-tap-highlight-color:transparent] [touch-action:manipulation] md:min-h-[24px]';

interface ISheetLinkProps {
  readonly projectId: string;
  readonly source: VorObjectSourceRead;
  readonly groupKey: string | null;
}

// Позиция - по списку листов ревизии (запрос общий на ревизию), без него - индекс страницы + 1.
const SheetLink: FC<ISheetLinkProps> = ({ projectId, source, groupKey }) => {
  const sheets = useSheets(source.revision_id);
  const position =
    sheetPosition(sheets.data?.items ?? [], source.page_index) ?? source.page_index + 1;
  return (
    <Link
      href={sheetHref(projectId, source, position, groupKey)}
      title={source.note ?? undefined}
      className={`${TAP} text-accent underline-offset-4 [overflow-wrap:anywhere] hover:underline`}
    >
      {source.label}
    </Link>
  );
};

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
