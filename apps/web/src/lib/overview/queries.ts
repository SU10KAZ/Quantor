'use client';

import {
  readCadFirstRun,
  readCadFloorStates,
  readCadProjectCounts,
  type CadFirstRunRead,
  type CadProjectCountsRead,
  type CadProjectFloorsRead,
} from '@quantor/api-client';
import { useQueries, useQuery, type UseQueryResult } from '@tanstack/react-query';

import { cadSummaryKey } from '@/lib/cad/queue-queries';
import { unwrap } from '@/lib/queries';

import { isWorking } from './first-run';

/**
 * Ключ лежит под ключом сводки: всё, что после запуска и приёмки обновляет сводку, обновляет и этажи.
 */
export const projectFloorsKey = (projectId: string) =>
  [...cadSummaryKey(projectId), 'floors'] as const;

const fetchFloors = (projectId: string) => async (): Promise<CadProjectFloorsRead> =>
  unwrap(await readCadFloorStates({ throwOnError: true, path: { project_id: projectId } }));

// Ответ собирается по всем листам проекта, поэтому опрос такой же редкий, как у сводки.
const RUNNING_POLL_MS = 10_000;
const IDLE_POLL_MS = 60_000;
const STALE_MS = 15_000;
const FIRST_RUN_POLL_MS = 15_000;

/** Состояние листов по корпусам и этажам, счётчики проекта и следующий лист на проверку. */
export const useProjectFloors = (
  projectId: string,
  enabled: boolean,
): UseQueryResult<CadProjectFloorsRead> => {
  const running = (data: CadProjectFloorsRead | undefined): boolean =>
    (data?.sheets_running ?? 0) > 0;
  return useQuery({
    queryKey: projectFloorsKey(projectId),
    enabled,
    queryFn: fetchFloors(projectId),
    staleTime: (query) => (running(query.state.data) ? 0 : STALE_MS),
    refetchInterval: (query) => (running(query.state.data) ? RUNNING_POLL_MS : IDLE_POLL_MS),
  });
};

/** Ключ под ключом сводки: запуск и повтор листов обновляют и ход первого расчёта. */
export const firstRunKey = (projectId: string) =>
  [...cadSummaryKey(projectId), 'first-run'] as const;

/** Ход первого расчёта. Ответ собирается по всем листам, поэтому опрос редкий и только пока что-то идёт. */
export const useFirstRun = (projectId: string, enabled: boolean): UseQueryResult<CadFirstRunRead> =>
  useQuery({
    queryKey: firstRunKey(projectId),
    enabled,
    queryFn: async () =>
      unwrap(await readCadFirstRun({ throwOnError: true, path: { project_id: projectId } })),
    // Нет ответа - остаётся обычный «Обзор», повторы его только задержали бы.
    retry: false,
    refetchInterval: ({ state }) =>
      state.data && isWorking(state.data) ? FIRST_RUN_POLL_MS : false,
  });

/** Проектов в одном запросе счётчиков: большая порция держала бы список секундами. */
export const COUNTS_BATCH = 10;

/**
 * Порции проектов для запроса счётчиков: к показанной карточке добавляются следующие за ней в списке.
 * Порция потом не меняется, поэтому сортировка и поиск не запрашивают известное заново.
 */
export const withBatchFor = (
  batches: readonly (readonly string[])[],
  shownId: string,
  order: readonly string[],
): readonly (readonly string[])[] => {
  const asked = new Set(batches.flat());
  if (asked.has(shownId)) return batches;
  const batch = order
    .slice(Math.max(0, order.indexOf(shownId)))
    .filter((id) => !asked.has(id))
    .slice(0, COUNTS_BATCH);
  return batch.length > 0 ? [...batches, batch] : batches;
};

export interface IProjectCounts {
  readonly byProject: ReadonlyMap<string, CadProjectCountsRead>;
  /** По каким проектам ответ или отказ уже есть: у проекта без листов расчёта строки в ответе нет. */
  readonly settled: ReadonlySet<string>;
}

/** Счётчики листов для списка проектов - порциями, по мере того как карточки видны. */
export const useProjectCounts = (batches: readonly (readonly string[])[]): IProjectCounts => {
  const results = useQueries({
    queries: batches.map((ids) => ({
      queryKey: ['cad', 'project-counts', ids] as const,
      staleTime: STALE_MS,
      retry: false,
      queryFn: async () =>
        unwrap(await readCadProjectCounts({ throwOnError: true, query: { project_id: [...ids] } })),
    })),
  });
  return {
    byProject: new Map(
      results.flatMap((result) => (result.data ?? []).map((row) => [row.project_id, row] as const)),
    ),
    settled: new Set(batches.flatMap((ids, index) => (results[index]?.isPending ? [] : ids))),
  };
};
