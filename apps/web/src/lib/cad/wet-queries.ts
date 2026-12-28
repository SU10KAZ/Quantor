'use client';

import {
  createCadWaterproofingTemplate,
  createCadWetManualRoom,
  deleteCadWaterproofingTemplate,
  deleteCadWetRoom,
  deleteCadWetRoomLostDecisions,
  listCadWaterproofingTemplates,
  putCadWetRoomDecisions,
  readCadWetRooms,
  updateCadWaterproofingTemplate,
  type CadWaterproofingTemplatePatch,
  type CadWaterproofingTemplateRead,
  type CadWaterproofingTemplateWrite,
  type CadWetManualRoomWrite,
  type CadWetRoomDecisionsWrite,
  type CadWetSheetRead,
} from '@quantor/api-client';
import {
  hashKey,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from '@tanstack/react-query';
import { useEffect, useRef } from 'react';

import { extractCode } from '@/lib/errors';
import { unwrap } from '@/lib/queries';
import { vorFillKey } from '@/lib/vor-fill/queries';

import type { ICadViewParams } from './view-queries';

/**
 * Мокрые помещения вида листа (ADR-0072, флаг `cad.export`): ведомость, решения, ручные контуры и
 * составы проекта. Ведомость считает сервер при чтении по последнему расчёту конструкций, поэтому
 * после нового расчёта её перечитывают (`useCadWetRefresh`).
 */

export const wetKeys = {
  project: (projectId: string) => ['cad-wet', projectId] as const,
  /** Все листы ревизии. */
  revision: (projectId: string, revisionId: string) =>
    ['cad-wet', projectId, 'view', revisionId] as const,
  templates: (projectId: string) => ['cad-wet', projectId, 'templates'] as const,
  view: (params: ICadViewParams) =>
    [
      ...wetKeys.revision(params.projectId, params.revisionId),
      params.jobId,
      params.pageIndex,
      params.view,
    ] as const,
};

const need = (params: ICadViewParams | null): ICadViewParams => {
  if (params === null) throw new Error('Вид листа не выбран');
  return params;
};

const pathOf = (params: ICadViewParams) => ({
  project_id: params.projectId,
  job_id: params.jobId,
  page_index: params.pageIndex,
  view: params.view,
});

export const useCadWetSheet = (
  params: ICadViewParams | null,
  enabled: boolean,
): UseQueryResult<CadWetSheetRead> =>
  useQuery({
    queryKey: params ? wetKeys.view(params) : ['cad-wet', 'idle'],
    enabled: enabled && params !== null,
    queryFn: async () =>
      unwrap(await readCadWetRooms({ throwOnError: true, path: pathOf(need(params)) })),
    // 404 (расчёта конструкций нет) и отказ доступа повтором не лечатся.
    retry: (count, error) => extractCode(error) === 'NETWORK_ERROR' && count < 2,
  });

/**
 * Перечитать ведомость после нового расчёта конструкций. `wallsStamp` - отпечаток расчёта на
 * экране: `null` - расчёта нет, `undefined` - ещё неизвестно. Отпечаток помнится по каждому виду:
 * пересчёт мог закончиться, пока был открыт другой лист.
 */
export const useCadWetRefresh = (
  params: ICadViewParams | null,
  wallsStamp: string | null | undefined,
): void => {
  const client = useQueryClient();
  const stamps = useRef(new Map<string, string | null>());
  useEffect(() => {
    if (params === null || wallsStamp === undefined) return;
    const scope = JSON.stringify(wetKeys.view(params));
    const previous = stamps.current.get(scope);
    stamps.current.set(scope, wallsStamp);
    if (previous !== undefined && previous !== wallsStamp) {
      void client.invalidateQueries({ queryKey: wetKeys.view(params) });
    }
  }, [client, params, wallsStamp]);
};

export const useWaterproofingTemplates = (
  projectId: string,
): UseQueryResult<CadWaterproofingTemplateRead[]> =>
  useQuery({
    queryKey: wetKeys.templates(projectId),
    queryFn: async () =>
      unwrap(
        await listCadWaterproofingTemplates({
          throwOnError: true,
          path: { project_id: projectId },
        }),
      ),
    // Составы подземной части задаются не на листе.
    select: (templates) => templates.filter((template) => template.scope === 'rooms'),
  });

/**
 * Вид листа идёт в переменных записи, а не замыканием: пока запрос летит, могли открыть другой
 * лист, и ответ всё равно ложится в кэш того, по которому принято решение.
 */
export interface IWetWrite {
  readonly params: ICadViewParams;
}

/** У других видов страницы сменилось «это место уже принято»; сам вид записан из ответа. */
const invalidateOtherViews = (client: QueryClient, params: ICadViewParams): Promise<void> => {
  const own = hashKey(wetKeys.view(params));
  return client.invalidateQueries({
    queryKey: wetKeys.revision(params.projectId, params.revisionId),
    predicate: ({ queryKey, queryHash }) =>
      queryKey.at(-2) === params.pageIndex && queryHash !== own,
  });
};

const useSheetMutation = <TVariables extends IWetWrite>(
  request: (variables: TVariables) => Promise<CadWetSheetRead>,
): UseMutationResult<CadWetSheetRead, unknown, TVariables> => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: request,
    onSuccess: async (sheet, { params }) => {
      // Идущее чтение начато до записи и вернуло бы старую ведомость.
      await client.cancelQueries({ queryKey: wetKeys.view(params) });
      client.setQueryData<CadWetSheetRead>(wetKeys.view(params), sheet);
      void invalidateOtherViews(client, params);
      void client.invalidateQueries({ queryKey: vorFillKey(params.projectId) });
    },
    // Расчёт, помещение или состав могли измениться: список на экране перечитывается.
    onError: (_error, { params }) => {
      void client.invalidateQueries({ queryKey: wetKeys.view(params) });
      void client.invalidateQueries({ queryKey: wetKeys.templates(params.projectId) });
    },
  });
};

/** Пачка решений: сервер принимает её целиком или отклоняет целиком. */
export const usePutCadWetDecisions = () =>
  useSheetMutation<IWetWrite & { readonly body: CadWetRoomDecisionsWrite }>(
    async ({ params, body }) =>
      unwrap(await putCadWetRoomDecisions({ throwOnError: true, path: pathOf(params), body })),
  );

export const useCreateCadWetManual = () =>
  useSheetMutation<IWetWrite & { readonly body: CadWetManualRoomWrite }>(async ({ params, body }) =>
    unwrap(await createCadWetManualRoom({ throwOnError: true, path: pathOf(params), body })),
  );

/** `wallsSha256` - отпечаток ведомости, которую видел человек: после пересчёта сервер откажет. */
export interface IWetSeen extends IWetWrite {
  readonly wallsSha256: string;
}

/** Снять решение по помещению или удалить ручной контур. */
export const useDeleteCadWetRoom = () =>
  useSheetMutation<IWetSeen & { readonly roomId: string }>(
    async ({ params, roomId, wallsSha256 }) =>
      unwrap(
        await deleteCadWetRoom({
          throwOnError: true,
          path: { ...pathOf(params), room_id: roomId },
          query: { walls_sha256: wallsSha256 },
        }),
      ),
  );

export const useDeleteCadWetLost = () =>
  useSheetMutation<IWetSeen>(async ({ params, wallsSha256 }) =>
    unwrap(
      await deleteCadWetRoomLostDecisions({
        throwOnError: true,
        path: pathOf(params),
        query: { walls_sha256: wallsSha256 },
      }),
    ),
  );

/** Состав меняет ведомости всех листов проекта и количества ВОР. */
const invalidateTemplateChange = async (client: QueryClient, projectId: string): Promise<void> => {
  await Promise.all([
    client.invalidateQueries({ queryKey: wetKeys.project(projectId) }),
    client.invalidateQueries({ queryKey: vorFillKey(projectId) }),
  ]);
};

export const useCreateWaterproofingTemplate = (
  projectId: string,
): UseMutationResult<CadWaterproofingTemplateRead, unknown, CadWaterproofingTemplateWrite> => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body) =>
      unwrap(
        await createCadWaterproofingTemplate({
          throwOnError: true,
          path: { project_id: projectId },
          body,
        }),
      ),
    onSuccess: () => invalidateTemplateChange(client, projectId),
  });
};

interface IPatchTemplate {
  readonly id: string;
  readonly body: CadWaterproofingTemplatePatch;
}

export const useUpdateWaterproofingTemplate = (
  projectId: string,
): UseMutationResult<CadWaterproofingTemplateRead, unknown, IPatchTemplate> => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, body }) =>
      unwrap(
        await updateCadWaterproofingTemplate({
          throwOnError: true,
          path: { project_id: projectId, template_id: id },
          body,
        }),
      ),
    onSuccess: () => invalidateTemplateChange(client, projectId),
  });
};

export const useDeleteWaterproofingTemplate = (
  projectId: string,
): UseMutationResult<unknown, unknown, string> => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (id) =>
      deleteCadWaterproofingTemplate({
        throwOnError: true,
        path: { project_id: projectId, template_id: id },
      }),
    onSuccess: () => invalidateTemplateChange(client, projectId),
  });
};
