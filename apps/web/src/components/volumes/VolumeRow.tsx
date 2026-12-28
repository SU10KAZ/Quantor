'use client';

import { useState, type FC } from 'react';

import { cx } from '@/components/ui';
import { plural } from '@/lib/format';
import { UNIT_LABELS } from '@/lib/vor-fill/format';
import { placeText, type IVolumeRow, type VolumeKind } from '@/lib/volumes/table-model';

import { ROW, ROW_BUTTON, TEXT_BUTTON, TITLE_CELL, UNIT_CELL, NUMBER_CELL } from './cells';
import { Chevron } from './Chevron';
import { FloorEntryRow } from './FloorEntryRow';
import { originKey, type IOrigin } from './origin';
import { PartCells } from './PartCells';
import { VolumeRowDetails, type ILinkTarget } from './VolumeRowDetails';
import { VorCells, type VorState } from './VorCells';

const SHOWN = 4;
const FLOORS = ['этаж', 'этажа', 'этажей'] as const;
const SHEETS = ['лист', 'листа', 'листов'] as const;

export interface IVolumeRowActions {
  readonly projectId: string;
  /** `null` - ВОР не загружен: вместо его колонок стоят листы. */
  readonly vorState: VorState | null;
  readonly canLink: boolean;
  readonly selectedKey: string | null;
  readonly onSelect: (origin: IOrigin) => void;
  readonly onLink: (target: ILinkTarget) => void;
  readonly onOpenLinks: () => void;
}

interface IVolumeRowProps extends IVolumeRowActions {
  readonly kind: VolumeKind;
  readonly row: IVolumeRow;
  readonly incompleteReason: string | null;
}

// Те же цвета, что у конструкций на листе; у дверей и слоёв отделки своего цвета там нет.
const swatch = (kind: VolumeKind, key: string): string | null => {
  if (key.startsWith('floor_slab')) return 'bg-[var(--cad-construction-slab)]';
  if (kind === 'concrete') return 'bg-[var(--cad-construction-monolith)]';
  return kind === 'masonry' ? 'bg-[var(--cad-construction-masonry)]' : null;
};

export const VolumeRow: FC<IVolumeRowProps> = ({ kind, row, incompleteReason, ...actions }) => {
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  const { projectId, vorState, canLink, selectedKey, onSelect, onLink, onOpenLinks } = actions;
  const tailSpan = vorState === null ? 1 : 2;
  const color = swatch(kind, row.key);
  const hidden = row.entries.length - SHOWN;
  // «Ещё 1 этаж» заняла бы ту же строку, что и сам этаж.
  const folded = hidden > 1 && !all;
  const sheets = new Set(
    row.entries.map(({ source }) => `${source.revision_id}:${source.page_index}`),
  ).size;

  return (
    <>
      <tr className={cx(ROW, 'text-md')}>
        <th scope="row" className={TITLE_CELL}>
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
            className={ROW_BUTTON}
          >
            <Chevron open={open} />
            {color !== null && (
              <span
                aria-hidden="true"
                className={cx('size-[12px] flex-none rounded-[3px]', color)}
              />
            )}
            <span className={cx('min-w-0 [overflow-wrap:anywhere]', open && 'font-semibold')}>
              {row.title}
            </span>
          </button>
        </th>
        <td className={UNIT_CELL}>{UNIT_LABELS[row.unit]}</td>
        <PartCells unit={row.unit} parts={row.parts} total={row.total} strong />
        {vorState === null ? (
          <td className={cx(NUMBER_CELL, 'text-muted max-md:hidden')}>
            {sheets} {plural(sheets, SHEETS)}
          </td>
        ) : (
          <VorCells row={row} state={vorState} onOpenLinks={onOpenLinks} />
        )}
      </tr>
      {open && (
        <>
          {(folded ? row.entries.slice(0, SHOWN) : row.entries).map((entry) => {
            const origin: IOrigin = { row, entry };
            return (
              <FloorEntryRow
                key={entry.key}
                projectId={projectId}
                origin={origin}
                label={placeText(entry)}
                selected={selectedKey === originKey(origin)}
                linkSpan={tailSpan}
                onSelect={onSelect}
              />
            );
          })}
          {hidden > 1 && (
            <tr className="border-t border-border bg-surface-muted/50 max-md:block md:table-row">
              <td colSpan={4 + tailSpan} className="max-md:block max-md:px-[var(--s-4)]">
                <button
                  type="button"
                  aria-expanded={all}
                  onClick={() => setAll((value) => !value)}
                  className={cx(TEXT_BUTTON, 'text-sm md:ml-[var(--s-7)] md:min-h-[40px]')}
                >
                  {all ? 'Свернуть этажи' : `Ещё ${hidden} ${plural(hidden, FLOORS)}`}
                </button>
              </td>
            </tr>
          )}
          <VolumeRowDetails
            row={row}
            incompleteReason={incompleteReason}
            canLink={canLink}
            colSpan={4 + tailSpan}
            onLink={onLink}
          />
        </>
      )}
    </>
  );
};
