import type { CadQueueItemRead, DocumentRevisionRead } from '@quantor/api-client';

import { queueJobLabel } from './queue-view';

/**
 * Агрегированная активность обработки документа (альбома) по очереди CAD и состоянию
 * последней ревизии. Используется для визуальных индикаторов и тултипов в списке документов.
 */

export interface IDocumentProcessActivity {
  readonly running: number;
  readonly queued: number;
  readonly label: string;
}

const pushUnique = (list: string[], value: string): void => {
  if (!list.includes(value)) list.push(value);
};

const formatActivityLabel = (
  running: number,
  queued: number,
  runningLabels: readonly string[],
  queuedLabels: readonly string[],
): string => {
  if (running > 0) {
    const base = `Выполняется: ${runningLabels.join(', ')}`;
    return queued > 0 ? `${base} · в очереди ещё ${queued}` : base;
  }
  const base = `В очереди: ${queuedLabels.join(', ')}`;
  return queued > 1 ? `${base} (${queued})` : base;
};

interface IAccumulator {
  running: number;
  queued: number;
  readonly runningLabels: string[];
  readonly queuedLabels: string[];
}

export const cadActivityByDocument = (
  items: readonly CadQueueItemRead[] | null | undefined,
): ReadonlyMap<string, IDocumentProcessActivity> => {
  const byDoc = new Map<string, IAccumulator>();

  for (const item of items ?? []) {
    if (item.document_id === null) continue;
    if (item.status !== 'running' && item.status !== 'queued') continue;

    let entry = byDoc.get(item.document_id);
    if (!entry) {
      entry = { running: 0, queued: 0, runningLabels: [], queuedLabels: [] };
      byDoc.set(item.document_id, entry);
    }

    const jobLabel = queueJobLabel(item.job_type);
    if (item.status === 'running') {
      entry.running += 1;
      pushUnique(entry.runningLabels, jobLabel);
    } else {
      entry.queued += 1;
      pushUnique(entry.queuedLabels, jobLabel);
    }
  }

  const result = new Map<string, IDocumentProcessActivity>();
  for (const [docId, entry] of byDoc.entries()) {
    result.set(docId, {
      running: entry.running,
      queued: entry.queued,
      label: formatActivityLabel(
        entry.running,
        entry.queued,
        entry.runningLabels,
        entry.queuedLabels,
      ),
    });
  }
  return result;
};

export const mergeDocumentActivity = (
  cad: IDocumentProcessActivity | null | undefined,
  latestRevision: DocumentRevisionRead | null | undefined,
): IDocumentProcessActivity | null => {
  let running = cad?.running ?? 0;
  let queued = cad?.queued ?? 0;
  const parts: string[] = [];

  if (cad && (cad.running > 0 || cad.queued > 0)) {
    parts.push(cad.label);
  }

  if (latestRevision) {
    if (latestRevision.geometry_status === 'extracting') {
      running += 1;
      pushUnique(parts, 'Подготовка листов');
    } else if (latestRevision.geometry_status === 'pending') {
      queued += 1;
      pushUnique(parts, 'Подготовка листов в очереди');
    }

    if (latestRevision.processing_status === 'importing') {
      running += 1;
      pushUnique(parts, 'Импорт');
    } else if (latestRevision.processing_status === 'pending') {
      queued += 1;
      pushUnique(parts, 'Импорт в очереди');
    }
  }

  if (running === 0 && queued === 0) return null;

  return {
    running,
    queued,
    label: parts.join(' · '),
  };
};
