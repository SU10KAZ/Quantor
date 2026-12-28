'use client';

import type { FC } from 'react';

import { SheetStatusMark } from '@/components/cad/SheetStatusMark';
import { cx } from '@/components/ui';
import { SheetLink } from '@/components/vor-fill/SheetLink';
import { UNIT_LABELS } from '@/lib/vor-fill/format';

import { AmountText } from './AmountText';
import { CELL_LABEL, NUMBER_CELL, ROW, ROW_BUTTON, TITLE_CELL, UNIT_CELL } from './cells';
import { entryStatus } from './entry-status';
import type { IOrigin } from './origin';

interface IFloorEntryRowProps {
  readonly projectId: string;
  readonly origin: IOrigin;
  /** Подпись строки: этаж - в разрезе конструкции, конструкция - в разрезе этажа. */
  readonly label: string;
  readonly selected: boolean;
  /** Сколько колонок занимает ссылка на лист. */
  readonly linkSpan: number;
  readonly linkText?: string;
  readonly onSelect: (origin: IOrigin) => void;
}

/** Вклад одного листа: состояние, величина в своей колонке и ссылка на лист. */
export const FloorEntryRow: FC<IFloorEntryRowProps> = ({
  projectId,
  origin,
  label,
  selected,
  linkSpan,
  linkText,
  onSelect,
}) => {
  const { row, entry } = origin;
  const part = entry.accepted ? 'Принято' : 'На проверке';
  const amount = (
    <>
      <span className={CELL_LABEL}>{entry.accepted === null ? 'Всего' : part}</span>
      <AmountText amount={entry.amount} unit={row.unit} />
    </>
  );
  return (
    <tr
      className={cx(
        ROW,
        selected ? 'bg-accent-soft' : 'bg-surface-muted/50',
        'max-md:px-[var(--s-4)]',
      )}
    >
      <th scope="row" className={TITLE_CELL}>
        <button
          type="button"
          aria-pressed={selected}
          onClick={() => onSelect(origin)}
          className={cx(ROW_BUTTON, 'md:min-h-[40px] md:pl-[var(--s-7)]')}
        >
          <SheetStatusMark status={entryStatus(entry)} named />
          <span className="min-w-0 [overflow-wrap:anywhere]">{label}</span>
        </button>
      </th>
      <td className={UNIT_CELL}>{UNIT_LABELS[row.unit]}</td>
      {entry.accepted === null ? (
        <td colSpan={2} className={NUMBER_CELL}>
          {amount}
        </td>
      ) : (
        <>
          <td className={cx(NUMBER_CELL, !entry.accepted && 'max-md:hidden')}>
            {entry.accepted && amount}
          </td>
          <td className={cx(NUMBER_CELL, entry.accepted && 'max-md:hidden')}>
            {!entry.accepted && amount}
          </td>
        </>
      )}
      <td
        colSpan={linkSpan}
        className="text-sm max-md:col-span-2 max-md:self-end md:px-[var(--s-4)] md:text-right"
      >
        <SheetLink
          projectId={projectId}
          source={entry.source}
          groupKey={row.key}
          withIcon
          text={linkText}
        />
      </td>
    </tr>
  );
};
