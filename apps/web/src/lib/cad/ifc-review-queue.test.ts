import { describe, expect, it } from 'vitest';
import type { CadMaskSourceRead, CadMonolithSheetRead } from '@quantor/api-client';
import { testFloors, testSheet } from '@/lib/overview/test-floors';
import {
  reviewFocus,
  reviewScope,
  reviewSheets,
  nextReviewSheet,
  overviewReview,
} from './ifc-review-queue';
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

const typed = (index: number, patch: Partial<CadMonolithSheetRead> = {}): CadMonolithSheetRead => ({
  id: 's' + index,
  revision_id: 'a',
  page_index: index,
  mask_status: 'ready',
  scale_confirmed: true,
  has_axes: true,
  has_mask_3d: true,
  has_masks: true,
  building_keys: ['1'],
  title: 'План этажа ' + index,
  elevation_m: index * 3,
  sheet_kind: 'horizontal',
  extraction_mode: 'vector_fill',
  counts: { slab: 1, slab_hole: 2 },
  areas_m2: { slab: 100 },
  qa_notes: [],
  updated_at: 'v1',
  ...patch,
});

const batch = (...sheets: CadMonolithSheetRead[]): CadMaskSourceRead => ({
  ...source('a'),
  sheets,
});

describe('Первый проход инженера', () => {
  it('500 однотипных листов дают один пример, после приёмки выборка не растёт', () => {
    const sheets = Array.from({ length: 500 }, (_, i) => typed(i + 1));
    const rows = reviewSheets([batch(...sheets)]);
    const before = reviewFocus(rows);
    expect(before.rows.map((r) => r.sheet.page_index)).toEqual([1]);
    expect(before.similar).toBe(499);
    expect(rows.filter((r) => r.state === 'open')).toHaveLength(500);
    const accepted = typed(1, { mask_status: 'approved' });
    const after = reviewSheets([batch(accepted, ...sheets.slice(1))]);
    expect(reviewFocus(after).rows).toHaveLength(0);
    expect(reviewFocus(after).similar).toBe(499);
    expect(after.filter((r) => r.state === 'approved')).toHaveLength(1);
    expect(reviewScope(after, '/projects/p/building3d?check=1&status=all', 'p')).toHaveLength(500);
  });

  it('сначала замечания и неполные данные, затем пример, возвраты и отказы остаются отдельно', () => {
    const rows = reviewSheets(
      [
        batch(
          typed(1),
          typed(2, { counts: { slab_hole: 2, slab: 1 } }),
          typed(3, { review_frames: frame('old') }),
          typed(4, { review_frames: frame('new') }),
          typed(5, { mask_status: 'needs_review' }),
          typed(6, { scale_confirmed: false }),
          typed(7, { building_keys: [] }),
          typed(8, { has_mask_3d: false }),
          typed(9, { qa_notes: ['Неясная толщина'] }),
          typed(10, { counts: { slab: 1, opening_review: 1 } }),
          typed(11, {
            guide_progress: { version: 1, snapshot_id: 'new', answers: { 'step:0': 0 } },
          }),
          typed(12, { has_masks: false }),
          typed(13, { areas_m2: {} }),
          typed(14, { elevation_m: null }),
          typed(15, { marks: ['Ось'] }),
        ),
      ],
      true,
    );
    const focus = reviewFocus(rows);
    expect(focus.rows[0]?.sheet.page_index).toBe(3);
    expect(focus.risks.map((r) => r.sheet.page_index).sort((a, b) => a - b)).toEqual([
      3, 5, 6, 7, 8, 9, 10, 11, 13, 14, 15,
    ]);
    expect(focus.examples.map((r) => r.sheet.page_index)).toEqual([1]);
    expect(focus.similar).toBe(1);
    expect(focus.returned).toBe(1);
    expect(rows).toHaveLength(15);
  });

  it('не смешивает ревизии, корпуса, площади, типы и разные публикации', () => {
    const rows = reviewSheets([
      batch(
        typed(1),
        typed(2, { building_keys: ['2'] }),
        typed(3, { areas_m2: { slab: 101 } }),
        typed(4, { sheet_kind: 'foundation' }),
      ),
      { ...batch(typed(5)), job_id: 'another' },
      source('b', typed(1, { revision_id: 'b' })),
    ]);
    expect(reviewFocus(rows).examples).toHaveLength(6);
  });

  it('«Далее» учитывает выбранную очередь и том, поиск не делает повтор новым примером', () => {
    const rows = reviewSheets([
      batch(typed(1), typed(2), typed(3, { has_axes: false })),
      source('b', typed(1, { revision_id: 'b' })),
    ]);
    const url = '/projects/p/building3d?check=1&volume=a';
    const focus = reviewScope(rows, url, 'p');
    expect(focus.map((r) => r.sheet.page_index)).toEqual([3, 1]);
    expect(nextReviewSheet(focus, focus[0]!)?.sheet.page_index).toBe(1);
    expect(reviewScope(rows, url + '&q=2', 'p')).toHaveLength(0);
    expect(reviewScope(rows, url + '&status=all&q=2', 'p')).toHaveLength(1);
    expect(reviewScope(rows, '/projects/p/building3d?list=1&filter=focus&revision=a', 'p')).toEqual(
      focus,
    );
    expect(reviewScope(rows, '/projects/p', 'p')).toHaveLength(3);
    const risks = reviewScope(rows, url + '&status=risks', 'p');
    expect(nextReviewSheet(risks, risks[0]!)).toBeUndefined();
  });
});

const flagged = (index: number, patch: Partial<CadMonolithSheetRead> = {}) =>
  typed(index, {
    mask_status: 'needs_review',
    building_keys: [],
    counts: { slab: 1, shaft_review: index === 237 ? 8 : 2 },
    qa_notes: ['Проверить участок ' + index],
    areas_m2: { slab: 100 + index },
    ...patch,
  });

describe('Группы причин проверки', () => {
  it('500 непринятых листов с разными площадями и текстами дают одну группу и 500 рисков', () => {
    const rows = reviewSheets([batch(...Array.from({ length: 500 }, (_, i) => flagged(i + 1)))]);
    const focus = reviewFocus(rows);
    expect(focus.rows.map((r) => r.sheet.page_index)).toEqual([237]);
    expect(focus.groups.get(focus.rows[0]!)).toHaveLength(499);
    expect(focus.risks).toHaveLength(500);
    expect(focus.grouped).toBe(500);
    expect(focus.similar).toBe(0);
    expect(rows.every((r) => r.state === 'open')).toBe(true);
    const url = '/projects/p/building3d?check=1';
    const short = reviewScope(rows, url, 'p');
    expect(nextReviewSheet(short, short[0]!)).toBeUndefined();
    expect(reviewScope(rows, url + '&status=risks', 'p')).toHaveLength(500);
    expect(reviewScope(rows, url + '&q=401', 'p')[0]?.sheet.page_index).toBe(401);
  });

  it('не прячет ручные отметки, смену публикации, незавершённые ответы и неполные данные', () => {
    const rows = reviewSheets([
      batch(
        flagged(1),
        flagged(2, { qa_notes: ['Два', 'Замечания'] }),
        flagged(3, { review_frames: frame('old') }),
        flagged(4, { review_frames: frame('new') }),
        flagged(5, { marks: ['Ось'] }),
        flagged(6, {
          guide_progress: { snapshot_id: 'new', version: 1, answers: { 'step:0': 0 } },
        }),
        flagged(7, { sheet_kind: 'unknown' }),
        flagged(8, { counts: {} }),
        flagged(9, { has_axes: undefined }),
        flagged(10, { mask_status: 'approved' }),
      ),
    ]);
    const focus = reviewFocus(rows);
    expect(focus.grouped).toBe(2);
    expect(focus.rows.map((r) => r.sheet.page_index).sort((a, b) => a - b)).toEqual([
      2, 3, 5, 6, 7, 8, 9,
    ]);
    expect(focus.rows[0]?.state).toBe('recheck');
    expect(focus.returned).toBe(1);
    expect(focus.risks).toHaveLength(8);
  });

  it('различает флаги, масштаб, оси, 3D, корпус, вид, публикацию и ревизию', () => {
    const rows = reviewSheets([
      batch(
        flagged(1),
        flagged(2),
        flagged(3, { scale_confirmed: false }),
        flagged(4, { has_axes: false }),
        flagged(5, { has_mask_3d: false }),
        flagged(6, { building_keys: ['1'] }),
        flagged(7, { sheet_kind: 'vertical' }),
        flagged(8, { qa_notes: [] }),
        flagged(9, { counts: { slab: 1, perimeter_review: 1 } }),
      ),
      { ...batch(flagged(10)), job_id: 'another' },
      source('b', flagged(1, { revision_id: 'b' })),
    ]);
    const focus = reviewFocus(rows);
    expect(focus.groups.size).toBe(1);
    expect(focus.rows).toHaveLength(10);
    expect(focus.risks).toHaveLength(11);
  });
});

it('в списке КР сохраняет фильтр для следующего листа и различает все листы и первый проход', () => {
  const rows = reviewSheets([
    batch(typed(1), typed(2), typed(3, { counts: { beam: 1 } }), typed(4, { counts: { beam: 2 } })),
  ]);
  const base = '/projects/p/building3d?source=masks&list=1&revision=a';
  expect(reviewScope(rows, base + '&filter=beam', 'p').map((r) => r.sheet.page_index)).toEqual([
    3, 4,
  ]);
  expect(reviewScope(rows, base + '&filter=', 'p')).toHaveLength(4);
  expect(reviewScope(rows, base, 'p')).toHaveLength(3);
});
