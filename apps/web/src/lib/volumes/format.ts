import type { VorQuantityRead } from '@quantor/api-client';

import { formatNumber } from '@/lib/cad/view-format';
import { UNIT_LABELS } from '@/lib/vor-fill/format';

import type { VolumeUnit } from './table-model';

/** Числа таблицы «Объёмы»: столбец ровный, но малая величина не превращается в «0,0». */

export const volumeText = (value: number, unit: VolumeUnit): string => {
  if (unit === 'pcs') return formatNumber(value, 0);
  if (value !== 0 && Math.abs(value) < 1) return formatNumber(value, 3);
  return value.toLocaleString('ru-RU', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
};

/** «+4,9», «−6,4»: знак - минус, а не дефис. */
export const signedText = (value: number, unit: VolumeUnit): string => {
  const text = volumeText(Math.abs(value), unit);
  return value === 0 ? text : `${value > 0 ? '+' : '−'}${text}`;
};

export const quantityWithUnit = (quantity: VorQuantityRead): string =>
  `${volumeText(quantity.value, quantity.unit)} ${UNIT_LABELS[quantity.unit]}`;

export const quantitiesText = (quantities: readonly VorQuantityRead[]): string =>
  quantities.map(quantityWithUnit).join(' · ');
