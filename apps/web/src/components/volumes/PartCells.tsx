import type { FC } from 'react';

import { cx } from '@/components/ui';
import type { Amount, IParts, VolumeUnit } from '@/lib/volumes/table-model';

import { AmountText } from './AmountText';
import { CELL_LABEL, NUMBER_CELL } from './cells';

interface IPartCellsProps {
  readonly unit: VolumeUnit;
  readonly parts: IParts | null;
  /** Итог без разделения по приёмке: стоит на месте обеих частей. */
  readonly total: Amount;
  readonly strong?: boolean;
}

/** «Принято» и «На проверке». Старый итог на части не делится и за принятое не выдаётся. */
export const PartCells: FC<IPartCellsProps> = ({ unit, parts, total, strong = false }) =>
  parts === null ? (
    <td colSpan={2} className={cx(NUMBER_CELL, 'max-md:col-span-2')}>
      <span className={CELL_LABEL}>Всего</span>
      <AmountText amount={total} unit={unit} />
      <span className="block text-xs text-muted">принятое не отделено</span>
    </td>
  ) : (
    <>
      <td className={cx(NUMBER_CELL, 'font-semibold', strong && 'max-md:text-lg')}>
        <span className={CELL_LABEL}>Принято</span>
        <AmountText amount={parts.accepted} unit={unit} />
      </td>
      <td className={cx(NUMBER_CELL, 'text-muted')}>
        <span className={CELL_LABEL}>На проверке</span>
        <AmountText amount={parts.review} unit={unit} />
      </td>
    </>
  );
