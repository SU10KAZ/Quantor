import type { CadMonolithSheetRead, CadPipelineSheetRead } from '@quantor/api-client';

export type SheetState = CadPipelineSheetRead['state'];

/** Строка маски КР листа; `null` - строки нет. */
export type SheetMask = Pick<CadMonolithSheetRead, 'has_masks'> & { readonly mask_status: string };

/**
 * Одно состояние листа по CAD и маскам КР; на сервере то же правило - `merged_state`. Первое подходящее:
 * 1. есть маски, `approved` - `done`: «принят» решает только человек;
 * 2. есть маски, любой другой статус, в том числе `ready`, - `review`;
 * 3. масок нет, работа CAD есть - состояние CAD;
 * 4. масок нет, строка КР `failed` - `failed`;
 * 5. масок нет, строка КР есть, задание тома КР в очереди или идёт - `running`;
 * 6. остальное - `idle`.
 */
export const mergedSheetState = (
  cad: SheetState | null,
  mask: SheetMask | null,
  volumeRunning: boolean,
): SheetState => {
  if (mask?.has_masks) return mask.mask_status === 'approved' ? 'done' : 'review';
  if (cad !== null && cad !== 'idle') return cad;
  if (mask?.mask_status === 'failed') return 'failed';
  return mask !== null && volumeRunning ? 'running' : 'idle';
};

/**
 * Лист тома КР, на котором конвейер CAD не запускали: его строит задание тома, поэтому шаги и кнопки
 * построения АР к нему не относятся. Если CAD на листе уже был, шаги остаются.
 */
export const isVolumeOnly = (
  cad: Pick<CadPipelineSheetRead, 'state' | 'convert'> | null,
  mask: SheetMask | null,
): boolean => mask !== null && (cad === null || (cad.state === 'idle' && cad.convert === null));

export const VOLUME_ONLY_HINT =
  'Лист КР строится вместе со всем томом: запуск — на «Обзоре», в строке документа, блок «Расчёт листов».';

/** Состояние решила строка КР (правила 1, 2, 4, 5): подробности этапов CAD к нему не относятся. */
export const isStateByMask = (
  cad: SheetState | null,
  mask: SheetMask | null,
  volumeRunning: boolean,
): boolean =>
  mask !== null &&
  (mask.has_masks ||
    ((cad ?? 'idle') === 'idle' && mergedSheetState(cad, mask, volumeRunning) !== 'idle'));
