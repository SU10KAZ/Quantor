import type { CadMonolithSheetRead, CadPipelineSheetRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { nextInQueue, reviewQueue } from './review-queue';

const ar = (page: number, state: CadPipelineSheetRead['state'] = 'review') =>
  ({
    page_index: page,
    page_label: null,
    state,
    convert: { job_id: `j${page}` },
    views: [{ view: 1, has_dxf: true, approved: false, open_remarks: 0 }],
  }) as unknown as CadPipelineSheetRead;
const kr = (page: number, patch: Partial<CadMonolithSheetRead> = {}) =>
  ({
    id: `m${page}`,
    page_index: page + 1,
    mask_status: 'ready',
    has_masks: true,
    ...patch,
  }) as CadMonolithSheetRead;
const frame = (snapshot: string | null) => ({
  comment: 'Край',
  bbox_norm: [0, 0, 1, 1],
  snapshot_id: snapshot,
});
const queue = (sheets: CadPipelineSheetRead[], rows: CadMonolithSheetRead[], running = false) =>
  reviewQueue({
    sheets,
    masks: new Map(rows.map((row) => [row.page_index - 1, row])),
    volumeRunning: running,
    publication: 'new',
    labelOf: (page) => `К${page}`,
    currentPage: 0,
  });

it('АР и КР идут одной очередью по порядку страниц, лист КР - один раз', () => {
  const rows = queue([ar(0), ar(3), ar(1)], [kr(1), kr(2)]);
  const pages = [];
  let at = { pageIndex: 0, view: 1 };
  for (let i = 0; i < 4; i++) {
    const next = nextInQueue(rows, at, null);
    pages.push([next?.pageIndex, next?.pageLabel]);
    at = { pageIndex: next?.pageIndex ?? 0, view: 1 };
  }
  expect(pages).toEqual([
    [1, 'К1'],
    [2, 'К2'],
    [3, null],
    [0, null],
  ]);
});

it('лист на доработке - последним, после новой публикации - на своём месте', () => {
  const returned = kr(1, { review_frames: [frame('new')] as never });
  expect(nextInQueue(queue([ar(0), ar(3)], [returned]), { pageIndex: 0, view: 1 }, null)).toEqual(
    expect.objectContaining({ pageIndex: 3 }),
  );
  expect(nextInQueue(queue([ar(0)], [returned]), { pageIndex: 0, view: 1 }, null)).toEqual(
    expect.objectContaining({ pageIndex: 1 }),
  );
  const recheck = kr(1, { review_frames: [frame('old')] as never });
  expect(nextInQueue(queue([ar(0), ar(3)], [recheck]), { pageIndex: 0, view: 1 }, null)).toEqual(
    expect.objectContaining({ pageIndex: 1 }),
  );
});

it('принятые, с ошибкой, без контуров и ещё не построенные листы не предлагаются', () => {
  const rows = [
    kr(1, { mask_status: 'approved' }),
    kr(2, { mask_status: 'failed', has_masks: false }),
    kr(3, { has_masks: false }),
  ];
  const at = { pageIndex: 0, view: 1 };
  expect(nextInQueue(queue([ar(0)], rows), at, null)).toBeNull();
  expect(nextInQueue(queue([ar(0), ar(5, 'running')], rows, true), at, null)).toBeNull();
});
