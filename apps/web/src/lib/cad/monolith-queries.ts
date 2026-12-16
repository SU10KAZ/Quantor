'use client';

import {
  createCadMonolithJob,
  readCadMonolithSheetMasks,
  readCadMonolithSheets,
  updateCadMonolithSheet,
  type CadMonolithJobCreate,
  type CadMonolithJobRead,
  type CadMonolithRevisionRead,
  type CadMonolithSheetMasksRead,
  type CadMonolithSheetRead,
  type CadMonolithSheetUpdate,
} from '@quantor/api-client';
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from '@tanstack/react-query';

import { unwrap } from '@/lib/queries';

/**
 * Полистовые статусы конструктива КР (монолит), предпросмотр масок и обновление статуса
 * проверки по листу ревизии.
 */

export const cadMonolithSheetsKey = (projectId: string, revisionId: string) =>
  ['cad', projectId, revisionId, 'monolith', 'sheets'] as const;

export const cadMonolithSheetMasksKey = (
  projectId: string,
  revisionId: string,
  pageIndex: number,
) => ['cad', projectId, revisionId, 'monolith', 'masks', pageIndex] as const;

export const MONOLITH_POLL_MS = 3000;
const SETTLED_STALE_MS = 15_000;
const MASKS_STALE_MS = 30_000;

export const isMonolithJobActive = (status: string | null | undefined): boolean =>
  status === 'queued' || status === 'running';

export const useCadMonolithSheets = (
  projectId: string,
  revisionId: string | null,
  enabled = true,
): UseQueryResult<CadMonolithRevisionRead> =>
  useQuery<CadMonolithRevisionRead>({
    queryKey: cadMonolithSheetsKey(projectId, revisionId ?? ''),
    enabled: enabled && revisionId !== null,
    retry: false,
    staleTime: SETTLED_STALE_MS,
    refetchInterval: (query) =>
      isMonolithJobActive(query.state.data?.latest_job?.status) ? MONOLITH_POLL_MS : false,
    queryFn: async ({ client, queryKey }) => {
      const result = unwrap(
        await readCadMonolithSheets({
          throwOnError: true,
          path: { project_id: projectId, revision_id: revisionId ?? '' },
        }),
      );
      if (result.revision_id !== revisionId) {
        throw new Error('Ответ не относится к выбранной ревизии');
      }
      const previous = client.getQueryData<CadMonolithRevisionRead>(queryKey);
      if (result.published_job_id && previous?.published_job_id !== result.published_job_id) {
        void client.invalidateQueries({ queryKey: ['cad-building3d', projectId, 'masks'] });
      }
      return result;
    },
  });

export const useCadMonolithSheetMasks = (
  projectId: string,
  revisionId: string,
  pageIndex: number | null,
  enabled = true,
  snapshotId?: string,
): UseQueryResult<CadMonolithSheetMasksRead> =>
  useQuery({
    queryKey: [...cadMonolithSheetMasksKey(projectId, revisionId, pageIndex ?? 0), snapshotId],
    enabled: enabled && pageIndex !== null,
    retry: false,
    staleTime: MASKS_STALE_MS,
    queryFn: async () => {
      const result = unwrap(
        await readCadMonolithSheetMasks({
          throwOnError: true,
          path: {
            project_id: projectId,
            revision_id: revisionId,
            page_index: pageIndex ?? 1,
          },
        }),
      );
      if (result.revision_id !== revisionId || result.page_index !== pageIndex) {
        throw new Error('Маски не относятся к выбранному листу');
      }
      return result;
    },
  });

export interface IUpdateCadMonolithSheetVariables {
  readonly pageIndex: number;
  readonly body: CadMonolithSheetUpdate;
}

export const useUpdateCadMonolithSheet = (
  projectId: string,
  revisionId: string,
): UseMutationResult<CadMonolithSheetRead, Error, IUpdateCadMonolithSheetVariables> => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ pageIndex, body }) =>
      unwrap(
        await updateCadMonolithSheet({
          throwOnError: true,
          path: { project_id: projectId, revision_id: revisionId, page_index: pageIndex },
          body,
        }),
      ),
    onSuccess: async (_updated, variables) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['cad-building3d', projectId, 'masks'] }),
        queryClient.invalidateQueries({ queryKey: cadMonolithSheetsKey(projectId, revisionId) }),
        queryClient.invalidateQueries({
          queryKey: cadMonolithSheetMasksKey(projectId, revisionId, variables.pageIndex),
        }),
      ]);
    },
  });
};

export const useCreateCadMonolithJob = (
  projectId: string,
  revisionId: string,
): UseMutationResult<CadMonolithJobRead, Error, CadMonolithJobCreate | undefined> => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body = {}) =>
      unwrap(
        await createCadMonolithJob({
          throwOnError: true,
          path: { project_id: projectId, revision_id: revisionId },
          body,
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: cadMonolithSheetsKey(projectId, revisionId),
      });
    },
  });
};
