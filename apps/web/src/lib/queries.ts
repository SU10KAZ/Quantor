'use client';

import {
  archiveTakeoffItem,
  createMeasurement,
  createSheetCalibration,
  createTakeoffItem,
  deleteMeasurement,
  listSheetMeasurements,
  readSheetQuantities,
  listTakeoffItems,
  listProjectDocuments,
  listProjectRevisions,
  readDocument,
  readRevision,
  listProjects,
  listRevisionSheets,
  listSheetCalibrations,
  listSheetRegions,
  listTenders,
  updateMeasurement,
  updateDocument,
  updateTakeoffItem,
  readMeta,
  readProject,
  readRevisionContentUrl,
  type DocumentRevisionRead,
  type MetaResponse,
  type PageDocumentRevisionRead,
  type ProjectSummary,
  type MeasurementRead,
  type TakeoffItemRead,
  type TenderBriefRead,
} from '@quantor/api-client';
import { useMutation, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query';
import { useMemo } from 'react';

import { META_QUERY_KEY } from '@/lib/shell-query-keys';
import { useKeyAfterHydration } from '@/lib/use-hydrated';

/**
 * Обращения к API.
 *
 * Всё серверное состояние живёт в TanStack Query и только здесь. Ключи собраны в одном
 * месте: разъехавшиеся ключи — самая частая причина того, что данные не обновляются
 * после изменения или запрашиваются дважды.
 */

export const queryKeys = {
  meta: META_QUERY_KEY,
  projects: (params: ProjectsParams) => ['projects', params] as const,
  project: (projectId: string) => ['project', projectId] as const,
  documents: (projectId: string) => ['project', projectId, 'documents'] as const,
  revisions: (documentId: string) => ['document', documentId, 'revisions'] as const,
  projectRevisions: (projectId: string) => ['project', projectId, 'revisions'] as const,
  sheets: (revisionId: string) => ['revision', revisionId, 'sheets'] as const,
  regions: (sheetId: string, blockType: string | null) =>
    ['sheet', sheetId, 'regions', blockType] as const,
  revision: (revisionId: string) => ['revision', revisionId] as const,
  document: (documentId: string) => ['document', documentId] as const,
  contentUrl: (revisionId: string) => ['revision', revisionId, 'content-url'] as const,
  tenders: (search: string) => ['tenderhub', 'tenders', search] as const,
  calibrations: (sheetId: string) => ['sheet', sheetId, 'scale-calibrations'] as const,
  takeoffItems: (projectId: string) => ['project', projectId, 'takeoff-items'] as const,
  measurements: (sheetId: string) => ['sheet', sheetId, 'measurements'] as const,
  quantities: (sheetId: string) => ['sheet', sheetId, 'quantities'] as const,
  cadSummary: (projectId: string) => ['cad', projectId, 'summary'] as const,
  cadScaleNeeded: (projectId: string) => ['cad', projectId, 'scale-needed'] as const,
};

export interface ProjectsParams {
  readonly search: string;
  readonly sort: 'recent' | 'name';
  readonly limit: number;
  readonly offset: number;
}

/** Задание в работе опрашивается регулярно; завершённое — нет. */
const JOB_POLL_INTERVAL = 2000;

/** Достаёт данные из ответа клиента. Экспортируется: тем же способом читает сеанс. */
export const unwrap = <T>(response: { data?: T }): T => {
  if (response.data === undefined) {
    throw new Error('Пустой ответ API');
  }
  return response.data;
};

/** Во время гидрации ответа ещё нет, даже если он уже в кеше: см. `useKeyAfterHydration`. */
export const useMeta = (): UseQueryResult<MetaResponse> =>
  useQuery({
    ...useKeyAfterHydration(queryKeys.meta),
    queryFn: async () => unwrap(await readMeta({ throwOnError: true })),
    // Версии и флаги меняются вместе с развёртыванием, а не в ходе работы.
    staleTime: 5 * 60_000,
  });

/**
 * Флаги возможностей.
 *
 * Пока ответ не пришёл, всё считается выключенным: показать раздел, которого нет,
 * хуже, чем на мгновение не показать существующий.
 *
 * Во время гидратации флаги тоже пустые (`useMeta`) — ровно как на сервере, где `meta` никто
 * не запрашивал. Иначе страница, гидрирующаяся после того, как `meta` уже пришла, получала
 * `disabled` из серверной разметки, а React 19 расхождение атрибутов при гидратации не
 * исправляет: вкладка обмеров оставалась выключенной при включённом пилоте навсегда.
 */
export const useFeatures = (): Record<string, boolean> => {
  const { data } = useMeta();
  return data?.features ?? {};
};

export const useProjects = (params: ProjectsParams) =>
  useQuery({
    queryKey: queryKeys.projects(params),
    queryFn: async () =>
      unwrap(
        await listProjects({
          throwOnError: true,
          query: {
            search: params.search || undefined,
            sort: params.sort,
            limit: params.limit,
            offset: params.offset,
          },
        }),
      ),
    // Список показывает ход импорта, поэтому обновляется, пока страница открыта.
    refetchInterval: (query) =>
      query.state.data?.items.some(isRunning) ? JOB_POLL_INTERVAL : false,
  });

export const useProject = (projectId: string) =>
  useQuery({
    queryKey: queryKeys.project(projectId),
    queryFn: async () =>
      unwrap(await readProject({ throwOnError: true, path: { project_id: projectId } })),
    refetchInterval: (query) => (isRunning(query.state.data) ? JOB_POLL_INTERVAL : false),
  });

/** Нижняя полоса спрашивает документы раньше гидрации страницы: см. `useKeyAfterHydration`. */
export const useProjectDocuments = (projectId: string, enabled = true) => {
  const key = useKeyAfterHydration(queryKeys.documents(projectId));
  return useQuery({
    queryKey: key.queryKey,
    enabled: key.enabled && enabled,
    queryFn: async () =>
      unwrap(
        await listProjectDocuments({
          throwOnError: true,
          path: { project_id: projectId },
          query: { limit: 200 },
        }),
      ),
  });
};

const isPreparing = (revision: DocumentRevisionRead): boolean =>
  revision.geometry_status === 'pending' || revision.geometry_status === 'extracting';

/**
 * Ревизии сразу всех документов проекта — одним запросом.
 *
 * Карточка проекта спрашивала ревизии только у первого PDF и по нему решала, открывать ли
 * рабочую область: второй, уже готовый документ при этом терялся. Теперь состояние
 * известно по каждому документу. Раньше это был запрос на каждый документ (сотни запросов
 * на экран и очередь за ними), к тому же после загрузки списка документов; теперь запрос
 * один и от списка документов не зависит.
 *
 * Форма результата — страница ревизий по документу, как у одиночного запроса: потребители
 * читают `byDocument.get(id)?.items`. Пока данных нет — `null`.
 */
export const useProjectRevisions = (
  projectId: string,
  documentIds: readonly string[],
  enabled = true,
) => {
  // Нижняя полоса спрашивает ревизии раньше гидрации страницы.
  const key = useKeyAfterHydration(queryKeys.projectRevisions(projectId));
  const query = useQuery({
    enabled: key.enabled && enabled,
    queryKey: key.queryKey,
    queryFn: async () =>
      unwrap(await listProjectRevisions({ throwOnError: true, path: { project_id: projectId } })),
    // Пока листы готовятся, страница должна сама дойти до готовности: иначе «Подготавливаем
    // листы» висит до ручной перезагрузки, хотя задание давно завершилось.
    refetchInterval: (state) => (state.state.data?.some(isPreparing) ? JOB_POLL_INTERVAL : false),
  });
  const revisions = query.data;
  // Потребители передают новый массив на каждом рендере: ключ из идентификаторов держит
  // ссылку на карту стабильной, пока не изменились ни ревизии, ни состав документов.
  const idsKey = documentIds.join(',');
  const byDocument = useMemo(() => {
    const ids = idsKey === '' ? [] : idsKey.split(',');
    const map = new Map<string, PageDocumentRevisionRead | null>();
    if (revisions === undefined) {
      for (const documentId of ids) map.set(documentId, null);
      return map;
    }
    const grouped = new Map<string, DocumentRevisionRead[]>();
    for (const revision of revisions) {
      const items = grouped.get(revision.document_id);
      if (items === undefined) grouped.set(revision.document_id, [revision]);
      else items.push(revision);
    }
    for (const documentId of ids) {
      const items = grouped.get(documentId) ?? [];
      map.set(documentId, { items, total: items.length, limit: items.length, offset: 0 });
    }
    return map;
  }, [revisions, idsKey]);
  return { byDocument, isPending: query.isPending, isError: query.isError };
};

/**
 * Открытая ревизия и её документ.
 *
 * Рабочая область получает из адреса только идентификатор ревизии, а инженер обязан
 * видеть, какой документ и какую ревизию он обмеряет: обмер не того чертежа заметен
 * только по результату.
 *
 * Неизменяемая ревизия не меняется — перезапрашивать её незачем (ADR-0003).
 */
export const useRevision = (revisionId: string | null) =>
  useQuery({
    queryKey: queryKeys.revision(revisionId ?? ''),
    enabled: revisionId !== null,
    queryFn: async () =>
      unwrap(await readRevision({ throwOnError: true, path: { revision_id: revisionId ?? '' } })),
    staleTime: Number.POSITIVE_INFINITY,
  });

export const useDocument = (documentId: string | null) =>
  useQuery({
    queryKey: queryKeys.document(documentId ?? ''),
    enabled: documentId !== null,
    queryFn: async () =>
      unwrap(await readDocument({ throwOnError: true, path: { document_id: documentId ?? '' } })),
    staleTime: Number.POSITIVE_INFINITY,
  });

export const useSheets = (revisionId: string | null) =>
  useQuery({
    queryKey: queryKeys.sheets(revisionId ?? ''),
    enabled: revisionId !== null,
    queryFn: async () =>
      unwrap(
        await listRevisionSheets({
          throwOnError: true,
          path: { revision_id: revisionId ?? '' },
          query: { limit: 500 },
        }),
      ),
    // Листы неизменяемой ревизии не меняются: перезапрашивать их незачем.
    staleTime: Number.POSITIVE_INFINITY,
  });

export const useRegions = (sheetId: string | null, blockType: string | null) =>
  useQuery({
    queryKey: queryKeys.regions(sheetId ?? '', blockType),
    enabled: sheetId !== null,
    queryFn: async () =>
      unwrap(
        await listSheetRegions({
          throwOnError: true,
          path: { sheet_id: sheetId ?? '' },
          query: { limit: 500, block_type: blockType ?? undefined },
        }),
      ),
    staleTime: Number.POSITIVE_INFINITY,
  });

/**
 * Временная ссылка на файл ревизии.
 *
 * Обновляется заранее, до истечения: просмотрщик держит документ открытым часами,
 * и протухшая ссылка посреди работы выглядит как поломка.
 */
export const useContentUrl = (revisionId: string | null) =>
  useQuery({
    queryKey: queryKeys.contentUrl(revisionId ?? ''),
    enabled: revisionId !== null,
    queryFn: async () =>
      unwrap(
        await readRevisionContentUrl({
          throwOnError: true,
          path: { revision_id: revisionId ?? '' },
        }),
      ),
    // Ссылка свежая, пока до её истечения больше 5 минут: повторный заход в тот же лист
    // получает тот же URL, и документ из кеша браузера/отрисовщика не открывается заново.
    // expires_in относителен моменту ответа, staleTime считается от dataUpdatedAt.
    staleTime: (query) => {
      const expires = query.state.data?.expires_in;
      return expires ? Math.max(expires - 300, 60) * 1000 : 0;
    },
    gcTime: 60 * 60 * 1000,
    // Таймер отсчитывается от монтирования, а ссылка могла быть получена раньше (возврат в
    // лист из кеша): срок считаем от dataUpdatedAt. С Range-подкачкой протухшая ссылка
    // ломает догрузку страниц, поэтому обновляем заранее.
    refetchInterval: (query) => {
      const expires = query.state.data?.expires_in;
      if (!expires) return false;
      const age = Date.now() - query.state.dataUpdatedAt;
      return Math.max((expires - 300) * 1000 - age, 60_000);
    },
  });

const isRunning = (project: ProjectSummary | undefined): boolean => {
  const status = project?.last_job?.status;
  return status === 'queued' || status === 'running';
};

/**
 * Тендеры TenderHUB, доступные ключу сервера.
 *
 * Запрос идёт в портал, а не напрямую во внешнюю систему: ключ живёт на сервере и в
 * браузер не попадает. Список приходит целиком — на той стороне страниц нет, — поэтому
 * держим его недолго: тендеры заводят и правят в течение дня.
 */
export const useTenders = (search: string, enabled: boolean): UseQueryResult<TenderBriefRead[]> =>
  useQuery({
    queryKey: queryKeys.tenders(search),
    queryFn: async () =>
      unwrap(await listTenders({ throwOnError: true, query: { search: search || undefined } })),
    enabled,
    staleTime: 60_000,
    // Список тяжёлый и внешний: повторять его при каждом открытии окна незачем.
    refetchOnWindowFocus: false,
  });

// --------------------------------------------------------------------- масштаб чертежа

/**
 * Калибровки масштаба листа.
 *
 * Их может быть несколько: план 1:100 и узел 1:20 на одном листе — обычное дело
 * (ADR-0018). Действующая помечена `is_default`.
 */
export const useScaleCalibrations = (sheetId: string | null) =>
  useQuery({
    queryKey: queryKeys.calibrations(sheetId ?? ''),
    queryFn: async () =>
      unwrap(
        await listSheetCalibrations({ throwOnError: true, path: { sheet_id: sheetId ?? '' } }),
      ),
    enabled: Boolean(sheetId),
  });

export interface CreateCalibrationInput {
  readonly sheetId: string;
  readonly pointA: readonly [number, number];
  readonly pointB: readonly [number, number];
  readonly knownDistance: string;
  readonly unit: 'mm' | 'cm' | 'm';
}

/**
 * Создаёт калибровку по двум точкам и известному размеру.
 *
 * Коэффициент не передаётся: его считает сервер из точек и канонической геометрии
 * страницы. Значение, присланное клиентом, не было бы защитимо перед заказчиком.
 */
export const useCreateCalibration = () => {
  const client = useQueryClient();

  return useMutation({
    mutationFn: async (input: CreateCalibrationInput) =>
      unwrap(
        await createSheetCalibration({
          throwOnError: true,
          path: { sheet_id: input.sheetId },
          body: {
            point_a: [String(input.pointA[0]), String(input.pointA[1])],
            point_b: [String(input.pointB[0]), String(input.pointB[1])],
            known_distance: input.knownDistance,
            unit: input.unit,
            make_default: true,
          },
        }),
      ),
    onSuccess: (_result, input) => {
      void client.invalidateQueries({ queryKey: queryKeys.calibrations(input.sheetId) });
      void client.invalidateQueries({ queryKey: queryKeys.quantities(input.sheetId) });
    },
  });
};

// ------------------------------------------------------------------------- обмеры

/** Строки обмера проекта. Архивные по умолчанию не показываются. */
export const useTakeoffItems = (projectId: string | null) =>
  useQuery({
    queryKey: queryKeys.takeoffItems(projectId ?? ''),
    queryFn: async () =>
      unwrap(await listTakeoffItems({ throwOnError: true, path: { project_id: projectId ?? '' } })),
    enabled: Boolean(projectId),
  });

/** Активные измерения открытого листа. Именно листа: документ на 77 страниц не тянем. */
export const useMeasurements = (sheetId: string | null) =>
  useQuery({
    queryKey: queryKeys.measurements(sheetId ?? ''),
    queryFn: async () =>
      unwrap(
        await listSheetMeasurements({ throwOnError: true, path: { sheet_id: sheetId ?? '' } }),
      ),
    enabled: Boolean(sheetId),
  });

/**
 * Величины открытого листа: по измерению и итог по строке обмера.
 *
 * Считает сервер, а не клиент. Число, посчитанное в браузере, невозможно предъявить: его
 * нельзя ни проверить, ни воспроизвести — а величина без основания в смете не величина
 * (ADR-0008).
 *
 * Один запрос на лист: сотня обращений ради сотни меток была бы тем же N+1, только со
 * стороны клиента.
 */
export const useSheetQuantities = (sheetId: string | null) =>
  useQuery({
    queryKey: queryKeys.quantities(sheetId ?? ''),
    queryFn: async () =>
      unwrap(await readSheetQuantities({ throwOnError: true, path: { sheet_id: sheetId ?? '' } })),
    enabled: Boolean(sheetId),
  });

/**
 * Заводит строку обмера.
 *
 * Имя необязательно: строку заводит и инструмент на чертеже, а там спрашивать название
 * посреди обмера не о чем. Придумывает его сервер — только он видит и архивные строки,
 * с которыми имя делит ограничение уникальности.
 */
export const useCreateTakeoffItem = (projectId: string) => {
  const client = useQueryClient();

  return useMutation({
    mutationFn: async (input: { name?: string; geometryType: TakeoffItemRead['geometry_type'] }) =>
      unwrap(
        await createTakeoffItem({
          throwOnError: true,
          path: { project_id: projectId },
          body: { name: input.name, geometry_type: input.geometryType },
        }),
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.takeoffItems(projectId) });
    },
  });
};

/** Переименование строки. Тип геометрии не меняется никогда — его в запросе нет. */
export const useRenameTakeoffItem = (projectId: string) => {
  const client = useQueryClient();

  return useMutation({
    mutationFn: async (input: { itemId: string; name: string }) =>
      unwrap(
        await updateTakeoffItem({
          throwOnError: true,
          path: { item_id: input.itemId },
          body: { name: input.name },
        }),
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.takeoffItems(projectId) });
    },
  });
};

export const useArchiveTakeoffItem = (projectId: string) => {
  const client = useQueryClient();

  return useMutation({
    mutationFn: async (itemId: string) =>
      unwrap(await archiveTakeoffItem({ throwOnError: true, path: { item_id: itemId } })),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.takeoffItems(projectId) });
    },
  });
};

export const useCreateMeasurement = (sheetId: string) => {
  const client = useQueryClient();

  return useMutation({
    mutationFn: async (input: {
      takeoffItemId: string;
      points: readonly (readonly [number, number])[];
    }) =>
      unwrap(
        await createMeasurement({
          throwOnError: true,
          path: { sheet_id: sheetId },
          body: {
            takeoff_item_id: input.takeoffItemId,
            points: input.points.map(([x, y]) => [x, y]),
          },
        }),
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.measurements(sheetId) });
      void client.invalidateQueries({ queryKey: queryKeys.quantities(sheetId) });
    },
  });
};

/**
 * Правка геометрии.
 *
 * Версия обязательна: без неё клиент, открывший лист десять минут назад, молча перетёр бы
 * чужую правку. Расхождение возвращается как 409 и показывается пользователю.
 */
export const useUpdateMeasurement = (sheetId: string) => {
  const client = useQueryClient();

  return useMutation({
    mutationFn: async (input: {
      measurementId: string;
      points: readonly (readonly [number, number])[];
      version: number;
    }) =>
      unwrap(
        await updateMeasurement({
          throwOnError: true,
          path: { measurement_id: input.measurementId },
          body: { points: input.points.map(([x, y]) => [x, y]), version: input.version },
        }),
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.measurements(sheetId) });
      void client.invalidateQueries({ queryKey: queryKeys.quantities(sheetId) });
    },
  });
};

export const useDeleteMeasurement = (sheetId: string) => {
  const client = useQueryClient();

  return useMutation({
    mutationFn: async (measurementId: string) => {
      await deleteMeasurement({ throwOnError: true, path: { measurement_id: measurementId } });
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.measurements(sheetId) });
      void client.invalidateQueries({ queryKey: queryKeys.quantities(sheetId) });
    },
  });
};

/** Переключение участия документа в расчёте (перекидка между «Для расчёта» и «Прочие»). */
export const useUpdateDocumentCalc = (projectId: string) => {
  const client = useQueryClient();

  return useMutation({
    mutationFn: async (input: { documentId: string; includeInCalc: boolean | null }) =>
      unwrap(
        await updateDocument({
          throwOnError: true,
          path: { document_id: input.documentId },
          body: { include_in_calc: input.includeInCalc },
        }),
      ),
    onSuccess: (updated) => {
      void client.invalidateQueries({ queryKey: queryKeys.documents(projectId) });
      void client.invalidateQueries({ queryKey: queryKeys.document(updated.id) });
      void client.invalidateQueries({ queryKey: queryKeys.cadSummary(projectId) });
      void client.invalidateQueries({ queryKey: queryKeys.cadScaleNeeded(projectId) });
    },
  });
};

export type { MeasurementRead, TakeoffItemRead };
