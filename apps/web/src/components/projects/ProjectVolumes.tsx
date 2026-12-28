'use client';

import Link from 'next/link';
import type { FC } from 'react';

import { ErrorState, Skeleton } from '@/components/ui';
import { VolumesCalc } from '@/components/volumes/VolumesCalc';
import { extractCode } from '@/lib/errors';
import { formatWhen } from '@/lib/format';
import { useComputeVolumes, useProjectVolumes } from '@/lib/volumes/queries';
import { volumeSections } from '@/lib/volumes/table-model';

import { ProjectVolumesTable } from './ProjectVolumesTable';

/**
 * «Объёмы сейчас» на главной проекта (ADR-0067): сохранённый итог расчёта по листам. Открытие страницы
 * ничего не считает; расчёт - по кнопке, заданием очереди. Данных ВОР Заказчика здесь нет.
 */

const LINK =
  'inline-flex min-h-[44px] items-center text-accent underline-offset-4 hover:underline md:min-h-[var(--h-ctl)]';

export const ProjectVolumes: FC<{ readonly projectId: string }> = ({ projectId }) => {
  const query = useProjectVolumes(projectId, true);
  const data = query.data;
  const calc = useComputeVolumes(projectId, data?.job);
  const computed = data?.computed_at ?? null;

  return (
    <section
      aria-label="Объёмы сейчас"
      className="overflow-hidden rounded-[var(--radius-md)] border border-border-strong bg-surface"
    >
      <header className="flex flex-wrap items-center justify-between gap-x-[var(--s-5)] gap-y-[var(--s-2)] border-b border-border px-[var(--s-6)] py-[var(--s-3)]">
        <h2 className="flex min-h-[var(--h-ctl)] items-center text-lg font-semibold">
          Объёмы сейчас
        </h2>
        {computed && data && (
          <span className="text-xs text-muted">
            Листов в своде: {data.sheets_counted} · расчёт {formatWhen(computed)}
          </span>
        )}
      </header>
      <div className="flex flex-col gap-[var(--s-3)] px-[var(--s-6)] py-[var(--s-4)] text-sm">
        {query.isPending && <Skeleton className="h-[64px] w-full" />}
        {query.isError && (
          <ErrorState
            title="Не удалось загрузить объёмы"
            code={extractCode(query.error)}
            onRetry={() => void query.refetch()}
          />
        )}
        {data && <VolumesCalc calc={calc} volumes={data} firstVariant="default" />}
        {data && computed && (
          <>
            <ProjectVolumesTable sections={volumeSections(data, null)} />
            <Link className={LINK} href={`/projects/${projectId}/vor`}>
              Все объёмы
            </Link>
          </>
        )}
      </div>
    </section>
  );
};
