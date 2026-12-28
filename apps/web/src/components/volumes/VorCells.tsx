import type { FC } from 'react';

import { cx } from '@/components/ui';
import { plural } from '@/lib/format';
import { quantityText, UNIT_LABELS } from '@/lib/vor-fill/format';
import { signedText, volumeText } from '@/lib/volumes/format';
import { rowDifference, type IVolumeRow, type VorMatch } from '@/lib/volumes/table-model';

import { CELL_LABEL, NUMBER_CELL, TEXT_BUTTON } from './cells';

export type VorState = 'loading' | 'error' | 'ready';

interface IVorCellsProps {
  readonly row: IVolumeRow;
  readonly state: VorState;
  /** Перейти к «Связи с ВОР»: там видны все позиции. */
  readonly onOpenLinks: () => void;
}

const POSITIONS = ['позиция', 'позиции', 'позиций'] as const;

/** Количество Заказчика: в единице строки - числом, в другой - со своей единицей. */
const CustomerQuantity: FC<{ readonly match: VorMatch; readonly row: IVolumeRow }> = ({
  match,
  row,
}) => {
  if (match.state === 'unlinked') return <span className="text-xs text-muted">нет в ВОР</span>;
  if (match.state === 'shared') {
    const [first, ...rest] = match.others;
    return (
      <span className="block text-xs text-muted [overflow-wrap:anywhere] md:ml-auto md:max-w-[180px]">
        {first === undefined ? 'общая позиция' : `общая позиция с «${first}»`}
        {rest.length > 0 && ` и ещё ${rest.length}`}
      </span>
    );
  }
  if (match.state === 'several') {
    return (
      <span className="text-xs text-muted">
        {match.items.length} {plural(match.items.length, POSITIONS)}
      </span>
    );
  }
  const { item } = match;
  if (item.customer_quantity === null) return <span className="text-muted">—</span>;
  if (item.unit !== row.unit) {
    return (
      <span className="whitespace-nowrap">
        {`${quantityText(item.customer_quantity, null)} ${item.item.unit ?? ''}`.trim()}
      </span>
    );
  }
  return (
    <span className="whitespace-nowrap">
      {volumeText(item.customer_quantity, row.unit)}
      <span className="text-muted md:hidden"> {UNIT_LABELS[row.unit]}</span>
    </span>
  );
};

/** «ВОР Заказчика» и «Quantor − ВОР». Разница - только готовым числом сервера, иначе словами. */
export const VorCells: FC<IVorCellsProps> = ({ row, state, onOpenLinks }) => {
  const match = row.vor;
  if (state !== 'ready' || match === null) {
    const text = state === 'error' ? 'не загрузилось' : 'сверяем…';
    return (
      <>
        <td className={cx(NUMBER_CELL, 'text-xs text-muted')}>
          <span className={CELL_LABEL}>ВОР Заказчика</span>
          {text}
        </td>
        <td className={cx(NUMBER_CELL, 'max-md:hidden')} />
      </>
    );
  }
  const difference =
    match.state === 'single' ? rowDifference(match.item, row.parts, row.total) : null;
  const linked = match.state === 'shared' || match.state === 'several';
  return (
    <>
      <td className={NUMBER_CELL}>
        <span className={CELL_LABEL}>ВОР Заказчика</span>
        <CustomerQuantity match={match} row={row} />
      </td>
      <td
        className={cx(
          NUMBER_CELL,
          'max-md:col-span-full',
          difference === null && !linked && 'max-md:hidden',
        )}
      >
        {difference !== null && (
          <>
            <span className="mr-[var(--s-3)] text-xs text-muted md:hidden">Quantor − ВОР</span>
            {difference.state === 'value' ? (
              <span className="whitespace-nowrap">{signedText(difference.value, row.unit)}</span>
            ) : (
              <span title={difference.reason} className="text-xs text-muted">
                {difference.text}
              </span>
            )}
          </>
        )}
        {linked && (
          <button type="button" onClick={onOpenLinks} className={`${TEXT_BUTTON} text-xs`}>
            смотреть связь
          </button>
        )}
      </td>
    </>
  );
};
