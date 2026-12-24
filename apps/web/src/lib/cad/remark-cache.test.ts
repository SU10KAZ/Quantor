import { QueryClient } from '@tanstack/react-query';
import { describe, expect, it } from 'vitest';

import { cadPipelineKey } from './pipeline-queries';
import { cadProjectRemarksKey, invalidateCadRemarks } from './remark-cache';
import { cadKeys } from './queries';
import type { IRemarkBinding } from './remarks';

const BINDING: IRemarkBinding = {
  projectId: 'p1',
  revisionId: 'r1',
  jobId: 'j1',
  attempt: 2,
  pageIndex: 3,
  legacyPdfPage: 4,
  view: 1,
  dxfSha256: null,
};

describe('сброс замечаний', () => {
  it('лист, список проекта с историей и конвейер - да; журнал задания и чужой проект - нет', async () => {
    const client = new QueryClient();
    const touched = [
      cadKeys.remarks(BINDING),
      [...cadProjectRemarksKey('p1'), 'list'],
      [...cadProjectRemarksKey('p1'), 'events', 'r1', 'k1'],
      cadPipelineKey('p1', 'r1'),
    ];
    const kept = [
      cadKeys.events('p1', 'r1', 'j1', 2),
      cadKeys.jobs('p1', 'r1'),
      [...cadProjectRemarksKey('p2'), 'list'],
    ];
    for (const key of [...touched, ...kept]) client.setQueryData(key, []);

    await invalidateCadRemarks(client, BINDING);

    const invalidated = (key: readonly unknown[]) => client.getQueryState(key)?.isInvalidated;
    expect(touched.map(invalidated)).toEqual([true, true, true, true]);
    expect(kept.map(invalidated)).toEqual([false, false, false]);
  });
});
