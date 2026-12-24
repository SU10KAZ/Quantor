/**
 * Ключи запросов замечаний CAD и их сброс - в одном месте: замечание видно на листе, в общем списке
 * проекта и в конвейере листа, и после любого изменения они обязаны разойтись одинаково (ADR-0066).
 */

import type { QueryClient } from '@tanstack/react-query';

import { cadPipelineKey } from './pipeline-queries';

/** Начало ключей замечаний вида: попытка, страница и вид дописываются после. */
export const cadJobRemarksKey = (projectId: string, revisionId: string, jobId: string) =>
  ['cad', projectId, revisionId, 'job', jobId, 'remarks'] as const;

/** Начало ключей общего списка проекта и историй замечаний. */
export const cadProjectRemarksKey = (projectId: string) =>
  ['cad', projectId, 'project-remarks'] as const;

interface IRemarkOwner {
  readonly projectId: string;
  readonly revisionId: string;
  readonly jobId: string;
}

/** Замечания вида, список проекта с историями и конвейер листа (открытые держат одобрение). */
export const invalidateCadRemarks = (
  client: QueryClient,
  { projectId, revisionId, jobId }: IRemarkOwner,
): Promise<unknown> =>
  Promise.all([
    client.invalidateQueries({ queryKey: cadJobRemarksKey(projectId, revisionId, jobId) }),
    client.invalidateQueries({ queryKey: cadProjectRemarksKey(projectId) }),
    client.invalidateQueries({ queryKey: cadPipelineKey(projectId, revisionId) }),
  ]);
