import { describe, expect, it } from 'vitest';
import type { CadMaskSourceRead, CadMonolithSheetRead } from '@quantor/api-client';
import { testFloors, testSheet } from '@/lib/overview/test-floors';
import { reviewSheets, nextReviewSheet, overviewReview } from './ifc-review-queue';
const source = (revision_id: string, opts: Partial<CadMonolithSheetRead> = {}) =>
  ({
    revision_id,
    filename: 'Том 1.pdf',
    job_id: 'new',
    sheets: [{ revision_id, page_index: 1, mask_status: 'ready', has_masks: true, ...opts }],
  }) as CadMaskSourceRead;
const frame = (snapshot_id: string) =>
  [{ snapshot_id, resolved: false }] as CadMonolithSheetRead['review_frames'];
describe('Порядок проверки КР по проекту', () => {
  it('пропускает повтор той же страницы, чужие строки, блокировки и принятые листы', () => {
    const rows = reviewSheets([
      source('a'),
      source('a'),
      source('b'),
      source('c', { mask_status: 'approved' }),
      source('d', { has_masks: false }),
      source('e', { revision_id: 'f' }),
    ]);
    expect(rows.map((r) => r.revision_id)).toEqual(['a', 'b', 'c']);
    expect(nextReviewSheet(rows, rows[0]!)?.revision_id).toBe('b');
    expect(nextReviewSheet(rows, rows[1]!)?.revision_id).toBe('a');
  });
  it('приоритет повторной сверки совпадает с обзором, отложенные листы не зацикливаются', () => {
    const rows = reviewSheets([
      source('r1'),
      source('r2', { review_frames: frame('old') }),
      source('r3', { review_frames: frame('new') }),
    ]);
    const ar = testSheet(0, 'review', { revision_id: 'ar' });
    const floors = testFloors([], {
      unknown_floor: [
        testSheet(0, 'review', { section: 'kr' }),
        testSheet(0, 'review', { revision_id: 'r2', section: 'kr' }),
        ar,
      ],
    });
    expect(overviewReview(floors, rows).sheet?.revision_id).toBe('r2');
    expect(overviewReview({ ...floors, next_review: ar }, rows)).toEqual({
      sheet: ar,
      guide: false,
    });
    expect(nextReviewSheet(rows, rows[0]!)?.revision_id).toBe('r1');
    const done = rows.slice(1);
    expect(nextReviewSheet(done, done[0]!)).toBeUndefined();
  });
});
