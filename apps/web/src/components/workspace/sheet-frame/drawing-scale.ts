import type { CadScaleRead } from '@quantor/api-client';

import { formatCadScale, formatScaleFromMmPerPt, NO_VALUE } from '@/lib/cad/view-format';

import type { ISheetScale } from './SheetStrip';

/**
 * Масштаб чертежа под полосой. Первым - калибровка человека для обмера; без неё - масштаб вида CAD
 * этого листа (калибровка CAD или подбор движком по размерным цепочкам, ADR-0045). Надпись
 * «М 1:100» на чертеже портал не читает (ADR-0018).
 */
export const drawingScaleOf = (
  mmPerPt: string | number | null,
  cadScale: CadScaleRead | null,
): ISheetScale => {
  if (mmPerPt !== null)
    return { text: formatScaleFromMmPerPt(Number(mmPerPt)), source: 'калибровка листа' };
  const text = cadScale ? formatCadScale(cadScale) : NO_VALUE;
  if (!cadScale || text === NO_VALUE) return { text: null, source: null };
  return {
    text,
    source: cadScale.source
      ? 'указан вручную'
      : cadScale.passed && cadScale.hold_reasons.length === 0
        ? 'по размерам'
        : 'по размерам, не подтверждён',
  };
};
