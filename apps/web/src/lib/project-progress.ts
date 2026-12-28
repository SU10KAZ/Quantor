import type { CadProjectSummaryRead } from '@quantor/api-client';

import type { SheetState } from '@/lib/cad/sheet-state';
import { plural } from '@/lib/format';
import { sheetStatusOf } from '@/lib/sheet-status';

/**
 * Ход проверки листов проекта по серверной сводке: пять состояний теми же словами, что в списке
 * листов (`lib/sheet-status.ts`), в порядке приняты, проверить, ошибка, считаются, не посчитаны.
 */

export type ProgressKey = SheetState;

export interface IProgressSegment {
  readonly key: ProgressKey;
  readonly label: string;
  readonly count: number;
}

export type SheetCounts = Pick<
  CadProjectSummaryRead,
  | 'sheets_total'
  | 'sheets_done'
  | 'sheets_review'
  | 'sheets_failed'
  | 'sheets_running'
  | 'sheets_idle'
>;

const segmentOf = (key: ProgressKey, count: number): IProgressSegment => ({
  key,
  label: sheetStatusOf(key).plural,
  count,
});

export const progressSegments = (counts: SheetCounts): readonly IProgressSegment[] => {
  const segments: readonly IProgressSegment[] = [
    segmentOf('done', counts.sheets_done),
    segmentOf('review', counts.sheets_review ?? 0),
    segmentOf('failed', counts.sheets_failed),
    segmentOf('running', counts.sheets_running),
    segmentOf('idle', counts.sheets_idle),
  ];
  // Идущий расчёт - состояние временное: в спокойном проекте его в списке нет.
  return segments.filter((segment) => segment.key !== 'running' || segment.count > 0);
};

// После «из» - родительный падеж: «из 1 листа», «из 21 листа», «из 2 листов».
const OF_SHEETS_FORMS = ['листа', 'листов', 'листов'] as const;

/** Готов только принятый человеком лист: посчитанный, но не проверенный, в счёт не идёт. */
export const progressTitle = (counts: SheetCounts): string =>
  `Принято ${counts.sheets_done} из ${counts.sheets_total} ${plural(
    counts.sheets_total,
    OF_SHEETS_FORMS,
  )}`;
