'use client';

import { useMemo } from 'react';

import { sheetPosition } from '@/lib/cad/workspace-url';
import { latestOpenableRevision } from '@/lib/openability';
import {
  useDocument,
  useProjectDocuments,
  useProjectRevisions,
  useRevision,
  useSheets,
} from '@/lib/queries';

import type { SheetRef } from './types';

export interface ISheetDocument {
  readonly revisionId: string;
  readonly name: string;
}

/** Документы проекта, которые можно открыть, - по последней готовой ревизии. */
export const useSheetDocuments = (projectId: string): readonly ISheetDocument[] => {
  const documents = useProjectDocuments(projectId);
  const items = useMemo(() => documents.data?.items ?? [], [documents.data]);
  const { byDocument } = useProjectRevisions(
    projectId,
    items.map((document) => document.id),
  );
  return useMemo(
    () =>
      items
        .flatMap((document) => {
          const revision = latestOpenableRevision(
            document,
            byDocument.get(document.id)?.items ?? [],
          );
          return revision ? [{ revisionId: revision.id, name: document.display_name }] : [];
        })
        .sort((first, second) => first.name.localeCompare(second.name, 'ru', { numeric: true })),
    [items, byDocument],
  );
};

export interface ISheetName {
  /** Имя документа; `null` - ещё не прочитано. */
  readonly document: string | null;
  /** «стр. 12 · План плиты». */
  readonly page: string;
  readonly full: string;
  /** Лист в рабочей области: там задают масштаб кнопкой «Масштаб». */
  readonly workspaceHref: string;
}

export const pageName = (sheet: {
  readonly page_index: number;
  readonly title?: string | null;
}): string =>
  sheet.title ? `стр. ${sheet.page_index + 1} · ${sheet.title}` : `стр. ${sheet.page_index + 1}`;

/** Имя листа и ссылка на него; ревизия может быть и не последней. */
export const useSheetName = (projectId: string, sheet: SheetRef | null): ISheetName | null => {
  const revision = useRevision(sheet?.revision_id ?? null);
  const document = useDocument(revision.data?.document_id ?? null);
  const sheets = useSheets(sheet?.revision_id ?? null);
  if (sheet === null) return null;
  const items = sheets.data?.items ?? [];
  const found = items.find((item) => item.page_index === sheet.page_index);
  const page = pageName(found ?? sheet);
  const name = document.data?.display_name ?? null;
  const params = new URLSearchParams({
    revision: sheet.revision_id,
    page: String(sheetPosition(items, sheet.page_index) ?? sheet.page_index + 1),
    screen: 'sheets',
  });
  return {
    document: name,
    page,
    full: name === null ? page : `${name}, ${page}`,
    workspaceHref: `/projects/${projectId}/workspace?${params.toString()}`,
  };
};
