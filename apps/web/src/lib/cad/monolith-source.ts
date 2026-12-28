import {
  computeCadMonolithSource,
  readCadMonolithSource,
  readCadMonolithSourceJob,
  type CadMonolithSourceFloorRead,
  type CadMonolithSourceJobRead,
  type CadMonolithSourceRead,
  type CadMonolithSourceSheetRead,
} from '@quantor/api-client';
import { useQuery } from '@tanstack/react-query';

import { extractCode } from '@/lib/errors';
import { useComputeReport } from '@/lib/jobs/stored-report';
import { unwrap } from '@/lib/queries';

export type MonolithOutcome = CadMonolithSourceFloorRead['outcome'];
export type OutcomeFilter = MonolithOutcome | 'all';

export const OUTCOME_LABEL: Record<MonolithOutcome, string> = {
  matched: 'Сошлось',
  diverged: 'Разошлось',
  unknown: 'Не сравнить',
};

const sourceKey = (projectId: string) => ['cad-building3d', projectId, 'monolith-source'] as const;

/**
 * Сохранённый отчёт: сервер при чтении ничего не считает. Перечитывается при каждом открытии
 * раздела, иначе только что принятый лист КР ещё полминуты не давал бы «устарело».
 */
export const useMonolithSource = (projectId: string) =>
  useQuery({
    queryKey: sourceKey(projectId),
    staleTime: 0,
    queryFn: async () =>
      unwrap(await readCadMonolithSource({ throwOnError: true, path: { project_id: projectId } })),
    retry: (count, error) => extractCode(error) === 'NETWORK_ERROR' && count < 2,
  });

export const useCompareMonolith = (
  projectId: string,
  job: CadMonolithSourceJobRead | null | undefined,
) =>
  useComputeReport(
    {
      reportKey: sourceKey(projectId),
      jobKey: ['cad-monolith-source-job', projectId],
      readJob: async () =>
        unwrap(
          await readCadMonolithSourceJob({ throwOnError: true, path: { project_id: projectId } }),
        ),
      schedule: async () =>
        unwrap(
          await computeCadMonolithSource({ throwOnError: true, path: { project_id: projectId } }),
        ),
    },
    job,
  );

export interface IFloorSection {
  readonly key: string;
  readonly label: string;
  readonly floors: readonly CadMonolithSourceFloorRead[];
}

/** Этажи отобранного итога по секциям; порядок секций и этажей - как в «Здании». */
export const floorSections = (
  floors: readonly CadMonolithSourceFloorRead[],
  filter: OutcomeFilter,
): IFloorSection[] => {
  const sections = new Map<string, { label: string; floors: CadMonolithSourceFloorRead[] }>();
  for (const floor of floors) {
    if (filter !== 'all' && floor.outcome !== filter) continue;
    const section = sections.get(floor.group_key) ?? { label: floor.group_label, floors: [] };
    section.floors.push(floor);
    sections.set(floor.group_key, section);
  }
  return [...sections].map(([key, section]) => ({ key, ...section }));
};

/** Причины, по которым этажи не сравнены: одна строка на причину, частые - первыми. */
export const unknownReasons = (
  data: Pick<CadMonolithSourceRead, 'floors'>,
): readonly (readonly [string, number])[] => {
  const counts = new Map<string, number>();
  for (const floor of data.floors) {
    if (floor.outcome !== 'unknown') continue;
    // Имя файла и страница в скобках у каждого листа свои: причина от этого не другая.
    const reason = floor.reason.replace(/\s*\([^()]*\)/g, '').replace(/[+-]\d+,\d+/g, '…');
    counts.set(reason, (counts.get(reason) ?? 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1]);
};

export const formatArea = (value: number | null | undefined): string =>
  value === null || value === undefined
    ? '—'
    : value.toLocaleString('ru-RU', { minimumFractionDigits: 1, maximumFractionDigits: 1 });

export const formatMark = (mm: number | null | undefined): string => {
  if (mm === null || mm === undefined) return '—';
  const sign = mm > 0 ? '+' : mm < 0 ? '−' : '±';
  return `${sign}${(Math.abs(mm) / 1000).toFixed(3).replace('.', ',')}`;
};

export const sheetName = (sheet: Pick<CadMonolithSourceSheetRead, 'filename' | 'page'>): string =>
  `${sheet.filename}, стр. ${sheet.page}`;
