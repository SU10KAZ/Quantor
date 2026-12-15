'use client';

import Link from 'next/link';
import type { FC } from 'react';

import { ErrorState, Skeleton } from '@/components/ui';
import { useCadQueue } from '@/lib/cad/queue-queries';

import { CadQueueRow } from './CadQueueRow';
import { CadRecognitionSummary } from './CadRecognitionSummary';

/**
 * Очередь CAD проекта на главной: исполнитель берёт задания по одному, поэтому видно, что
 * выполняется, что ждёт и сколько заданий впереди (в том числе чужих проектов - только числом).
 */

export interface ICadQueueCardProps {
  readonly projectId: string;
  /** Внутри поповера верхней панели — без внешней рамки и с прокруткой по высоте окна. */
  readonly embedded?: boolean;
}

export const CadQueueCard: FC<ICadQueueCardProps> = ({ projectId, embedded = false }) => {
  const queue = useCadQueue(projectId, true);
  const data = queue.data;

  return (
    <section
      aria-label="Очередь CAD"
      className={
        embedded
          ? 'min-w-0 shrink-0 bg-surface'
          : 'min-w-0 overflow-hidden rounded-[var(--radius-md)] border border-border-strong bg-surface lg:flex lg:max-h-full lg:min-h-0 lg:flex-col xl:flex-1'
      }
    >
      <div className="flex shrink-0 items-center justify-between gap-[var(--s-4)] border-b border-border px-[var(--s-6)] py-[var(--s-3)]">
        <h2 className="m-0 flex min-h-[var(--h-ctl)] items-center text-sm font-medium max-md:min-h-[44px]">
          Очередь CAD
        </h2>
        {/* Тап-цель 44px при высоте шапки, как у «Документы»: лишнее съедают отрицательные поля. */}
        <Link
          href={`/queue?project=${projectId}`}
          className="-my-[var(--s-3)] flex min-h-[44px] items-center text-xs text-accent hover:underline focus-visible:underline"
        >
          Вся очередь
        </Link>
      </div>

      <CadRecognitionSummary projectId={projectId} />

      {queue.isPending && <Skeleton className="m-[var(--s-6)] h-[48px] w-auto" />}

      {queue.isError && (
        <div className="px-[var(--s-6)] py-[var(--s-5)]">
          <ErrorState
            title="Не удалось получить очередь CAD"
            onRetry={() => void queue.refetch()}
          />
        </div>
      )}

      {data && (
        <>
          <p
            data-testid="cad-queue-summary"
            className="m-0 shrink-0 border-b border-border px-[var(--s-6)] py-[var(--s-3)] text-xs text-muted"
          >
            Исполнитель: выполняется {data.running_total}, в очереди {data.queued_total} (все
            проекты)
          </p>
          {data.items.length === 0 ? (
            <p className="m-0 px-[var(--s-6)] py-[var(--s-5)] text-sm text-muted">
              Заданий CAD нет
            </p>
          ) : (
            <ul
              aria-label="Задания CAD проекта"
              className={
                embedded
                  ? 'm-0 min-h-0 flex-1 list-none overflow-y-auto overscroll-contain p-0'
                  : 'm-0 max-h-[60dvh] list-none overflow-y-auto overscroll-contain p-0 lg:max-h-none lg:min-h-0'
              }
            >
              {data.items.map((item) => (
                <CadQueueRow key={item.job_id} projectId={projectId} item={item} />
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
};
