'use client';

import {
  createCadUndergroundPart,
  deleteCadUndergroundPart,
  listCadWaterproofingTemplates,
  listSheetCalibrations,
  putCadUndergroundDecisions,
  putCadUndergroundSettings,
  readCadUnderground,
  replaceCadUndergroundPart,
  type CadUndergroundDecisionsWrite,
  type CadUndergroundPartWrite,
  type CadUndergroundRead,
  type CadUndergroundSettingsWrite,
  type CadWaterproofingTemplateRead,
} from '@quantor/api-client';
import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from '@tanstack/react-query';

import { extractCode } from '@/lib/errors';
import { queryKeys, unwrap } from '@/lib/queries';
import { vorFillKey } from '@/lib/vor-fill/queries';

import { wetKeys } from './wet-queries';

/**
 * Подземная гидроизоляция объекта (ADR-0073, флаг `cad.export`): участки, решения, настройки.
 * Площади считает сервер при чтении; каждая запись возвращает ведомость целиком.
 */

/** Внутри ключа гидроизоляции проекта: правка состава перечитывает и эту ведомость. */
export const undergroundKey = (projectId: string) =>
  [...wetKeys.project(projectId), 'underground'] as const;

export const UNDERGROUND_OUTDATED = 'CAD_UNDERGROUND_OUTDATED';

export const useUnderground = (
  projectId: string,
  enabled: boolean,
): UseQueryResult<CadUndergroundRead> =>
  useQuery({
    queryKey: undergroundKey(projectId),
    enabled,
    queryFn: async () =>
      unwrap(await readCadUnderground({ throwOnError: true, path: { project_id: projectId } })),
    // Масштаб листа задают в рабочей области, в соседней вкладке: вернулись - площади уже новые.
    refetchOnMount: 'always',
    refetchOnWindowFocus: 'always',
    retry: (count, error) => extractCode(error) === 'NETWORK_ERROR' && count < 2,
  });

/** Составы подземной части; список проекта общий с мокрыми помещениями. */
export const useUndergroundTemplates = (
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
    select: (templates) => templates.filter((template) => template.scope === 'underground'),
  });

/**
 * Действующая калибровка листа: `null` - масштаб не задан, `undefined` - неизвестно (обмер выключен
 * или список не прочитан). Запрос свой, а не `useScaleCalibrations`: масштаб меняют в соседней вкладке.
 */
export const useSheetCalibrationId = (
  sheetId: string | null,
  enabled: boolean,
): string | null | undefined =>
  useQuery({
    queryKey: queryKeys.calibrations(sheetId ?? ''),
    enabled: enabled && sheetId !== null,
    queryFn: async () =>
      unwrap(
        await listSheetCalibrations({ throwOnError: true, path: { sheet_id: sheetId ?? '' } }),
      ),
    refetchOnWindowFocus: 'always',
    retry: false,
    select: (items) => items.find((item) => item.is_default)?.id ?? null,
  }).data;

export type UndergroundWrite =
  /** `partId: null` - новый участок. */
  | {
      readonly type: 'part';
      readonly partId: string | null;
      readonly body: CadUndergroundPartWrite;
    }
  | { readonly type: 'delete'; readonly partId: string; readonly seenSha256: string }
  | { readonly type: 'decisions'; readonly body: CadUndergroundDecisionsWrite }
  | { readonly type: 'settings'; readonly body: CadUndergroundSettingsWrite };

const send = async (projectId: string, write: UndergroundWrite): Promise<CadUndergroundRead> => {
  const path = { project_id: projectId };
  switch (write.type) {
    case 'part':
      return write.partId === null
        ? unwrap(await createCadUndergroundPart({ throwOnError: true, path, body: write.body }))
        : unwrap(
            await replaceCadUndergroundPart({
              throwOnError: true,
              path: { ...path, part_id: write.partId },
              body: write.body,
            }),
          );
    case 'delete':
      return unwrap(
        await deleteCadUndergroundPart({
          throwOnError: true,
          path: { ...path, part_id: write.partId },
          query: { seen_sha256: write.seenSha256 },
        }),
      );
    case 'decisions':
      return unwrap(
        await putCadUndergroundDecisions({ throwOnError: true, path, body: write.body }),
      );
    case 'settings':
      return unwrap(
        await putCadUndergroundSettings({ throwOnError: true, path, body: write.body }),
      );
  }
};

/**
 * Все записи - одной мутацией: сервер принимает их по отпечатку показанной ведомости, поэтому
 * следующая ждёт ответа предыдущей.
 */
export const useUndergroundWrite = (
  projectId: string,
): UseMutationResult<CadUndergroundRead, unknown, UndergroundWrite> => {
  const client = useQueryClient();
  const queryKey = undergroundKey(projectId);
  return useMutation({
    mutationFn: (write) => send(projectId, write),
    onSuccess: async (ledger) => {
      // Идущее чтение начато до записи и вернуло бы старую ведомость.
      await client.cancelQueries({ queryKey });
      client.setQueryData<CadUndergroundRead>(queryKey, ledger);
      void client.invalidateQueries({ queryKey: vorFillKey(projectId) });
    },
    // Участок, состав или вся ведомость могли измениться - перечитываем. «Данные изменились, список обновлён»
    // показываем, когда новые данные уже пришли.
    onError: async (error) => {
      const refresh = Promise.all([
        client.invalidateQueries({ queryKey }),
        client.invalidateQueries({ queryKey: wetKeys.templates(projectId) }),
      ]);
      if (extractCode(error) === UNDERGROUND_OUTDATED) await refresh;
    },
  });
};
