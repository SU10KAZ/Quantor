'use client';

import {
  computeProjectVolumes,
  readProjectVolumes,
  type ProjectVolumesRead,
} from '@quantor/api-client';
import {
  useIsMutating,
  useMutation,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query';

import { extractCode } from '@/lib/errors';
import { unwrap } from '@/lib/queries';

/** «Объёмы» на главной проекта (ADR-0067): чтение сохранённого итога и расчёт по кнопке. */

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

/**
 * Расчёт по кнопке. Занятость - по кешу мутаций, а не по компоненту: уход со страницы и возврат
 * не дают запустить второй расчёт, пока идёт первый.
 */
export const useComputeVolumes = (projectId: string) => {
  const client = useQueryClient();
  const mutationKey = volumesKey(projectId);
  const mutation = useMutation({
    mutationKey,
    mutationFn: async () =>
      unwrap(await computeProjectVolumes({ throwOnError: true, path: { project_id: projectId } })),
    onSuccess: (data) => client.setQueryData(mutationKey, data),
    // Связь могла оборваться по времени, а сервер расчёт закончил и сохранил.
    onError: () => client.invalidateQueries({ queryKey: mutationKey }),
  });
  return {
    compute: () => mutation.mutate(),
    pending: useIsMutating({ mutationKey }) > 0,
    error: mutation.error,
  };
};
