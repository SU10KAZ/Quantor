import type { CadMonolithSheetRead, CadPipelineSheetRead } from '@quantor/api-client';

import { reviewState } from './manual-mask-review';
import { nextUnreviewed, type IReviewTarget } from './sheet-results';
import { mergedSheetState } from './sheet-state';

export type QueueRow = Parameters<typeof nextUnreviewed>[0][number];

export interface IReviewQueueInput {
  /** Листы ревизии из конвейера. */
  readonly sheets: readonly CadPipelineSheetRead[];
  /** Строки КР по индексу страницы: листа с контурами КР в конвейере может не быть. */
  readonly masks: ReadonlyMap<number, CadMonolithSheetRead>;
  /** Задание тома КР в очереди или идёт. */
  readonly volumeRunning: boolean;
  /** Действующая публикация тома КР: по ней видно, что замечание ждёт повторной сверки. */
  readonly publication?: string;
  /** Подпись листа, которого в конвейере нет. */
  readonly labelOf: (pageIndex: number) => string | null;
  /** Открытый лист: его виды в очереди остаются при любом состоянии. */
  readonly currentPage: number;
}

export interface IReviewQueue {
  readonly ready: readonly QueueRow[];
  /** Листы КР на доработке: ждут новых контуров, предлагаются последними. */
  readonly returned: readonly QueueRow[];
}

/** Лист КР решают целиком: в очереди он - один вид без задания. */
export const MASK_VIEW = 1;
export const maskJobId = (sheet: Pick<CadMonolithSheetRead, 'id'>): string => `mask:${sheet.id}`;

const maskRow = (sheet: CadMonolithSheetRead, label: string | null): QueueRow => ({
  page_index: sheet.page_index - 1,
  page_label: label,
  convert: { job_id: maskJobId(sheet) },
  views: [
    {
      view: MASK_VIEW,
      has_dxf: true,
      approved: sheet.mask_status === 'approved',
      open_remarks: 0,
    },
  ],
});

/** Непроверенные листы ревизии, АР и КР вместе, - по единому состоянию листа (`mergedSheetState`). */
export const reviewQueue = ({
  sheets,
  masks,
  volumeRunning,
  publication,
  labelOf,
  currentPage,
}: IReviewQueueInput): IReviewQueue => {
  const ready: QueueRow[] = sheets.filter((row) => {
    const mask = masks.get(row.page_index) ?? null;
    if (mask?.has_masks) return false;
    return (
      row.page_index === currentPage ||
      mergedSheetState(row.state, mask, volumeRunning) === 'review'
    );
  });
  const returned: QueueRow[] = [];
  const labels = new Map(sheets.map((row) => [row.page_index, row.page_label]));
  for (const [page, sheet] of masks) {
    if (!sheet.has_masks || mergedSheetState(null, sheet, volumeRunning) !== 'review') continue;
    const status = reviewState(sheet, publication);
    // Контуры не достроены: принимать на листе ещё нечего.
    if (status === 'blocked') continue;
    const row = maskRow(sheet, labels.get(page) ?? labelOf(page));
    (status === 'returned' ? returned : ready).push(row);
  }
  return { ready, returned };
};

/** Следующий непроверенный; `skip` - решение, которое ещё не дошло до ответа сервера. */
export const nextInQueue = (
  { ready, returned }: IReviewQueue,
  current: { readonly pageIndex: number; readonly view: number },
  skip: { readonly jobId: string; readonly pageIndex: number; readonly view: number } | null,
): IReviewTarget | null => {
  // Вид остаётся в списке: по их числу понятно, нужно ли называть вид в адресе.
  const decided = (row: QueueRow): QueueRow =>
    skip === null || row.convert?.job_id !== skip.jobId || row.page_index !== skip.pageIndex
      ? row
      : {
          ...row,
          views: row.views.map((view) =>
            view.view === skip.view ? { ...view, approved: true, open_remarks: 0 } : view,
          ),
        };
  return (
    nextUnreviewed(ready.map(decided), current) ?? nextUnreviewed(returned.map(decided), current)
  );
};
