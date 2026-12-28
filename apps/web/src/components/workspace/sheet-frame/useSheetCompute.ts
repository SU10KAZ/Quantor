'use client';

import type { CadPipelineSheetRead } from '@quantor/api-client';
import { useEffect, useRef, useState } from 'react';

import {
  CONVERT_UP_TO_DATE,
  type ICadConvertConfirmProps,
} from '@/components/workspace/cad/CadConvertConfirm';
import type { IWorkspaceCadConvert } from '@/components/workspace/cad/types';
import { cadErrorText } from '@/lib/cad/errors';
import { convertStep } from '@/lib/cad/pipeline';
import { useCreateCadJob } from '@/lib/cad/queries';

import type { ISheetNote } from './SheetNotes';

export interface ISheetCompute {
  readonly pending: boolean;
  /** Почему расчёт не начался; относится к листу, на котором его запускали. */
  readonly note: ISheetNote | null;
  /** Запустить расчёт; у посчитанного листа - сначала вопрос. */
  readonly start: () => void;
  /** Вопрос перед повторным расчётом; `null` - расчёта у листа ещё не было. */
  readonly confirm: ICadConvertConfirmProps | null;
}

/**
 * «Посчитать лист» - тот же запуск, что в «Обработке листа»: одна страница, масштаб берёт сервер.
 * Контуры чертежа уже построены - это повторный расчёт, и о потерях спрашивают так же, как там.
 */
export const useSheetCompute = (
  convert: IWorkspaceCadConvert | null,
  pipelineSheet: CadPipelineSheetRead | null,
): ISheetCompute => {
  const create = useCreateCadJob(convert?.projectId ?? '', convert?.revisionId ?? '');
  const [result, setResult] = useState<{ sheet: string; note: ISheetNote } | null>(null);
  /** Лист, о котором спросили: ушли с него - вопроса нет. */
  const [asking, setAsking] = useState<string | null>(null);
  // Синхронная защита от двойного нажатия: isPending обновляется после рендера.
  const launching = useRef(false);
  const sheet = convert?.sheetId ?? null;
  const shown = useRef(sheet);
  useEffect(() => {
    shown.current = sheet;
  }, [sheet]);

  const again = pipelineSheet !== null && convertStep(pipelineSheet).state === 'done';
  const currentJobId = again ? (pipelineSheet.convert?.job_id ?? null) : null;

  const launch = () => {
    if (!convert || launching.current || create.isPending) return;
    launching.current = true;
    setResult(null);
    const say = (tone: ISheetNote['tone'], text: string) =>
      setResult({ sheet: convert.sheetId, note: { tone, text } });
    create.mutate(
      { pages: [convert.pageIndex], autoScale: true },
      {
        onSuccess: (job) => {
          // Неповторяемый отказ сервер возвращает как есть: показываем причину, а не открываем задание.
          if (job.status === 'failed' && !job.retryable) {
            say(
              'alert',
              job.retry_blocked_reason ?? 'Расчёт листа завершился ошибкой, повторить его нельзя.',
            );
            return;
          }
          if (again && job.job_id === currentJobId) {
            say('note', CONVERT_UP_TO_DATE);
            return;
          }
          // Пока шёл запрос, человек мог уйти на другой лист: обратно его не возвращаем.
          if (shown.current !== convert.sheetId) return;
          convert.onJobCreated(job.job_id, job.requested_pages ?? [convert.pageIndex]);
        },
        onError: (error) => say('alert', cadErrorText(error)),
        onSettled: () => {
          launching.current = false;
          setAsking(null);
        },
      },
    );
  };

  return {
    pending: create.isPending,
    note: result !== null && result.sheet === sheet ? result.note : null,
    start: () => (again ? setAsking(sheet) : launch()),
    confirm: again
      ? {
          open: asking !== null && asking === sheet,
          busy: create.isPending,
          onClose: () => setAsking(null),
          onConfirm: launch,
        }
      : null,
  };
};
