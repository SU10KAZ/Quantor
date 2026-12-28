'use client';

import type { ProjectSummary } from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState, type FC } from 'react';

import { CAD_FEATURE } from '@/lib/cad/access';
import { isFirstRun } from '@/lib/overview/first-run';
import { firstRunKey, useFirstRun, useProjectFloors } from '@/lib/overview/queries';
import { useFeatures, useMeta } from '@/lib/queries';

import { FirstRunScreen } from './FirstRunScreen';
import { ProjectOverview } from './ProjectOverview';

interface IOverviewScreenProps {
  readonly projectId: string;
  readonly project: ProjectSummary | undefined;
}

/**
 * Развилка раздела «Обзор»: первый запуск или сводка. Ход первого расчёта запрашивается, только когда
 * в проекте не принято ни одного листа: остальным проектам он не нужен. Нет ответа - сводка.
 */
export const OverviewScreen: FC<IOverviewScreenProps> = ({ projectId, project }) => {
  const [dismissed, setDismissed] = useState(false);
  const meta = useMeta();
  const cadOn = useFeatures()[CAD_FEATURE] === true;
  const floors = useProjectFloors(projectId, cadOn);
  const fresh = cadOn && !dismissed && floors.data?.sheets_done === 0;
  const run = useFirstRun(projectId, fresh);
  useRefreshAfterImport(projectId, project);

  if (fresh && floors.data && run.data && isFirstRun(run.data)) {
    return (
      <FirstRunScreen
        projectId={projectId}
        project={project}
        run={run.data}
        floors={floors.data}
        onOverview={() => setDismissed(true)}
      />
    );
  }
  // Пока не ясно, какой это экран, сводка держит заготовки: иначе она мелькнёт перед первым запуском.
  // После первой неудачи не ждём повторов: документы и объёмы от этажей не зависят.
  const undecided = cadOn
    ? (floors.isPending && floors.failureCount === 0) || (fresh && run.isPending)
    : meta.isPending && meta.failureCount === 0;
  return <ProjectOverview projectId={projectId} project={project} undecided={undecided} />;
};

/** Файлы добавились или импорт закончился - ход расчёта, который уже никто не опрашивает, устарел. */
const useRefreshAfterImport = (projectId: string, project: ProjectSummary | undefined): void => {
  const client = useQueryClient();
  const files = project && `${project.document_count}:${project.last_job?.status ?? ''}`;
  const seen = useRef(files);
  useEffect(() => {
    if (seen.current !== undefined && seen.current !== files) {
      void client.invalidateQueries({ queryKey: firstRunKey(projectId) });
    }
    seen.current = files;
  }, [client, files, projectId]);
};
