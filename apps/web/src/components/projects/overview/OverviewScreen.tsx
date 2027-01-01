'use client';

import type { ProjectSummary } from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState, type FC } from 'react';

import { CAD_FEATURE } from '@/lib/cad/access';
import { monolithVolumesKey } from '@/lib/cad/monolith-volumes';
import { isFirstRun } from '@/lib/overview/first-run';
import { useProjectModel } from '@/lib/overview/first-run-model-queries';
import { firstRunKey, useFirstRun, useProjectFloors } from '@/lib/overview/queries';
import { useFeatures, useMeta } from '@/lib/queries';

import { useHasPermission } from '@/lib/session';
import { UploadFilesDialog } from '../UploadFilesDialog';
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
  // Смена сводки на первый запуск во время загрузки не должна закрывать диалог с ошибками.
  const [uploading, setUploading] = useState(false);
  const canUpload = useHasPermission('document.upload');
  const onUpload = () => setUploading(true);
  const [dismissed, setDismissed] = useState(false);
  const meta = useMeta();
  const cadOn = useFeatures()[CAD_FEATURE] === true;
  const floors = useProjectFloors(projectId, cadOn);
  const fresh = cadOn && !dismissed && floors.data?.sheets_done === 0;
  const run = useFirstRun(projectId, fresh);
  const model = useProjectModel(projectId, cadOn);
  useRefreshAfterImport(projectId, project);

  // Пока не ясно, какой это экран, сводка держит заготовки: иначе она мелькнёт перед первым запуском.
  // После первой неудачи не ждём повторов: документы и объёмы от этажей не зависят.
  const undecided = cadOn
    ? (floors.isPending && floors.failureCount === 0) || (fresh && run.isPending)
    : meta.isPending && meta.failureCount === 0;
  return (
    <>
      {fresh && floors.data && run.data && isFirstRun(run.data) ? (
        <FirstRunScreen
          projectId={projectId}
          project={project}
          run={run.data}
          floors={floors.data}
          model={model}
          onOverview={() => setDismissed(true)}
          onUpload={onUpload}
        />
      ) : (
        <ProjectOverview
          projectId={projectId}
          project={project}
          model={model}
          undecided={undecided}
          onUpload={onUpload}
        />
      )}
      <UploadFilesDialog
        key={projectId}
        projectId={projectId}
        open={canUpload && uploading}
        onClose={() => setUploading(false)}
      />
    </>
  );
};

/** Файлы добавились или импорт закончился - ход расчёта и список томов уже никто не опрашивает. */
const useRefreshAfterImport = (projectId: string, project: ProjectSummary | undefined): void => {
  const client = useQueryClient();
  const files = project && `${project.document_count}:${project.last_job?.status ?? ''}`;
  const seen = useRef(files);
  useEffect(() => {
    if (seen.current !== undefined && seen.current !== files) {
      void client.invalidateQueries({ queryKey: firstRunKey(projectId) });
      void client.invalidateQueries({ queryKey: monolithVolumesKey(projectId) });
    }
    seen.current = files;
  }, [client, files, projectId]);
};
