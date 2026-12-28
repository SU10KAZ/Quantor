'use client';

import type { CadMonolithSourceRead } from '@quantor/api-client';

import { Button } from '@/components/ui';
import { useCompareMonolith } from '@/lib/cad/monolith-source';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';
import { formatWhen } from '@/lib/format';

interface IMonolithSourceStatusProps {
  readonly projectId: string;
  readonly report: Pick<CadMonolithSourceRead, 'computed_at' | 'stale' | 'job'>;
}

/** Шапка отчёта «АР и КР»: когда сравнивали, не устарело ли, идёт ли сравнение и чем закончилось. */
export const MonolithSourceStatus = ({ projectId, report }: IMonolithSourceStatusProps) => {
  const { computed_at: computed, stale, job } = report;
  const { compute, phase, error } = useCompareMonolith(projectId, job);

  let failure: string | null = null;
  if (error !== null) {
    failure = `Сравнение не удалось: ${extractMessage(error) ?? errorMessage(extractCode(error))}`;
  } else if (job?.status === 'failed') {
    failure = `Сравнение не удалось: ${job.error_message ?? errorMessage('')}`;
  } else if (job?.status === 'cancelled') {
    failure = 'Сравнение отменено.';
  }

  let label = 'Сравнить';
  if (phase === 'queued') label = 'В очереди…';
  else if (phase === 'running') label = 'Сравниваем…';
  else if (failure !== null) label = 'Повторить';
  else if (computed) label = 'Пересчитать';

  return (
    <div className="flex flex-col gap-2">
      <p className="max-w-[72ch] min-w-0 text-muted">
        Стоят ли стены и колонны АР и КР на одних местах. Отчёт ничего не меняет: объёмы, ВОР, 3D и
        выгрузки считаются как раньше.
      </p>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Button
          variant={computed && !stale && failure === null ? 'default' : 'primary'}
          className="min-h-[44px] [touch-action:manipulation]"
          loading={phase !== null}
          onClick={compute}
        >
          {label}
        </Button>
        <span className="text-muted">
          {computed
            ? `Сравнение ${formatWhen(computed)}`
            : 'АР и КР этого проекта ещё не сравнивали.'}
        </span>
        {computed && stale && (
          <span role="status" className="text-warning">
            Устарело: после сравнения листы или их приёмка менялись
          </span>
        )}
      </div>
      {phase !== null && (
        <p role="status" className="text-muted">
          На большом объекте это занимает до минуты, не считая очереди. Страницу можно закрыть.
        </p>
      )}
      {failure !== null && phase === null && (
        <p role="alert" className="text-danger [overflow-wrap:anywhere]">
          {failure}
        </p>
      )}
    </div>
  );
};
