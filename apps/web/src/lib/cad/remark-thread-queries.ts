'use client';

/**
 * Общий список замечаний проекта, история, исполнители, действия и выгрузка (ADR-0066).
 * Оптимистичных изменений нет: после действия список и история перечитываются с сервера.
 */

import {
  actOnCadRemark,
  exportCadProjectRemarks,
  listCadProjectRemarks,
  listCadRemarkAssignees,
  listCadRemarkEvents,
  type CadRemarkActionWrite,
  type CadRemarkAssigneeRead,
  type CadRemarkEventRead,
  type CadRemarkListItem,
  type CadRemarkListRead,
} from '@quantor/api-client';
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from '@tanstack/react-query';

import { unwrap } from '@/lib/queries';
import { useKeyAfterHydration } from '@/lib/use-hydrated';

import { cadProjectRemarksKey, invalidateCadRemarks } from './remark-cache';

/** Право на действия над замечанием; сервер требует его же. */
export const CAD_REMARK_PERMISSION = 'cad.remark';

/** Список всего проекта - один запрос на страницу, панель листа и счётчик на главной. */
export const useCadProjectRemarks = (
  projectId: string,
  enabled = true,
): UseQueryResult<CadRemarkListRead> => {
  // Нижняя полоса спрашивает замечания раньше гидрации страницы.
  const key = useKeyAfterHydration([...cadProjectRemarksKey(projectId), 'list']);
  return useQuery({
    queryKey: key.queryKey,
    enabled: key.enabled && enabled,
    queryFn: async () =>
      unwrap(await listCadProjectRemarks({ throwOnError: true, path: { project_id: projectId } })),
  });
};

export const useCadRemarkEvents = (
  projectId: string,
  revisionId: string,
  remarkKey: string,
): UseQueryResult<CadRemarkEventRead[]> =>
  useQuery({
    queryKey: [...cadProjectRemarksKey(projectId), 'events', revisionId, remarkKey],
    queryFn: async () =>
      unwrap(
        await listCadRemarkEvents({
          throwOnError: true,
          path: { project_id: projectId, revision_id: revisionId, remark_key: remarkKey },
        }),
      ),
  });

export const useCadRemarkAssignees = (
  projectId: string,
  enabled: boolean,
): UseQueryResult<CadRemarkAssigneeRead[]> =>
  useQuery({
    queryKey: ['cad', projectId, 'remark-assignees'],
    enabled,
    queryFn: async () =>
      unwrap(await listCadRemarkAssignees({ throwOnError: true, path: { project_id: projectId } })),
  });

interface IRemarkActionInput {
  readonly item: CadRemarkListItem;
  readonly body: CadRemarkActionWrite;
}

export const useCadRemarkAction = (
  projectId: string,
): UseMutationResult<CadRemarkListItem, unknown, IRemarkActionInput> => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ item, body }) =>
      unwrap(
        await actOnCadRemark({
          throwOnError: true,
          path: {
            project_id: projectId,
            revision_id: item.revision_id,
            remark_key: item.remark_key,
          },
          body,
        }),
      ),
    // И после отказа: 409 значит, что замечание уже изменил кто-то другой.
    onSettled: (_data, _error, { item }) =>
      invalidateCadRemarks(client, {
        projectId,
        revisionId: item.revision_id,
        jobId: item.job_id,
      }),
  });
};

/** Excel со списком замечаний проекта: файл отдаётся браузеру на скачивание. */
export const useExportCadRemarks = (projectId: string): UseMutationResult<void, unknown, void> =>
  useMutation({
    mutationFn: async () => {
      const data = unwrap(
        await exportCadProjectRemarks({
          throwOnError: true,
          path: { project_id: projectId },
          parseAs: 'blob',
        }),
      );
      const link = document.createElement('a');
      link.href = URL.createObjectURL(data);
      link.download = `cad-remarks-${projectId.slice(0, 8)}.xlsx`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    },
  });
