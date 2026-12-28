'use client';

import { readCadBuildingSnapshot } from '@quantor/api-client';
import { useQuery, type UseQueryResult } from '@tanstack/react-query';

import { extractCode } from '@/lib/errors';

/** Снимок модели здания для главной (ADR-0077): готовая картинка «Здания», без `three`. */

export const buildingSnapshotKey = (projectId: string) =>
  ['building-snapshot', 'kr-v1', projectId] as const;

/** Снимок меняется только при открытии «Здания»: там запрос и обновляют. */
const STALE_MS = 5 * 60_000;

/** «Снимка нет»: ещё не сделан, проект не найден или раздел выключен. */
const ABSENT: readonly string[] = ['BUILDING_SNAPSHOT_NOT_FOUND', 'NOT_FOUND', 'FEATURE_DISABLED'];

/** `null` - снимка ещё нет. */
export const fetchBuildingSnapshot = async (projectId: string): Promise<Blob | null> => {
  try {
    const { data } = await readCadBuildingSnapshot({
      throwOnError: true,
      parseAs: 'blob',
      headers: { 'X-Quantor-Snapshot': 'kr-v1' },
      path: { project_id: projectId },
    });
    return data ?? null;
  } catch (error) {
    if (ABSENT.includes(extractCode(error))) return null;
    throw error;
  }
};

export const useBuildingSnapshot = (
  projectId: string,
  enabled: boolean,
): UseQueryResult<Blob | null> =>
  useQuery({
    queryKey: buildingSnapshotKey(projectId),
    enabled,
    retry: false,
    staleTime: STALE_MS,
    queryFn: () => fetchBuildingSnapshot(projectId),
  });
