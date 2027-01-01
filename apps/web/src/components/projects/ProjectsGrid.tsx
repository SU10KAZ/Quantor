'use client';

import type { ProjectSummary } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { Skeleton } from '@/components/ui';
import { useListAnimation } from '@/lib/animate';
import { CAD_FEATURE } from '@/lib/cad/access';
import { useProjectCounts, withBatchFor } from '@/lib/overview/queries';
import { useFeatures, useMeta } from '@/lib/queries';

import { ProjectCard } from './ProjectCard';

const GRID =
  'm-0 grid list-none grid-cols-1 gap-[var(--s-5)] p-0 sm:grid-cols-2 md:gap-[var(--s-7)] xl:grid-cols-3';

/** Проекты карточками. Счётчики и миниатюры догружаются по мере прокрутки, список их не ждёт. */
export const ProjectsGrid: FC<{
  readonly projects: readonly ProjectSummary[];
  readonly rows?: boolean;
}> = ({ projects, rows = false }) => {
  // Перестроение при поиске и сортировке: CSS не знает, куда уехала карточка.
  const list = useListAnimation<HTMLUListElement>();
  const meta = useMeta();
  const features = useFeatures();
  const cadOn = features[CAD_FEATURE] === true;
  const [batches, setBatches] = useState<readonly (readonly string[])[]>([]);
  const counts = useProjectCounts(cadOn ? batches : []);

  // Проект без листов в счётчиках не нуждается: там заведомо пусто.
  const order = projects.filter((project) => project.sheet_count > 0).map(({ id }) => id);

  return (
    <ul
      ref={list}
      aria-label="Проекты"
      className={rows ? 'q-projects q-rows' : 'q-projects ' + GRID}
    >
      {projects.map((project) => (
        <ProjectCard
          key={project.id}
          project={project}
          cadEnabled={cadOn}
          ifcEnabled={cadOn && features['cad.ifc_export'] === true}
          counts={counts.byProject.get(project.id) ?? null}
          waiting={
            project.sheet_count > 0 && (cadOn ? !counts.settled.has(project.id) : meta.isPending)
          }
          onShown={() => {
            if (project.sheet_count > 0) {
              setBatches((before) => withBatchFor(before, project.id, order));
            }
          }}
        />
      ))}
    </ul>
  );
};

/** Место списка до ответа. */
export const ProjectsGridSkeleton: FC = () => (
  <div role="status" aria-label="Загружаются проекты" className={GRID}>
    {[0, 1, 2].map((card) => (
      <div
        key={card}
        className="overflow-hidden rounded-[var(--radius-lg)] border border-border bg-surface"
      >
        <div className="h-[166px] border-b border-border bg-surface-muted" />
        <div className="flex h-[112px] flex-col gap-[var(--s-4)] p-[var(--s-6)]">
          <Skeleton className="h-[20px] w-[70%]" />
          <Skeleton className="h-[14px] w-[40%]" />
          <Skeleton className="mt-auto h-[16px] w-[50%]" />
        </div>
      </div>
    ))}
  </div>
);
