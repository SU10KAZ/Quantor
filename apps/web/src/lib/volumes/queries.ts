'use client';

import {
  computeProjectVolumes,
  readJob,
  readProjectVolumes,
  type JobStatus,
  type ProjectVolumesJobRead,
  type ProjectVolumesRead,
} from '@quantor/api-client';
import {
  useIsMutating,
  useMutation,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query';
import { useEffect } from 'react';

import { extractCode } from '@/lib/errors';
import { unwrap } from '@/lib/queries';

/** «Объёмы» на главной проекта (ADR-0067): чтение сохранённого итога и расчёт по кнопке. */

export const VOLUMES_POLL_MS = 2500;

export const volumesKey = (projectId: string) => ['project-volumes', projectId] as const;

const isActive = (status: JobStatus): boolean => status === 'queued' || status === 'running';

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

/**
 * Опрос задания расчёта, пока оно активно: итог объёмов тяжёлый, поэтому опрашивается только
 * задание, а итог перечитывается один раз - когда задание закончилось или исчезло.
 * В скрытой вкладке `refetchInterval` не опрашивает.
 */
const useVolumesJobStatus = (
  projectId: string,
  job: ProjectVolumesJobRead | null | undefined,
): JobStatus | undefined => {
  const client = useQueryClient();
  const jobId = job && isActive(job.status) ? job.job_id : null;
  const query = useQuery({
    queryKey: ['project-volumes-job', jobId] as const,
    enabled: jobId !== null,
    gcTime: 0,
    staleTime: 0,
    retry: false,
    queryFn: async () =>
      unwrap(await readJob({ throwOnError: true, path: { job_id: jobId ?? '' } })),
    refetchInterval: ({ state }) => {
      const code = state.error === null ? null : extractCode(state.error);
      // Без права на задания и без самого задания повторять запрос незачем.
      if (code === 'NOT_FOUND' || code === 'PERMISSION_DENIED') return false;
      return state.data && !isActive(state.data.status) ? false : VOLUMES_POLL_MS;
    },
  });
  const status = query.data?.status;
  const gone = query.error !== null && extractCode(query.error) === 'NOT_FOUND';
  const finished = jobId !== null && (gone || (status !== undefined && !isActive(status)));

  useEffect(() => {
    if (finished) void client.invalidateQueries({ queryKey: volumesKey(projectId), exact: true });
  }, [client, finished, jobId, projectId]);

  return status;
};

/**
 * Расчёт по кнопке: запрос только ставит задание. Занятость - по заданию из итога объёмов и по
 * кешу мутаций, а не по компоненту: уход со страницы и возврат показывают идущий расчёт.
 */
export const useComputeVolumes = (
  projectId: string,
  job: ProjectVolumesJobRead | null | undefined,
) => {
  const client = useQueryClient();
  const mutationKey = volumesKey(projectId);
  const mutation = useMutation({
    mutationKey,
    mutationFn: async () =>
      unwrap(await computeProjectVolumes({ throwOnError: true, path: { project_id: projectId } })),
    onSuccess: async (data) => {
      // Чтение, начатое до постановки, не должно стереть задание из кеша.
      await client.cancelQueries({ queryKey: mutationKey, exact: true });
      client.setQueryData(mutationKey, data);
    },
    // Связь могла оборваться, а сервер задание уже поставил.
    onError: () => client.invalidateQueries({ queryKey: mutationKey }),
  });
  const polled = useVolumesJobStatus(projectId, job);
  const posting = useIsMutating({ mutationKey }) > 0;
  const active = job != null && isActive(job.status);
  const { reset } = mutation;

  // Задание всё же поставлено - отказ самого запроса больше не про этот расчёт.
  useEffect(() => {
    if (active) reset();
  }, [active, reset]);

  let phase: 'queued' | 'running' | null = null;
  if (posting) phase = 'queued';
  else if (active) phase = (polled ?? job.status) === 'queued' ? 'queued' : 'running';

  return { compute: () => mutation.mutate(), phase, error: mutation.error };
};
