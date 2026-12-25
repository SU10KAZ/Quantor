'use client';

import Link from 'next/link';
import { useState, type FC, type ReactNode } from 'react';

import { Button, ErrorState, Skeleton } from '@/components/ui';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';
import { formatWhen } from '@/lib/format';
import { useComputeVolumes, useProjectVolumes } from '@/lib/volumes/queries';

import { ProjectVolumesTable } from './ProjectVolumesTable';

/**
 * «Объёмы» на главной проекта (ADR-0067): сохранённый итог расчёта по листам. Открытие страницы
 * ничего не считает; расчёт - по кнопке, заданием очереди. Прежний итог во время расчёта остаётся
 * на экране. Данных ВОР Заказчика здесь нет.
 */

const LINK =
  'inline-flex min-h-[44px] items-center text-accent underline-offset-4 hover:underline md:min-h-[var(--h-ctl)]';
const TOGGLE =
  'flex min-h-[44px] w-full cursor-pointer items-center gap-[var(--s-2)] text-left text-muted hover:text-text [-webkit-tap-highlight-color:transparent] [touch-action:manipulation] md:min-h-[32px]';

const Lines: FC<{ readonly title: string; readonly lines: readonly string[] }> = ({
  title,
  lines,
}) => {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className={TOGGLE}
      >
        <span aria-hidden className="w-[1em]">
          {open ? '▾' : '▸'}
        </span>
        {title}: {lines.length}
      </button>
      {open && (
        <ul className="m-0 flex list-none flex-col gap-[var(--s-1)] p-0 text-muted [overflow-wrap:anywhere]">
          {lines.map((line, at) => (
            <li key={at}>{line}</li>
          ))}
        </ul>
      )}
    </div>
  );
};

export const ProjectVolumes: FC<{ readonly projectId: string }> = ({ projectId }) => {
  const query = useProjectVolumes(projectId, true);
  const data = query.data;
  const job = data?.job;
  const { compute, phase, error } = useComputeVolumes(projectId, job);
  const computed = data?.computed_at ?? null;
  const pending = phase !== null;

  let failure: string | null = null;
  if (error !== null) {
    failure = `Расчёт не удался: ${extractMessage(error) ?? errorMessage(extractCode(error))}`;
  } else if (job?.status === 'failed') {
    failure = `Расчёт не удался: ${job.error_message ?? errorMessage('')}`;
  } else if (job?.status === 'cancelled') {
    failure = 'Расчёт отменён.';
  }

  const button = (label: string, variant: 'primary' | 'default' = 'primary'): ReactNode => (
    <Button variant={variant} disabled={pending} onClick={compute} className="max-md:min-h-[44px]">
      {phase === null ? label : phase === 'queued' ? 'В очереди…' : 'Считаем объёмы…'}
    </Button>
  );

  return (
    <section
      aria-label="Объёмы"
      className="overflow-hidden rounded-[var(--radius-md)] border border-border-strong bg-surface"
    >
      <header className="flex flex-wrap items-center justify-between gap-x-[var(--s-5)] gap-y-[var(--s-2)] border-b border-border px-[var(--s-6)] py-[var(--s-3)]">
        <h2 className="flex min-h-[var(--h-ctl)] items-center text-sm font-medium">Объёмы</h2>
        {computed && data && (
          <span className="text-xs text-muted">
            Посчитано по {data.sheets_counted} листам · {formatWhen(computed)}
          </span>
        )}
      </header>
      <div className="flex flex-col gap-[var(--s-3)] px-[var(--s-6)] py-[var(--s-4)] text-xs">
        {query.isPending && <Skeleton className="h-[64px] w-full" />}
        {query.isError && (
          <ErrorState
            title="Не удалось загрузить объёмы"
            code={extractCode(query.error)}
            onRetry={() => void query.refetch()}
          />
        )}
        {data && !computed && (
          <div className="flex flex-col items-start gap-[var(--s-3)]">
            <p className="m-0 max-w-[70ch] text-muted">
              Объёмы по листам проекта ещё не считались. Расчёт сложит конструкции, двери, отделку и
              кровлю.
            </p>
            {button('Посчитать объёмы')}
          </div>
        )}
        {data && computed && (
          <div className="flex flex-wrap items-center gap-[var(--s-3)]">
            {data.stale && (
              <span role="status" className="text-warning">
                После расчёта листы менялись
              </span>
            )}
            {/* Удаление зоны или шаблона признак не ловит, поэтому пересчёт доступен всегда. */}
            {button('Пересчитать', data.stale ? 'primary' : 'default')}
          </div>
        )}
        {pending && (
          <p role="status" className="m-0 text-muted">
            На большом проекте расчёт занимает до нескольких минут. Страницу можно закрыть.
          </p>
        )}
        {failure !== null && !pending && (
          <p role="alert" className="m-0 text-danger">
            {failure}
          </p>
        )}
        {data && computed && (
          <>
            <ProjectVolumesTable projectId={projectId} groups={data.groups} />
            {data.skipped_sheets.length > 0 && (
              <Lines title="Не вошло листов" lines={data.skipped_sheets} />
            )}
            {data.warnings.length > 0 && <Lines title="Предупреждения" lines={data.warnings} />}
            <Link className={LINK} href={`/projects/${projectId}/vor`}>
              Сверить с ВОР
            </Link>
          </>
        )}
      </div>
    </section>
  );
};
