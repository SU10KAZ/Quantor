'use client';

import type {
  CadDocumentSummaryRead,
  CadProjectFloorsRead,
  DocumentRead,
  DocumentRevisionRead,
} from '@quantor/api-client';
import { useMemo } from 'react';

import { cadActivityByDocument, type IDocumentProcessActivity } from '@/lib/cad/document-activity';
import { useCadQueue } from '@/lib/cad/queue-queries';
import { splitDocumentGroups, type IScopedDocumentGroups } from '@/lib/documentSections';
import { useProjectDocuments, useProjectRevisions, useUpdateDocumentCalc } from '@/lib/queries';
import { useHasPermission } from '@/lib/session';

import { documentCounts } from './document-counts';

export interface IRevisionsOfDocument {
  readonly items: readonly DocumentRevisionRead[];
  readonly total: number;
}

/** Документы проекта и всё, что о них известно странице. */
export interface IOverviewDocuments {
  readonly items: readonly DocumentRead[];
  readonly pending: boolean;
  readonly failed: boolean;
  readonly refetch: () => void;
  readonly grouped: IScopedDocumentGroups<DocumentRead>;
  readonly revisions: ReadonlyMap<string, IRevisionsOfDocument | null>;
  readonly counts: ReadonlyMap<string, CadDocumentSummaryRead>;
  readonly activity: ReadonlyMap<string, IDocumentProcessActivity>;
  /** Сколько заданий проекта в очереди и в работе. */
  readonly jobs: number;
  /** `undefined` - права менять состав расчёта нет. */
  readonly onToggleCalc: ((documentId: string, includeInCalc: boolean) => void) | undefined;
  readonly togglingId: string | null;
  readonly toggleError: unknown;
}

export const useOverviewDocuments = (
  projectId: string,
  cadOn: boolean,
  floors: CadProjectFloorsRead | undefined,
): IOverviewDocuments => {
  const documents = useProjectDocuments(projectId);
  const items = useMemo(() => documents.data?.items ?? [], [documents.data]);
  const revisions = useProjectRevisions(
    projectId,
    items.map((document) => document.id),
  );
  const queue = useCadQueue(projectId, cadOn);
  const canEdit = useHasPermission('project.update');
  const update = useUpdateDocumentCalc(projectId);

  const grouped = useMemo(() => splitDocumentGroups(items), [items]);
  const counts = useMemo(() => documentCounts(floors), [floors]);
  const activity = useMemo(() => cadActivityByDocument(queue.data?.items), [queue.data?.items]);

  return {
    items,
    pending: documents.isPending,
    failed: documents.isError,
    refetch: () => void documents.refetch(),
    grouped,
    revisions: revisions.byDocument,
    counts,
    activity,
    jobs: (queue.data?.items ?? []).filter(
      ({ status }) => status === 'running' || status === 'queued',
    ).length,
    onToggleCalc: canEdit
      ? (documentId, includeInCalc) => update.mutate({ documentId, includeInCalc })
      : undefined,
    togglingId: update.isPending ? (update.variables?.documentId ?? null) : null,
    toggleError: update.isError ? update.error : null,
  };
};
