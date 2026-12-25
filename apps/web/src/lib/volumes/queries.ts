'use client';

import {
  computeProjectVolumes,
  readProjectVolumes,
  readProjectVolumesJob,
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
 * лёгкое состояние задания (его видит и читатель без права на задания), а итог перечитывается
 * один раз - когда задание закончилось, исчезло или сменилось другим. Сетевой сбой опрос не
 * прерывает. В скрытой вкладке `refetchInterval` не опрашивает.
 */
const useVolumesJob = (projectId: string, job: ProjectVolumesJobRead | null | undefined) => {
  const client = useQueryClient();
  const jobId = job && isActive(job.status) ? job.job_id : null;
  const isOver = (read: ProjectVolumesJobRead | null | undefined): boolean =>
    read !== undefined && (read === null || read.job_id !== jobId || !isActive(read.status));
  const query = useQuery({
    queryKey: ['project-volumes-job', projectId, jobId] as const,
    enabled: jobId !== null,
    gcTime: 0,
    staleTime: 0,
    retry: false,
    queryFn: async () =>
      unwrap(await readProjectVolumesJob({ throwOnError: true, path: { project_id: projectId } })),
    refetchInterval: ({ state }) => {
      const missing = state.error !== null && extractCode(state.error) === 'NOT_FOUND';
      return missing || isOver(state.data) ? false : VOLUMES_POLL_MS;
    },
  });
  // 404 - нет самого проекта: спрашивать дальше не о чем.
  const gone = query.error !== null && extractCode(query.error) === 'NOT_FOUND';
  const finished = jobId !== null && (gone || isOver(query.data));

  useEffect(() => {
    if (finished) void client.invalidateQueries({ queryKey: volumesKey(projectId), exact: true });
  }, [client, finished, jobId, projectId]);

  return { status: query.data?.job_id === jobId ? query.data?.status : undefined, gone };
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
  const polled = useVolumesJob(projectId, job);
  const posting = useIsMutating({ mutationKey }) > 0;
  // Проект исчез - занятость не держится по заданию из прежнего итога.
  const active = job != null && isActive(job.status) && !polled.gone;
  const { reset } = mutation;

  // Задание всё же поставлено - отказ самого запроса больше не про этот расчёт.
  useEffect(() => {
    if (active) reset();
  }, [active, reset]);

  let phase: 'queued' | 'running' | null = null;
  if (posting) phase = 'queued';
  else if (active) phase = (polled.status ?? job.status) === 'queued' ? 'queued' : 'running';

  return { compute: () => mutation.mutate(), phase, error: mutation.error };
};
