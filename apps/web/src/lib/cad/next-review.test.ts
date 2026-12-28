import * as client from '@quantor/api-client';
import { QueryClient } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { findNextReviewHref, reviewDocumentIds } from './next-review';

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readCadPipeline: vi.fn(),
  readCadMonolithSheets: vi.fn(),
  listRevisionSheets: vi.fn(),
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;

const view = (number: number, approved: boolean) => ({
  view: number,
  has_dxf: true,
  approved,
  open_remarks: 0,
});

const sheet = (page: number, approved: boolean, state = approved ? 'done' : 'review') => ({
  page_index: page,
  page_label: null,
  state,
  convert: { job_id: `job-${page}` },
  views: [view(1, approved)],
});

const pipelines = (byRevision: Record<string, readonly unknown[]>): void => {
  vi.mocked(client.readCadPipeline).mockImplementation(({ path }) =>
    ok({ revision_id: path.revision_id, sheets: byRevision[path.revision_id] ?? [] }),
  );
};

const masks = (byRevision: Record<string, readonly (readonly [number, string])[]>): void => {
  vi.mocked(client.readCadMonolithSheets).mockImplementation(({ path }) =>
    ok({
      revision_id: path.revision_id,
      sheets: (byRevision[path.revision_id] ?? []).map(([page, status]) => ({
        page_index: page + 1,
        has_masks: true,
        mask_status: status,
      })),
    }),
  );
};

const find = (revisions: readonly string[]) =>
  findNextReviewHref(new QueryClient(), 'p1', revisions);

beforeEach(() => {
  vi.resetAllMocks();
  masks({});
  vi.mocked(client.listRevisionSheets).mockReturnValue(
    ok({ items: [{ page_index: 0 }, { page_index: 3 }, { page_index: 5 }] }),
  );
});

describe('следующий непроверенный лист', () => {
  it('документы с непроверенными листами - в порядке списка', () => {
    const document = (id: string, review: number) => ({
      document_id: id,
      sheets_review: review,
      sheets_done: 0,
      sheets_failed: 0,
      sheets_idle: 0,
      sheets_running: 0,
      sheets_total: review,
    });
    expect(
      reviewDocumentIds({ documents: [document('b', 1), document('c', 0), document('a', 2)] }, [
        'a',
        'b',
        'c',
      ]),
    ).toEqual(['a', 'b']);
  });

  it('первый неодобренный лист: позиция в ревизии, а не индекс страницы', async () => {
    pipelines({ r1: [sheet(0, true), sheet(5, false), sheet(3, false)] });
    expect(await find(['r1'])).toBe('/projects/p1/workspace?revision=r1&page=2&tab=cad');
  });

  it('в ревизии всё одобрено - берётся следующая', async () => {
    pipelines({ r1: [sheet(0, true)], r2: [sheet(3, false)] });
    expect(await find(['r1', 'r2'])).toBe('/projects/p1/workspace?revision=r2&page=2&tab=cad');
  });

  it('проверки ждёт лист без неодобренных видов - открывается он', async () => {
    pipelines({ r1: [sheet(5, true, 'review')] });
    expect(await find(['r1'])).toBe('/projects/p1/workspace?revision=r1&page=3&tab=cad');
  });

  it('листа в конвейере нет (маски КР) - открывается ревизия; ревизий нет - null', async () => {
    pipelines({ r1: [] });
    expect(await find(['r1'])).toBe('/projects/p1/workspace?revision=r1&tab=cad');
    expect(await find([])).toBeNull();
  });

  it('лист с принятой маской КР не открывается, хотя вид DXF на нём не одобрен', async () => {
    pipelines({ r1: [sheet(0, false), sheet(5, false)] });
    masks({ r1: [[0, 'approved']] });
    expect(await find(['r1'])).toBe('/projects/p1/workspace?revision=r1&page=3&tab=cad');
  });

  it.each(['needs_review', 'ready'])(
    'маску КР (%s) не приняли - открывается её лист',
    async (status) => {
      pipelines({ r1: [sheet(0, true)] });
      masks({
        r1: [
          [0, 'approved'],
          [3, status],
        ],
      });
      expect(await find(['r1'])).toBe('/projects/p1/workspace?revision=r1&page=2&tab=cad');
    },
  );

  it('недосчитанный лист с DXF проверять рано', async () => {
    pipelines({ r1: [sheet(0, false, 'idle'), sheet(5, false)] });
    expect(await find(['r1'])).toBe('/projects/p1/workspace?revision=r1&page=3&tab=cad');
  });

  it('строка маски без контуров вид CAD из проверки не исключает и сама цели не даёт', async () => {
    vi.mocked(client.readCadMonolithSheets).mockReturnValue(
      ok({
        revision_id: 'r1',
        sheets: [1, 4].map((page) => ({
          page_index: page,
          has_masks: false,
          mask_status: 'needs_review',
        })),
      }),
    );
    pipelines({ r1: [sheet(0, false)] });
    expect(await find(['r1'])).toBe('/projects/p1/workspace?revision=r1&page=1&tab=cad');
    pipelines({ r1: [sheet(0, true)] });
    expect(await find(['r1'])).toBe('/projects/p1/workspace?revision=r1&tab=cad');
  });
});
