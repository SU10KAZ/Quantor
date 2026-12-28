'use client';

import {
  computeProjectVolumes,
  readProjectVolumes,
  readProjectVolumesJob,
  type ProjectVolumesJobRead,
  type ProjectVolumesRead,
} from '@quantor/api-client';
import { useQuery, type UseQueryResult } from '@tanstack/react-query';

import { extractCode } from '@/lib/errors';
import { STORED_REPORT_POLL_MS, useComputeReport } from '@/lib/jobs/stored-report';
import { unwrap } from '@/lib/queries';

/** «Объёмы» на главной проекта (ADR-0067): чтение сохранённого итога и расчёт по кнопке. */

export const VOLUMES_POLL_MS = STORED_REPORT_POLL_MS;

export const volumesKey = (projectId: string) => ['project-volumes', projectId] as const;

export const useProjectVolumes = (
  projectId: string,
  enabled: boolean,
): UseQueryResult<ProjectVolumesRead, unknown> =>
  useQuery({
    queryKey: volumesKey(projectId),
    enabled,
    queryFn: async () =>
      unwrap(await readProjectVolumes({ throwOnError: true, path: { project_id: projectId } })),
    retry: (count, error) => extractCode(error) === 'NETWORK_ERROR' && count < 2,
  });

export const useComputeVolumes = (
  projectId: string,
  job: ProjectVolumesJobRead | null | undefined,
) =>
  useComputeReport(
    {
      reportKey: volumesKey(projectId),
      jobKey: ['project-volumes-job', projectId],
      readJob: async () =>
        unwrap(
          await readProjectVolumesJob({ throwOnError: true, path: { project_id: projectId } }),
        ),
      schedule: async () =>
        unwrap(
          await computeProjectVolumes({ throwOnError: true, path: { project_id: projectId } }),
        ),
    },
    job,
  );
