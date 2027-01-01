'use client';

import {
  createCadFrameReview,
  createCadMonolithJob,
  readCadFrameReview,
  readCadMonolithSheetMasks,
  readCadMonolithSheets,
  updateCadMonolithSheet,
  type CadFrameReviewCreate,
  type CadFrameReviewRead,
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

import { sheetBuildingKey } from './sheet-building-queries';
import { cadSummaryKey } from './queue-queries';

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

/** Задание общее для рамок одной версии листа. POST запускается только кнопкой. */
export function useCadFrameReview(
  projectId: string,
  sheet: CadMonolithSheetRead | null,
  version: string,
  enabled: boolean,
) {
  const client = useQueryClient();
  const path = {
    project_id: projectId,
    revision_id: sheet?.revision_id ?? '',
    page_index: sheet?.page_index ?? 0,
  };
  const key = [
    'cad',
    projectId,
    path.revision_id,
    'frame-review',
    path.page_index,
    version,
  ] as const;
  const query = useQuery<CadFrameReviewRead>({
    queryKey: key,
    enabled: enabled && !!sheet,
    retry: false,
    refetchOnWindowFocus: false,
    refetchInterval: ({ state }) =>
      state.status !== 'error' && isMonolithJobActive(state.data?.status)
        ? MONOLITH_POLL_MS
        : false,
    queryFn: async ({ signal }) =>
      unwrap(await readCadFrameReview({ path, signal, throwOnError: true })),
  });
  const start = useMutation({
    mutationKey: key,
    retry: false,
    networkMode: 'always',
    mutationFn: async (body: CadFrameReviewCreate) =>
      unwrap(await createCadFrameReview({ path, body, throwOnError: true })),
    onSuccess: async (result) => {
      // GET от повторного открытия во время запуска может вернуть прежнее idle.
      if (client.getQueryData<CadFrameReviewRead>(key)?.status === 'idle')
        await client.cancelQueries({ queryKey: key, exact: true });
      // Пока шёл POST, повторное открытие листа могло уже получить результат через GET.
      client.setQueryData<CadFrameReviewRead>(key, (previous) =>
        previous && previous.status !== 'idle' ? previous : result,
      );
    },
  });
  const launch = (body: CadFrameReviewCreate) => {
    if (
      client.isMutating({ mutationKey: key }) ||
      client.isFetching({ queryKey: key }) ||
      client.getQueryData<CadFrameReviewRead>(key)?.status !== 'idle'
    )
      return;
    start.mutate(body);
  };
  const refresh = () => {
    if (start.isError) {
      start.reset();
      void client.invalidateQueries({
        queryKey: cadMonolithSheetsKey(projectId, path.revision_id),
      });
    }
    void query.refetch();
  };
  return { query, start, launch, refresh };
}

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
        throw new Error('Ответ относится к другой версии файла');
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
        throw new Error('Контуры не относятся к выбранному листу');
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
    retry: false,
    networkMode: 'always',
    onSuccess: async (updated, variables) => {
      if (variables.body.guide_answer && !variables.body.add_frame) {
        // Ответ не меняет ни контуры, ни приёмку. Не запрашиваем заново весь том и 3D.
        const key = cadMonolithSheetsKey(projectId, revisionId);
        await queryClient.cancelQueries({ queryKey: key, exact: true });
        queryClient.setQueryData<CadMonolithRevisionRead>(
          key,
          (previous) =>
            previous && {
              ...previous,
              sheets: previous.sheets.map((row) =>
                row.id === updated.id && row.updated_at === updated.updated_at
                  ? { ...row, guide_progress: updated.guide_progress }
                  : row,
              ),
            },
        );
        return;
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['cad-building3d', projectId, 'masks'] }),
        // Приёмка меняет цвет листа и разбивку объёмов без смены публикации тома.
        queryClient.invalidateQueries({ queryKey: [...sheetBuildingKey(projectId), revisionId] }),
        queryClient.invalidateQueries({ queryKey: cadMonolithSheetsKey(projectId, revisionId) }),
        queryClient.invalidateQueries({
          queryKey: cadMonolithSheetMasksKey(projectId, revisionId, variables.pageIndex),
        }),
        queryClient.invalidateQueries({ queryKey: cadSummaryKey(projectId) }),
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
