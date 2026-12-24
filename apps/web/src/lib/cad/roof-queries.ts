'use client';

import {
  createCadRoofTemplate,
  deleteCadRoofDecision,
  deleteCadRoofLostDecisions,
  deleteCadRoofTemplate,
  listCadRoofTemplates,
  putCadRoofDecision,
  readCadRoof,
  updateCadRoofTemplate,
  type CadRoofDecisionWrite,
  type CadRoofSheetRead,
  type CadRoofTemplateRead,
  type CadRoofTemplateWrite,
} from '@quantor/api-client';
import {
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
 * Кровля вида листа (ADR-0064, флаг `cad.export`): ведомость, решения по участкам и составы
 * проекта. Ведомость считает сервер при чтении по последнему расчёту конструкций, поэтому после
 * нового расчёта её перечитывают (см. `useWorkspaceCadRoof`).
 */

export const roofKeys = {
  project: (projectId: string) => ['cad-roof', projectId] as const,
  templates: (projectId: string) => ['cad-roof', projectId, 'templates'] as const,
  view: (params: ICadViewParams) =>
    [
      'cad-roof',
      params.projectId,
      'view',
      params.revisionId,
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

export const useCadRoofSheet = (
  params: ICadViewParams | null,
  enabled: boolean,
): UseQueryResult<CadRoofSheetRead> =>
  useQuery({
    queryKey: params ? roofKeys.view(params) : ['cad-roof', 'idle'],
    enabled: enabled && params !== null,
    queryFn: async () =>
      unwrap(await readCadRoof({ throwOnError: true, path: pathOf(need(params)) })),
    // 404 (расчёта конструкций нет) и отказ доступа повтором не лечатся.
    retry: (count, error) => extractCode(error) === 'NETWORK_ERROR' && count < 2,
  });

/**
 * Перечитать ведомость после нового расчёта конструкций. `wallsStamp` - отпечаток расчёта на
 * экране: `null` - расчёта нет, `undefined` - ещё неизвестно. Отпечаток помнится по каждому виду:
 * пересчёт мог закончиться, пока был открыт другой лист.
 */
export const useCadRoofRefresh = (
  params: ICadViewParams | null,
  wallsStamp: string | null | undefined,
): void => {
  const client = useQueryClient();
  const stamps = useRef(new Map<string, string | null>());
  useEffect(() => {
    if (params === null || wallsStamp === undefined) return;
    const scope = JSON.stringify(roofKeys.view(params));
    const previous = stamps.current.get(scope);
    stamps.current.set(scope, wallsStamp);
    if (previous !== undefined && previous !== wallsStamp) {
      void client.invalidateQueries({ queryKey: roofKeys.view(params) });
    }
  }, [client, params, wallsStamp]);
};

export const useCadRoofTemplates = (projectId: string): UseQueryResult<CadRoofTemplateRead[]> =>
  useQuery({
    queryKey: roofKeys.templates(projectId),
    queryFn: async () =>
      unwrap(await listCadRoofTemplates({ throwOnError: true, path: { project_id: projectId } })),
  });

/** Ответ записи - новая ведомость: кладётся в кэш; количества ВОР от неё устаревают. */
const acceptSheet = async (
  client: QueryClient,
  params: ICadViewParams,
  sheet: CadRoofSheetRead,
): Promise<void> => {
  // Идущее чтение начато до записи и вернуло бы старую ведомость.
  await client.cancelQueries({ queryKey: roofKeys.view(params) });
  client.setQueryData<CadRoofSheetRead>(roofKeys.view(params), sheet);
  void client.invalidateQueries({ queryKey: vorFillKey(params.projectId) });
};

/**
 * Вид листа идёт в переменных записи, а не замыканием: пока запрос летит, могли открыть другой
 * лист, и ответ всё равно ложится в кэш того, по которому принято решение.
 */
export interface IRoofWrite {
  readonly params: ICadViewParams;
}

const useSheetMutation = <TVariables extends IRoofWrite>(
  request: (variables: TVariables) => Promise<CadRoofSheetRead>,
): UseMutationResult<CadRoofSheetRead, unknown, TVariables> => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: request,
    onSuccess: (sheet, { params }) => acceptSheet(client, params, sheet),
    // Расчёт, участок или состав могли измениться: ведомость на экране перечитывается.
    onError: (_error, { params }) => {
      void client.invalidateQueries({ queryKey: roofKeys.view(params) });
    },
  });
};

export interface IRoofDecision extends IRoofWrite {
  readonly areaId: string;
  readonly body: CadRoofDecisionWrite;
}

export const usePutCadRoofDecision = () =>
  useSheetMutation<IRoofDecision>(async ({ params, areaId, body }) =>
    unwrap(
      await putCadRoofDecision({
        throwOnError: true,
        path: { ...pathOf(params), area_id: areaId },
        body,
      }),
    ),
  );

/** `wallsSha256` - отпечаток ведомости, которую видел человек: после пересчёта сервер откажет. */
export interface IRoofSeen extends IRoofWrite {
  readonly wallsSha256: string;
}

export const useDeleteCadRoofDecision = () =>
  useSheetMutation<IRoofSeen & { readonly areaId: string }>(
    async ({ params, areaId, wallsSha256 }) =>
      unwrap(
        await deleteCadRoofDecision({
          throwOnError: true,
          path: { ...pathOf(params), area_id: areaId },
          query: { walls_sha256: wallsSha256 },
        }),
      ),
  );

export const useDeleteCadRoofLost = () =>
  useSheetMutation<IRoofSeen>(async ({ params, wallsSha256 }) =>
    unwrap(
      await deleteCadRoofLostDecisions({
        throwOnError: true,
        path: pathOf(params),
        query: { walls_sha256: wallsSha256 },
      }),
    ),
  );

/** Состав меняет ведомости всех листов проекта и количества ВОР. */
const invalidateTemplateChange = async (client: QueryClient, projectId: string): Promise<void> => {
  await Promise.all([
    client.invalidateQueries({ queryKey: roofKeys.project(projectId) }),
    client.invalidateQueries({ queryKey: vorFillKey(projectId) }),
  ]);
};

export const useCreateCadRoofTemplate = (
  projectId: string,
): UseMutationResult<CadRoofTemplateRead, unknown, CadRoofTemplateWrite> => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body) =>
      unwrap(
        await createCadRoofTemplate({
          throwOnError: true,
          path: { project_id: projectId },
          body,
        }),
      ),
    onSuccess: () => invalidateTemplateChange(client, projectId),
  });
};

interface IPatchRoofTemplate {
  readonly id: string;
  readonly body: CadRoofTemplateWrite;
}

export const useUpdateCadRoofTemplate = (
  projectId: string,
): UseMutationResult<CadRoofTemplateRead, unknown, IPatchRoofTemplate> => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, body }) =>
      unwrap(
        await updateCadRoofTemplate({
          throwOnError: true,
          path: { project_id: projectId, template_id: id },
          body,
        }),
      ),
    onSuccess: () => invalidateTemplateChange(client, projectId),
  });
};

export const useDeleteCadRoofTemplate = (
  projectId: string,
): UseMutationResult<unknown, unknown, string> => {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (id) =>
      deleteCadRoofTemplate({
        throwOnError: true,
        path: { project_id: projectId, template_id: id },
      }),
    onSuccess: () => invalidateTemplateChange(client, projectId),
  });
};
