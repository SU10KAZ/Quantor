'use client';

import {
  readTenderSourceSheet,
  readTenderSourceSheets,
  type TenderSourceSheetDetailRead,
  type TenderSourceSheetRead,
  type TenderSourceSheetsRead,
} from '@quantor/api-client';
import { useQuery, type UseQueryResult } from '@tanstack/react-query';

import { unwrap } from '@/lib/queries';

import { useTenderExchangeEnabled } from './layers';

/**
 * Листы-источники расчётов TENDER: с каких листов проекта взяты данные и что именно. Возможность
 * закрыта флагом `tender.exchange`: без него ни одного запроса не уходит.
 */

export const tenderSourceKeys = {
  sheets: (projectId: string, revisionId: string | null) =>
    ['tender', 'source-sheets', projectId, revisionId] as const,
  sheet: (projectId: string, revisionId: string, pageIndex: number) =>
    ['tender', 'source-sheet', projectId, revisionId, pageIndex] as const,
};

const STALE_MS = 30_000;

/** Листы-источники проекта или одной ревизии; `projectId = null` - запрос выключен. */
export const useTenderSourceSheets = (
  projectId: string | null,
  revisionId: string | null,
): UseQueryResult<TenderSourceSheetsRead> => {
  const enabled = useTenderExchangeEnabled();
  return useQuery({
    queryKey: tenderSourceKeys.sheets(projectId ?? '', revisionId),
    enabled: enabled && projectId !== null,
    staleTime: STALE_MS,
    queryFn: async () =>
      unwrap(
        await readTenderSourceSheets({
          throwOnError: true,
          path: { project_id: projectId ?? '' },
          query: revisionId === null ? {} : { revision_id: revisionId },
        }),
      ),
  });
};

export interface ITenderSourceSheetInput {
  readonly projectId: string;
  readonly revisionId: string;
  readonly pageIndex: number;
}

/** Что взято с одного листа; `null` в ответе - данных нет (404), это не ошибка. */
export const useTenderSourceSheet = (
  input: ITenderSourceSheetInput | null,
): UseQueryResult<TenderSourceSheetDetailRead | null> => {
  const enabled = useTenderExchangeEnabled();
  return useQuery({
    queryKey: input
      ? tenderSourceKeys.sheet(input.projectId, input.revisionId, input.pageIndex)
      : ['tender', 'source-sheet', 'none'],
    enabled: enabled && input !== null,
    staleTime: STALE_MS,
    queryFn: async () => {
      if (input === null) throw new Error('Лист не задан');
      // Без `throwOnError`: статус 404 виден только в ответе.
      const result = await readTenderSourceSheet({
        path: { project_id: input.projectId },
        query: { revision_id: input.revisionId, page_index: input.pageIndex },
      });
      if (result.response?.status === 404) return null;
      if (result.error !== undefined) throw result.error;
      return unwrap(result);
    },
  });
};

const CAPTION_PLACES = 2;

/** Подпись листа в списке: до двух планов через запятую, дальше «и ещё N»; нет планов - название. */
export const sourceCaption = (row: Pick<TenderSourceSheetRead, 'places' | 'title'>): string => {
  const places = row.places.filter((place) => place.trim() !== '');
  if (places.length === 0) return row.title;
  const head = places.slice(0, CAPTION_PLACES).join(', ');
  const rest = places.length - CAPTION_PLACES;
  return rest > 0 ? `${head} и ещё ${rest}` : head;
};

const BADGES: Readonly<Record<TenderSourceSheetRead['disciplines'][number], string>> = {
  eom: 'ЭОМ',
  ss: 'СС',
  mech: 'ВИС',
};

/** Ярлык раздела расчёта в списке листов. */
export const disciplineBadge = (discipline: TenderSourceSheetRead['disciplines'][number]): string =>
  BADGES[discipline];

export interface ISourceBadge {
  readonly label: string;
  readonly tone: 'accent' | 'neutral';
  readonly title: string;
}

const KIND_BADGES: Readonly<
  Record<TenderSourceSheetRead['kind'], { readonly word: string; readonly title: string }>
> = {
  plan: { word: 'план', title: 'Сети расчётов показаны на листе' },
  scheme: {
    word: 'схема',
    title: 'Со схемы взяты марки, сечения и состав щитов; места обведены рамками',
  },
  text: { word: 'текст', title: 'Из текста взяты требования; места обведены рамками' },
};

/** Ярлык листа-источника: раздел и вид листа; выделены только планы. */
export const sourceBadge = (
  discipline: TenderSourceSheetRead['disciplines'][number],
  kind: TenderSourceSheetRead['kind'],
): ISourceBadge => ({
  label: `${disciplineBadge(discipline)} · ${KIND_BADGES[kind].word}`,
  tone: kind === 'plan' ? 'accent' : 'neutral',
  title: KIND_BADGES[kind].title,
});

export const SOURCE_SHEET_NOTE =
  'Данные с листа уже в расчётах, преобразование в CAD ему не нужно.';

/** Сколько листов-источников у каждой ревизии. */
export const sourceSheetsByRevision = (
  rows: readonly Pick<TenderSourceSheetRead, 'revision_id'>[],
): ReadonlyMap<string, number> => {
  const counts = new Map<string, number>();
  for (const row of rows) counts.set(row.revision_id, (counts.get(row.revision_id) ?? 0) + 1);
  return counts;
};
