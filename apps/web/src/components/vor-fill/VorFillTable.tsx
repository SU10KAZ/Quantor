import type { VorFillItemRead, VorObjectRead } from '@quantor/api-client';
import type { FC } from 'react';

import { cx } from '@/components/ui';
import { TEXT_BUTTON } from '@/components/volumes/cells';
import { vorItemTitle } from '@/lib/cad/vor';
import { differenceText, quantityText, STATUS_CLASSES, STATUS_LABELS } from '@/lib/vor-fill/format';
import { groupOnSheet } from '@/lib/vor-fill/sheet-links';
import { itemDifference } from '@/lib/volumes/table-model';

import { SheetLinks } from './SheetLinks';

/**
 * Позиции ВОР, связанные с объектами Quantor: количество Заказчика, принятое количество Quantor,
 * разница и статус. Количество Заказчика только показано; Quantor - сумма связанных объектов от
 * движка. Пока часть листов не принята, разницы нет. На телефоне строка - карточка.
 */

interface ITableProps {
  readonly projectId: string;
  /** Объекты проекта: по ним видно, какая из групп позиции есть на листе. */
  readonly objects: readonly VorObjectRead[];
  readonly items: readonly VorFillItemRead[];
  /** Вместо приглашения связать, когда строки скрыл фильтр. */
  readonly emptyText?: string;
  /** Открыть трассировку позиции; без обработчика кнопки нет. */
  readonly onTrace?: (row: VorFillItemRead) => void;
}

const CELL =
  'py-[var(--s-2)] align-top max-md:block md:px-[var(--s-4)] md:py-[var(--s-4)] md:table-cell';
const NUMBER = `${CELL} tabular md:text-right`;
const LABEL = 'mr-[var(--s-3)] text-muted md:hidden';
const HEAD = 'px-[var(--s-4)] py-[var(--s-3)] text-xs font-normal text-muted';

const Quantor: FC<{ readonly row: VorFillItemRead }> = ({ row }) => (
  <>
    {/* 0 - в принятых листах конструкции нет, `null` - количество не определено. */}
    {row.accepted_quantity == null
      ? 'нет данных'
      : quantityText(row.accepted_quantity || null, row.unit)}
    {row.awaiting && (
      <span className="block text-xs text-muted">
        {row.review_quantity
          ? `ещё ${quantityText(row.review_quantity, row.unit)} на проверке`
          : 'часть листов на проверке'}
      </span>
    )}
  </>
);

export const VorFillTable: FC<ITableProps> = ({
  projectId,
  objects,
  items,
  emptyText = 'Связанных позиций пока нет: свяжите объекты Quantor со строками ВОР ниже.',
  onTrace,
}) => {
  if (items.length === 0) return <p className="m-0 text-sm text-muted">{emptyText}</p>;
  return (
    <table className="block w-full border-collapse text-left text-sm md:table">
      <thead className="sr-only md:not-sr-only md:table-header-group">
        <tr>
          <th className={cx(HEAD, 'pl-0')}>Позиция ВОР</th>
          <th className={cx(HEAD, 'text-right')}>Заказчик</th>
          <th className={cx(HEAD, 'text-right')}>Quantor, принято</th>
          <th className={cx(HEAD, 'text-right')}>Quantor − ВОР</th>
          <th className={HEAD}>Статус</th>
        </tr>
      </thead>
      <tbody className="block md:table-row-group">
        {items.map((row) => {
          const difference = itemDifference(row);
          // Сравнение ещё не состоялось: «Совпало» и «Расходится» говорили бы о неокончательном числе.
          const open =
            difference.state === 'words' && (row.status === 'match' || row.status === 'differs');
          return (
            <tr
              key={row.item.id}
              className="block border-t border-border py-[var(--s-3)] md:table-row md:py-0"
            >
              <td className={cx(CELL, 'min-w-0 [overflow-wrap:anywhere] md:pl-0')}>
                <span className="text-text">{vorItemTitle(row.item)}</span>
                <SheetLinks
                  projectId={projectId}
                  sources={row.sources}
                  groupFor={(source) => groupOnSheet(row.group_keys, objects, source)}
                />
                {row.note && <span className="block text-muted">{row.note}</span>}
                {row.missing_group_keys.length > 0 && (
                  <span className="block text-warning">
                    Связанных объектов нет в проекте: {row.missing_group_keys.length}
                  </span>
                )}
                {/* Ни одного связанного объекта в проекте нет - показывать нечего. */}
                {onTrace && row.group_keys.length > row.missing_group_keys.length && (
                  <button
                    type="button"
                    aria-label={`Трассировка: ${vorItemTitle(row.item)}`}
                    onClick={() => onTrace(row)}
                    className={TEXT_BUTTON}
                  >
                    Трассировка
                  </button>
                )}
              </td>
              <td className={cx(NUMBER, 'md:whitespace-nowrap')}>
                <span className={LABEL}>Заказчик</span>
                {row.item.quantity === null
                  ? '—'
                  : `${quantityText(row.customer_quantity, null)} ${row.item.unit ?? ''}`.trim()}
              </td>
              <td className={NUMBER}>
                <span className={LABEL}>Quantor, принято</span>
                <Quantor row={row} />
              </td>
              <td className={cx(NUMBER, 'md:whitespace-nowrap')}>
                <span className={LABEL}>Quantor − ВОР</span>
                {difference.state === 'value' ? (
                  differenceText(row)
                ) : (
                  <span title={difference.reason} className="text-muted">
                    {difference.text}
                  </span>
                )}
              </td>
              <td
                className={cx(
                  CELL,
                  open ? 'text-muted' : cx('font-medium', STATUS_CLASSES[row.status]),
                )}
              >
                <span className={cx(LABEL, 'font-normal')}>Статус</span>
                {open ? difference.reason : STATUS_LABELS[row.status]}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
};
