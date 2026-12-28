'use client';

import type { ProjectVolumesRead } from '@quantor/api-client';
import type { FC } from 'react';

import { Button, type ButtonVariant } from '@/components/ui';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';
import { isUndivided } from '@/lib/volumes/table-model';
import type { useComputeVolumes } from '@/lib/volumes/queries';

export type VolumesCalculation = ReturnType<typeof useComputeVolumes>;

interface IComputeButtonProps {
  readonly calc: VolumesCalculation;
  readonly label: string;
  readonly variant?: ButtonVariant;
}

export const ComputeButton: FC<IComputeButtonProps> = ({ calc, label, variant = 'default' }) => (
  <Button
    variant={variant}
    loading={calc.phase !== null}
    onClick={calc.compute}
    className="max-md:min-h-[44px]"
  >
    {calc.phase === null ? label : calc.phase === 'queued' ? 'В очереди…' : 'Считаем объёмы…'}
  </Button>
);

const failureOf = (calc: VolumesCalculation, job: ProjectVolumesRead['job']): string | null => {
  if (calc.error !== null) {
    return `Расчёт не удался: ${extractMessage(calc.error) ?? errorMessage(extractCode(calc.error))}`;
  }
  if (job?.status === 'failed') return `Расчёт не удался: ${job.error_message ?? errorMessage('')}`;
  return job?.status === 'cancelled' ? 'Расчёт отменён.' : null;
};

interface IVolumesCalcProps {
  readonly calc: VolumesCalculation;
  readonly volumes: ProjectVolumesRead;
  /** Кнопка первого расчёта; `null` - она стоит в другом месте страницы. */
  readonly firstVariant: ButtonVariant | null;
}

/**
 * Расчёт объёмов: чего не хватает итогу, кнопка и ход. Прежний итог во время расчёта остаётся на
 * экране. Пересчёт доступен всегда: удаление зоны или шаблона признак устаревания не ловит.
 */
export const VolumesCalc: FC<IVolumesCalcProps> = ({ calc, volumes, firstVariant }) => {
  const pending = calc.phase !== null;
  const failure = pending ? null : failureOf(calc, volumes.job);
  const computed = volumes.computed_at !== null;
  const undivided = isUndivided(volumes);
  const notice = undivided
    ? 'Пересчитайте объёмы, чтобы увидеть принятое отдельно'
    : volumes.stale
      ? 'Есть новые листы'
      : null;
  return (
    <div className="flex flex-col gap-[var(--s-3)] text-sm">
      {computed ? (
        <div className="flex flex-wrap items-center gap-x-[var(--s-5)] gap-y-[var(--s-3)]">
          {notice !== null && (
            <span role="status" className="text-warning">
              {notice}
            </span>
          )}
          <ComputeButton calc={calc} label="Пересчитать" />
        </div>
      ) : (
        <>
          <p className="m-0 max-w-[70ch] text-muted">
            Объёмы по листам проекта ещё не считались. Расчёт сложит конструкции, двери, отделку и
            кровлю.
          </p>
          {firstVariant !== null && (
            <span>
              <ComputeButton calc={calc} label="Посчитать объёмы" variant={firstVariant} />
            </span>
          )}
        </>
      )}
      {pending && (
        <p role="status" className="m-0 text-muted">
          На большом проекте расчёт занимает до нескольких минут. Страницу можно закрыть.
        </p>
      )}
      {failure !== null && (
        <p role="alert" className="m-0 text-danger">
          {failure}
        </p>
      )}
    </div>
  );
};
