'use client';

import { useId, type FC } from 'react';

import { cx } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import type { IBriefRow } from '@/lib/cad/sheet-brief';
import { useStoredBoolean } from '@/lib/cad/useStoredBoolean';
import { useCompact } from '@/lib/use-compact';

import type { ISheetBrief } from './sheet-brief-model';
import { SheetBriefRow } from './SheetBriefRow';

interface ISheetBriefCardProps {
  readonly brief: ISheetBrief;
  /** «на проверке»; `null` - лист принят, оговорки нет. */
  readonly caption: string | null;
  readonly placement: 'float' | 'below3d' | 'sheet';
}

const contoursRow = ({ contours }: ISheetBrief): IBriefRow | null =>
  contours && {
    key: 'contours',
    color: null,
    label: 'Контуры',
    name: 'все контуры',
    value: contours.visibility === 'mixed' ? 'показаны частично' : null,
    lines: [],
    toggle: contours,
  };

/**
 * «На этом листе»: что посчитано и сколько. Свёрнутость помнится: на телефоне и планшете карточка
 * закрывает заметную часть чертежа и сначала свёрнута, поэтому ключи у них свои.
 */
export const SheetBriefCard: FC<ISheetBriefCardProps> = ({ brief, caption, placement }) => {
  const compact = useCompact();
  const place = placement === 'sheet' ? 'phone' : compact ? 'tablet' : null;
  const [open, setOpen] = useStoredBoolean(
    place === null ? 'quantor.sheet-card' : `quantor.sheet-card.${place}`,
    place === null,
  );
  const body = useId();
  const contours = contoursRow(brief);
  return (
    <section aria-label="На этом листе" className="flex min-h-0 flex-col">
      <h2 className="m-0 flex-none">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={body}
          onClick={() => setOpen(!open)}
          className="press flex w-full touch-manipulation items-center gap-[var(--s-4)] rounded-[var(--radius-xs)] px-[var(--s-3)] py-[6px] text-left hover:bg-surface-muted focus-visible:-outline-offset-2 max-lg:min-h-[44px]"
        >
          <span className="min-w-0 flex-1 text-sm font-semibold">На этом листе</span>
          {caption !== null && brief.rows.length > 0 && (
            <span className="flex-none text-xs font-normal text-muted">{caption}</span>
          )}
          <IconChevronRight
            aria-hidden="true"
            className={cx(
              'h-4 w-4 flex-none text-muted transition-transform duration-200 ease-out motion-reduce:transition-none',
              open ? 'rotate-90' : '-rotate-90',
            )}
          />
        </button>
      </h2>
      <div id={body} hidden={!open} className="flex min-h-0 flex-col [&[hidden]]:hidden">
        <div className="scroll-area min-h-0 overflow-y-auto overscroll-contain">
          {brief.rows.length > 0 && (
            <ul
              className={cx(
                'm-0 list-none p-0',
                // Под 3D места по ширине хватает на два столбца: карточка короче, сцена выше.
                placement === 'below3d' &&
                  'grid items-start grid-cols-[repeat(auto-fill,minmax(min(100%,240px),1fr))] gap-x-[var(--s-5)]',
              )}
            >
              {brief.rows.map((row) => (
                <li key={row.key}>
                  <SheetBriefRow row={row} />
                </li>
              ))}
            </ul>
          )}
          {brief.note !== null && (
            <p className="m-0 px-[var(--s-3)] py-[6px] text-xs text-muted [overflow-wrap:anywhere]">
              {brief.note}
            </p>
          )}
        </div>
        {contours && (
          // Вне прокрутки: длинный список не прячет переключатель всех контуров.
          <div className="mt-[var(--s-2)] flex-none border-t border-border pt-[var(--s-2)]">
            <SheetBriefRow row={contours} />
          </div>
        )}
      </div>
    </section>
  );
};
