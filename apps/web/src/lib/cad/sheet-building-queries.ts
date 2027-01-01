'use client';

import { useQueries } from '@tanstack/react-query';
import { useMemo } from 'react';

import { createLimiter } from '@/lib/tender/limiter';

import { readSheetVolume, type ISheetSource, type ISheetVolume } from './sheet-building';

/** Том собирается на сервере до 2 с: больше трёх сразу лишь задержат остальные запросы портала. */
const VOLUME_GATE = createLimiter(3);
/** Уйти на лист и вернуться можно без повторной загрузки; дольше 5 минут модель в памяти не держим. */
const KEEP_MS = 5 * 60_000;

export const sheetBuildingKey = (projectId: string) =>
  ['cad-building3d', projectId, 'sheet-building'] as const;

interface ILoad {
  readonly volume: ISheetVolume | null;
  readonly loading: boolean;
  /** `null` - ошибки нет. */
  readonly error: Error | null;
  readonly retry: () => unknown;
}

/** Том и его загрузка: появляется в сцене, как только готов, ошибка остаётся его собственной. */
export interface ISheetVolumeState extends ILoad {
  readonly source: ISheetSource;
}

// На уровне модуля: свод пересчитывается при смене результатов, а не на каждый рендер.
const combine = (
  results: readonly {
    readonly data: ISheetVolume | undefined;
    readonly error: Error | null;
    readonly isFetching: boolean;
    readonly refetch: () => unknown;
  }[],
): ILoad[] =>
  results.map(({ data, error, isFetching, refetch }) => ({
    volume: data ?? null,
    loading: isFetching,
    error,
    retry: refetch,
  }));

export const useSheetBuilding = (
  projectId: string,
  sources: readonly ISheetSource[],
): readonly ISheetVolumeState[] => {
  const loads = useQueries({
    queries: sources.map((source) => ({
      queryKey: [
        ...sheetBuildingKey(projectId),
        source.revisionId,
        source.jobId,
        source.approvedPages,
      ],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        VOLUME_GATE.run(() => readSheetVolume(projectId, source, signal)),
      retry: false,
      staleTime: Number.POSITIVE_INFINITY,
      gcTime: KEEP_MS,
      // Ответ - мегабайты координат: сравнивать его поэлементно с прежним незачем.
      structuralSharing: false,
    })),
    combine,
  });
  return useMemo(
    () =>
      sources.flatMap((source, index) => {
        const load = loads[index];
        return load ? [{ source, ...load }] : [];
      }),
    [sources, loads],
  );
};
