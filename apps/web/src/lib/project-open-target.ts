'use client';

import type { DocumentRead, DocumentRevisionRead } from '@quantor/api-client';
import { useMemo } from 'react';

import { chooseOpenTarget, openTargets, type IOpenTarget } from '@/lib/openability';
import { useProjectDocuments, useProjectRevisions } from '@/lib/queries';

/**
 * Куда открывать листы проекта: самая свежая открываемая ревизия документов расчёта, а при их
 * отсутствии - любого документа проекта. Выбор не зависит от порядка выдачи.
 */
export const projectOpenTarget = (
  documents: readonly DocumentRead[],
  revisionsOf: (documentId: string) => readonly DocumentRevisionRead[],
): IOpenTarget | null => {
  const calc = openTargets(
    documents.filter((document) => document.include_in_calc),
    revisionsOf,
  );
  return chooseOpenTarget(calc.length > 0 ? calc : openTargets(documents, revisionsOf));
};

/** Рабочая область на ревизии. */
export const revisionWorkspaceHref = (projectId: string, revisionId: string): string =>
  `/projects/${projectId}/workspace?revision=${revisionId}`;

/** Адрес раздела «Листы»; `null`, пока открывать нечего. `enabled: false` - запросов нет. */
export const useProjectSheetsHref = (projectId: string, enabled: boolean): string | null => {
  const documents = useProjectDocuments(projectId, enabled);
  const items = useMemo(() => documents.data?.items ?? [], [documents.data]);
  const revisions = useProjectRevisions(
    projectId,
    items.map((document) => document.id),
    enabled,
  );
  if (!enabled) return null;
  const target = projectOpenTarget(items, (id) => revisions.byDocument.get(id)?.items ?? []);
  return target ? revisionWorkspaceHref(projectId, target.revision.id) : null;
};
