'use client';

import { useState, type FC } from 'react';

import { cx } from '@/components/ui';
import { plural } from '@/lib/format';
import { UNIT_LABELS } from '@/lib/vor-fill/format';
import type { IFloorLine, IFloorSection } from '@/lib/volumes/floors-model';
import { placeText } from '@/lib/volumes/table-model';

import {
  HEAD_CELL,
  HEAD_TITLE_CELL,
  HEAD_UNIT_CELL,
  ROW,
  ROW_BUTTON,
  TITLE_CELL,
  UNIT_CELL,
} from './cells';
import { Chevron } from './Chevron';
import { FloorEntryRow } from './FloorEntryRow';
import { originKey, type IOrigin } from './origin';
import { PartCells } from './PartCells';

interface IFloorsTableProps {
  readonly projectId: string;
  readonly floors: readonly IFloorSection[];
  readonly selectedKey: string | null;
  readonly onSelect: (origin: IOrigin) => void;
}

const LINES = ['строка', 'строки', 'строк'] as const;
const SHEETS = ['лист', 'листа', 'листов'] as const;

type IFloorActions = Omit<IFloorsTableProps, 'floors'>;

/** Конструкция этажа. С нескольких листов - сумма по этажу и под ней вклад каждого листа. */
const LineRows: FC<IFloorActions & { readonly line: IFloorLine }> = ({
  projectId,
  line: { row, entries, parts, total },
  selectedKey,
  onSelect,
}) => {
  const several = entries.length > 1;
  return (
    <>
      {several && (
        <tr className={cx(ROW, 'bg-surface-muted/50 max-md:px-[var(--s-4)]')}>
          <th
            scope="row"
            className={cx(
              TITLE_CELL,
              'md:py-[var(--s-4)] md:pl-[var(--s-7)] [overflow-wrap:anywhere]',
            )}
          >
            {row.title}
          </th>
          <td className={UNIT_CELL}>{UNIT_LABELS[row.unit]}</td>
          <PartCells unit={row.unit} parts={parts} total={total} />
          <td className="text-sm text-muted max-md:hidden md:px-[var(--s-4)] md:text-right">
            {entries.length} {plural(entries.length, SHEETS)}
          </td>
        </tr>
      )}
      {entries.map((entry) => {
        const origin: IOrigin = { row, entry };
        return (
          <FloorEntryRow
            key={entry.key}
            projectId={projectId}
            origin={origin}
            label={several ? entry.source.label : row.title}
            linkText={several ? 'Открыть лист' : undefined}
            selected={selectedKey === originKey(origin)}
            linkSpan={1}
            onSelect={onSelect}
          />
        );
      })}
    </>
  );
};

const FloorRows: FC<
  IFloorActions & { readonly floor: IFloorSection; readonly initial: boolean }
> = ({ projectId, floor, selectedKey, onSelect, initial }) => {
  const [open, setOpen] = useState(initial);
  return (
    <>
      <tr className="border-t border-border max-md:block md:table-row">
        <th scope="colgroup" colSpan={5} className="text-left font-normal max-md:block">
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
            className={cx(ROW_BUTTON, 'text-md md:min-h-[48px]')}
          >
            <Chevron open={open} />
            <span className="font-semibold">{placeText(floor)}</span>
            <span className="text-sm text-muted">
              {floor.lines.length} {plural(floor.lines.length, LINES)}
            </span>
          </button>
        </th>
      </tr>
      {open &&
        floor.lines.map((line) => (
          <LineRows
            key={line.key}
            projectId={projectId}
            line={line}
            selectedKey={selectedKey}
            onSelect={onSelect}
          />
        ))}
    </>
  );
};

/** «По этажам»: конструкции этажа. Общего итога этажа нет: разные конструкции не складываются. */
export const FloorsTable: FC<IFloorsTableProps> = ({ floors, ...rest }) => (
  <table
    aria-label="Объёмы по этажам"
    className="block w-full border-collapse border-b border-border text-md md:table"
  >
    <thead className="sr-only md:not-sr-only md:table-header-group">
      <tr>
        <th scope="col" className={HEAD_TITLE_CELL}>
          Этаж и конструкция
        </th>
        <th scope="col" className={HEAD_UNIT_CELL}>
          Ед.
        </th>
        <th scope="col" className={HEAD_CELL}>
          Принято
        </th>
        <th scope="col" className={HEAD_CELL}>
          На проверке
        </th>
        <th scope="col" className={HEAD_CELL}>
          Лист
        </th>
      </tr>
    </thead>
    <tbody className="block md:table-row-group">
      {floors.map((floor, at) => (
        <FloorRows key={floor.key} {...rest} floor={floor} initial={at === 0} />
      ))}
    </tbody>
  </table>
);
