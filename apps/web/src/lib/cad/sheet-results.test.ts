import { describe, expect, it } from 'vitest';

import {
  approvedPages,
  isViewApproved,
  latestSheetJobs,
  nextUnreviewed,
  readyDxfPages,
  shownSheetJobs,
  sheetJobsForPage,
} from './sheet-results';

const job = (patch: Record<string, unknown>) =>
  ({
    job_id: 'j',
    status: 'succeeded',
    result_status: 'completed_requires_review',
    requested_pages: [0],
    created_at: '2026-11-10T10:00:00Z',
    ...patch,
  }) as unknown as Parameters<typeof latestSheetJobs>[0][number];

describe('последний результат листа', () => {
  it('нет заданий или нет страниц - пустая карта', () => {
    expect(latestSheetJobs([]).size).toBe(0);
    expect(latestSheetJobs([job({ requested_pages: null })]).size).toBe(0);
    expect(latestSheetJobs([job({ requested_pages: [] })]).size).toBe(0);
  });

  it('распознан: оба выпускаемых итога', () => {
    const map = latestSheetJobs([
      job({ job_id: 'a', requested_pages: [0] }),
      job({ job_id: 'b', requested_pages: [1], result_status: 'no_cad_review_required' }),
    ]);
    expect(map.get(0)).toEqual({ jobId: 'a', kind: 'recognized', view: null, dxf: true });
    expect(map.get(1)).toEqual({ jobId: 'b', kind: 'recognized', view: null, dxf: false });
  });

  it('идущее задание - running, даже если у него есть итог прежней попытки', () => {
    const map = latestSheetJobs([
      job({ job_id: 'q', status: 'queued', result_status: null }),
      job({ job_id: 'r', status: 'running', result_status: 'failed', requested_pages: [1] }),
    ]);
    expect(map.get(0)?.kind).toBe('running');
    expect(map.get(1)?.kind).toBe('running');
  });

  it('отказ, ошибка и отмена - failed', () => {
    const map = latestSheetJobs([
      job({ job_id: 'a', status: 'failed', result_status: null, requested_pages: [0] }),
      job({ job_id: 'b', status: 'cancelled', result_status: null, requested_pages: [1] }),
      job({ job_id: 'c', result_status: 'failed', requested_pages: [2] }),
    ]);
    expect([0, 1, 2].map((page) => map.get(page)?.kind)).toEqual(['failed', 'failed', 'failed']);
  });

  it('страница в двух заданиях: берётся новее, независимо от порядка в списке', () => {
    const older = job({ job_id: 'old', created_at: '2026-11-09T10:00:00Z' });
    const newer = job({
      job_id: 'new',
      created_at: '2026-11-10T12:00:00Z',
      status: 'failed',
      result_status: null,
    });
    expect(latestSheetJobs([older, newer]).get(0)).toMatchObject({ jobId: 'new', kind: 'failed' });
    expect(latestSheetJobs([newer, older]).get(0)).toMatchObject({ jobId: 'new', kind: 'failed' });
  });

  it('новое задание не затрагивает листы, которых в нём нет', () => {
    const map = latestSheetJobs([
      job({ job_id: 'old', requested_pages: [0, 1], created_at: '2026-11-09T10:00:00Z' }),
      job({ job_id: 'new', requested_pages: [1], created_at: '2026-11-10T10:00:00Z' }),
    ]);
    expect(map.get(0)?.jobId).toBe('old');
    expect(map.get(1)?.jobId).toBe('new');
  });

  it('завершено без понятного итога - листа в карте нет', () => {
    expect(latestSheetJobs([job({ result_status: null })]).size).toBe(0);
  });
});

describe('показываемое задание листа и обновление', () => {
  const ready = job({ job_id: 'ready', created_at: '2026-11-10T10:00:00Z' });
  const newer = (patch: Record<string, unknown>) =>
    job({ job_id: 'newer', created_at: '2026-11-10T12:00:00Z', ...patch });

  it('более новое в очереди или идёт - показано готовое, новое - update', () => {
    for (const status of ['queued', 'running']) {
      const { shown, update } = sheetJobsForPage(
        [newer({ status, result_status: null }), ready],
        0,
      );
      expect(shown?.job_id).toBe('ready');
      expect(update?.job_id).toBe('newer');
    }
  });

  it('более новое упало или отменено - то же', () => {
    for (const status of ['failed', 'cancelled']) {
      const { shown, update } = sheetJobsForPage(
        [ready, newer({ status, result_status: null })],
        0,
      );
      expect(shown?.job_id).toBe('ready');
      expect(update?.job_id).toBe('newer');
    }
  });

  it('более новое готово - показано оно, обновления нет', () => {
    const { shown, update } = sheetJobsForPage([ready, newer({})], 0);
    expect(shown?.job_id).toBe('newer');
    expect(update).toBeNull();
  });

  it('готового нет - показано самое новое, обновления нет', () => {
    const only = newer({ status: 'queued', result_status: null });
    const failed = job({
      job_id: 'old',
      status: 'failed',
      result_status: null,
      created_at: '2026-11-09T10:00:00Z',
    });
    expect(sheetJobsForPage([failed, only], 0)).toEqual({ shown: only, update: null });
    expect(sheetJobsForPage([], 0)).toEqual({ shown: null, update: null });
  });

  it('чужая страница и трассы механики не считаются', () => {
    const route = newer({ job_type: 'cad_mep_route', status: 'queued', result_status: null });
    const other = newer({ requested_pages: [3], status: 'queued', result_status: null });
    expect(sheetJobsForPage([ready, route, other], 0)).toEqual({ shown: ready, update: null });
  });

  it('карта для списка листов: лист с обновлением остаётся готовым', () => {
    const map = shownSheetJobs([ready, newer({ status: 'running', result_status: null })]);
    expect(map.get(0)).toEqual({ jobId: 'ready', kind: 'recognized', view: null, dxf: true });
  });
});

describe('ярлык «CAD» в списке листов', () => {
  const stage = (result_status: string | null) =>
    ({ result_status }) as unknown as Parameters<typeof readyDxfPages>[0][number]['convert'];

  it('только листы, где показываемый прогон выпустил DXF', () => {
    const pages = readyDxfPages([
      { page_index: 0, convert: stage('completed_requires_review') },
      { page_index: 1, convert: stage('no_cad_review_required') },
      { page_index: 2, convert: stage('failed') },
      { page_index: 3, convert: null },
    ]);
    expect([...pages]).toEqual([0]);
  });
});

describe('одобрение листа', () => {
  const view = (patch: { approved?: boolean; has_dxf?: boolean; open_remarks?: number } = {}) => ({
    approved: false,
    has_dxf: true,
    ...patch,
  });

  it('лист одобрен, только когда одобрены все его виды', () => {
    const pages = approvedPages([
      { page_index: 0, views: [view({ approved: true }), view({ approved: true })] },
      { page_index: 1, views: [view({ approved: true }), view()] },
      { page_index: 2, views: [] },
      // Вид без DXF одобрить нельзя: лист из-за него не остаётся непроверенным навсегда.
      { page_index: 3, views: [view({ approved: true }), view({ has_dxf: false })] },
      { page_index: 4, views: [view({ has_dxf: false })] },
      // Замечание поставлено после одобрения.
      { page_index: 5, views: [view({ approved: true, open_remarks: 1 })] },
    ]);
    expect([...pages]).toEqual([0, 3]);
  });

  it('решение относится к показываемому прогону и своему виду', () => {
    const sheet = {
      convert: { job_id: 'new' },
      views: [
        { view: 1, approved: true },
        { view: 2, approved: false },
        { view: 3, approved: true, open_remarks: 2 },
      ],
    };
    expect(isViewApproved(sheet, 'new', 3)).toBe(false);
    expect(isViewApproved(sheet, 'new', 1)).toBe(true);
    expect(isViewApproved(sheet, 'new', 2)).toBe(false);
    expect(isViewApproved(sheet, 'old', 1)).toBe(false);
    expect(isViewApproved(null, 'new', 1)).toBe(false);
  });
});

describe('nextUnreviewed', () => {
  const v = (
    view: number,
    patch: { approved?: boolean; open_remarks?: number; has_dxf?: boolean } = {},
  ) => ({
    view,
    approved: false,
    open_remarks: 0,
    has_dxf: true,
    ...patch,
  });
  const row = (page_index: number, views: ReturnType<typeof v>[], job: string | null = 'j') => ({
    page_index,
    page_label: null,
    convert: job === null ? null : { job_id: job },
    views,
  });

  it('сначала другие виды листа, затем листы вперёд, затем с начала', () => {
    const at = { pageIndex: 4, view: 2 };
    const own = row(4, [v(1), v(2), v(3)]);
    expect(nextUnreviewed([row(1, [v(1)]), own, row(6, [v(1)])], at)).toMatchObject({
      pageIndex: 4,
      view: 3,
      sameSheet: true,
      named: true,
    });
    const last = row(4, [v(1, { approved: true }), v(2)]);
    expect(nextUnreviewed([row(6, [v(1)]), row(1, [v(1)]), last], at)?.pageIndex).toBe(6);
    expect(nextUnreviewed([row(1, [v(1)]), last], at)?.pageIndex).toBe(1);
    expect(nextUnreviewed([last], at)).toBeNull();
  });

  it('без DXF и без задания пропускается, одобренный с открытым замечанием - нет', () => {
    const at = { pageIndex: 0, view: 1 };
    const rows = [
      row(1, [v(1, { has_dxf: false })]),
      row(2, [v(1)], null),
      row(3, [v(1, { approved: true, open_remarks: 1 })]),
    ];
    expect(nextUnreviewed(rows, at)?.pageIndex).toBe(3);
  });
});
