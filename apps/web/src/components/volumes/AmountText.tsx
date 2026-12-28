import type { FC } from 'react';

import { UNIT_LABELS } from '@/lib/vor-fill/format';
import { volumeText } from '@/lib/volumes/format';
import type { Amount, VolumeUnit } from '@/lib/volumes/table-model';

interface IAmountTextProps {
  readonly amount: Amount;
  readonly unit: VolumeUnit;
}

/** Величина ячейки: число, прочерк или «нет данных». Единица стоит рядом только в карточке телефона. */
export const AmountText: FC<IAmountTextProps> = ({ amount, unit }) => {
  if (amount.state === 'none') return <span className="text-muted">—</span>;
  if (amount.state === 'unknown') {
    return <span className="text-xs font-normal text-muted">нет данных</span>;
  }
  return (
    <>
      <span className="whitespace-nowrap">
        {volumeText(amount.value, unit)}
        <span className="font-normal text-muted md:hidden"> {UNIT_LABELS[unit]}</span>
      </span>
      {amount.incomplete && <span className="block text-xs font-normal text-warning">неполно</span>}
    </>
  );
};
