import type { CadMonolithSheetRead } from '@quantor/api-client';

import type { IWorkspaceCadPipeline } from '@/components/workspace/cad/useWorkspaceCadPipeline';
import { hasRunningStep } from '@/lib/cad/pipeline';
import { isStateByMask, isVolumeOnly, mergedSheetState } from '@/lib/cad/sheet-state';

export interface ISheetProcess {
  /** Состояние решают контуры КР: этапы расчёта листа к нему не относятся. */
  readonly byMask: boolean;
  /** Лист строит задание тома КР: шагов и запуска расчёта по листам у него нет. */
  readonly volumeOnly: boolean;
  /** Этап идёт прямо сейчас, а не ждёт очереди. */
  readonly busy: boolean;
  /** Что идёт, что упало или что нужно от человека; `null` - добавить к состоянию нечего. */
  readonly detail: string | null;
}

/** Подробность к состоянию открытого листа: для подсказки в строке и для окна обработки. */
export const sheetProcessOf = (
  pipeline: Pick<IWorkspaceCadPipeline, 'sheet' | 'steps' | 'summary' | 'isPending' | 'isError'>,
  monolith: CadMonolithSheetRead | null,
  volumeRunning: boolean,
): ISheetProcess => {
  const cadState = pipeline.sheet?.state ?? null;
  const byMask = isStateByMask(cadState, monolith, volumeRunning);
  // Конвейер не прочитан - листа в нём ещё не видно, а не «расчёт не запускали».
  const volumeOnly =
    !pipeline.isPending && !pipeline.isError && isVolumeOnly(pipeline.sheet, monolith);
  return {
    byMask,
    volumeOnly,
    busy: byMask
      ? mergedSheetState(cadState, monolith, volumeRunning) === 'running'
      : hasRunningStep(pipeline.steps),
    detail: byMask || volumeOnly ? null : (pipeline.summary?.detail ?? null),
  };
};
