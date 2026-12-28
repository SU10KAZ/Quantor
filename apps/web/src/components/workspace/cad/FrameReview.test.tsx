import type { CadMonolithSheetMasksRead, CadMonolithSheetRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { MONOLITH_POLL_MS } from '@/lib/cad/monolith-queries';
import { FrameReview } from './FrameReview';
import { useFrameTrial } from './useFrameTrial';

const original = [
  [
    [10, 10],
    [90, 10],
    [90, 90],
    [10, 90],
    [10, 10],
  ],
];
const variant = [
  [
    [10, 10],
    [20, 10],
    [30, 12],
    [40, 10],
    [90, 10],
    [90, 90],
    [10, 90],
    [10, 10],
  ],
];
const pdf = 'e'.repeat(64);
const masks: CadMonolithSheetMasksRead = {
  revision_id: 'rev',
  page_index: 2,
  mask_status: 'needs_review',
  sheet_kind: 'slab',
  page_size_pt: [100, 100],
  rotation: 0,
  window_pt: null,
  elements: [{ id: 'm', element_class: 'slab', polygons_pt: [original] }],
};
const sheet: CadMonolithSheetRead = {
  ...masks,
  id: 's',
  updated_at: '2026-01-01T10:00:00.001001Z',
  areas_m2: {},
  building_keys: [],
  counts: {},
  elevation_m: null,
  extraction_mode: 'revit_raster_tiles',
  has_masks: true,
  qa_notes: [],
  title: null,
  review_frames: [
    { comment: 'Край', snapshot_id: 'p', bbox_norm: [0.2, 0.05, 0.4, 0.15] },
    { comment: 'Другой', snapshot_id: 'p', bbox_norm: [0.1, 0.05, 0.3, 0.15] },
    { comment: 'Прежний', snapshot_id: 'old', bbox_norm: [0.1, 0.25, 0.3, 0.35] },
    { comment: 'Закрытый', snapshot_id: 'p', resolved: true, bbox_norm: [0.1, 0.35, 0.3, 0.45] },
  ],
};
const proposal = {
  schema: 'review.geometry.v1',
  check: 'geometry-verified',
  source: 'Проверка',
  pdf,
  publication: 'p',
  revision: 'rev',
  updatedAt: sheet.updated_at,
  page: 2,
  size: masks.page_size_pt,
  rotation: 0,
  index: 0,
  frame: sheet.review_frames?.[0]?.bbox_norm,
  maskId: 'm',
  kind: 'slab',
  original,
  variant,
};
const entry = { review_only: true, accepted: false, proposal };
const ready = {
  status: 'ready',
  entries: [entry],
  holds: [
    { index: 1, reason: 'material' },
    { index: 2, reason: 'stale' },
    { index: 3, reason: 'resolved' },
  ],
};
const state = (status: string) => ({ status, entries: [], holds: [] });
const launch = 'Построить контуры по замечаниям';
function delayedResponse() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
const click = (text: string) => fireEvent.click(screen.getByText(text));
function Test({ index, version }: { index?: number; version: string }) {
  const { controls, paint } = useFrameTrial('project', version, index, sheet, masks, pdf, 'p');
  return (
    <>
      {controls && <FrameReview comparison={controls} number={(index ?? 0) + 1} />}
      <output>{paint?.mode ?? 'layers'}</output>
    </>
  );
}
function mount(fetch: typeof globalThis.fetch) {
  vi.stubGlobal('fetch', fetch);
  const client = new QueryClient();
  const panel = (index?: number, version = 'first') => (
    <QueryClientProvider client={client}>
      <Test index={index} version={version} />
    </QueryClientProvider>
  );
  const { rerender } = render(panel());
  return (index?: number, version?: string) => rerender(panel(index, version));
}
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it('только явный запуск из idle, опрос очереди и остановка после готовности', async () => {
  vi.useFakeTimers();
  const sequence = [state('idle'), state('queued'), state('running'), ready];
  const requests: Request[] = [];
  const select = mount(async (input, init) => {
    requests.push(new Request(input, init));
    return Response.json(sequence.shift());
  });
  const tick = async (ms = 5) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  select(2);
  select(3);
  select();
  await tick();
  expect(requests).toHaveLength(0);
  select(0);
  await tick();
  await tick(MONOLITH_POLL_MS * 2);
  expect(requests.map((r) => r.method)).toEqual(['GET']);
  click(launch);
  await tick();
  expect(screen.getByText(/в очереди/)).toBeVisible();
  expect(screen.queryByText(launch)).toBeNull();
  expect(await requests[1]?.json()).toEqual({
    snapshot_id: 'p',
    expected_updated_at: sheet.updated_at,
  });
  await tick(MONOLITH_POLL_MS);
  expect(screen.getByText(/Проверяем границы/)).toBeVisible();
  await tick(MONOLITH_POLL_MS);
  expect(screen.getByText('Вариант сервера')).toBeVisible();
  click('После');
  expect(screen.getByText('after')).toBeVisible();
  await tick(MONOLITH_POLL_MS * 3);
  expect(requests.map((r) => r.method)).toEqual(['GET', 'POST', 'GET', 'GET']);
  expect(
    requests.every(
      (r) =>
        new URL(r.url).pathname ===
        '/api/v1/projects/project/revisions/rev/cad/monolith/sheets/2/frame-review',
    ),
  ).toBe(true);
  click('Завершить сравнение');
  expect(screen.getByText('layers')).toBeVisible();
  click('Показать вариант сервера');
  expect(screen.getByText('before')).toBeVisible();
  select(1);
  expect(screen.getByText(/Риск потери материала/)).toBeVisible();
  expect(screen.getByText('layers')).toBeVisible();
  select(0);
  expect(screen.getByText('before')).toBeVisible();
});

it('поздний GET не заменяет выбранный JSON и не возвращает сравнение после закрытия', async () => {
  const delayed = delayedResponse();
  const select = mount(() => delayed.promise);
  select(0);
  const file = Object.assign(new File(['x'], 'local.json'), {
    text: async () => JSON.stringify([entry]),
  });
  fireEvent.change(screen.getByLabelText('Открыть варианты с компьютера'), {
    target: { files: [file] },
  });
  await screen.findByText('Локальный файл');
  click('Наложение');
  delayed.resolve(Response.json(ready));
  await screen.findByText('Показать вариант сервера');
  expect(screen.getByText('overlay')).toBeVisible();
  click('Завершить сравнение');
  expect(screen.getByText('layers')).toBeVisible();
  expect(screen.queryByText('После')).toBeNull();
});

it('не переносит запоздавший POST на другую версию листа', async () => {
  const delayed = delayedResponse();
  const select = mount(async (input, init) =>
    new Request(input, init).method === 'POST' ? delayed.promise : Response.json(state('idle')),
  );
  select(0);
  fireEvent.click(await screen.findByText(launch));
  await screen.findByText(/Запускаем построение контуров/);
  select();
  select(0, 'next');
  await screen.findByText(launch);
  await act(async () => {
    delayed.resolve(Response.json(ready));
  });
  expect(screen.getByText('layers')).toBeVisible();
  expect(screen.getByText(launch)).toBeVisible();
});

it('поздний idle после повторного открытия не затирает ответ запуска', async () => {
  const post = delayedResponse();
  const stale = delayedResponse();
  let reads = 0;
  const select = mount(async (input, init) => {
    if (new Request(input, init).method === 'POST') return post.promise;
    return ++reads === 1 ? Response.json(state('idle')) : stale.promise;
  });
  select(0);
  fireEvent.click(await screen.findByText(launch));
  await screen.findByText(/Запускаем построение контуров/);
  select();
  select(0);
  await waitFor(() => expect(reads).toBe(2));
  post.resolve(Response.json(ready));
  await screen.findByText('Вариант сервера');
  await act(async () => {
    stale.resolve(Response.json(state('idle')));
  });
  expect(screen.getByText('before')).toBeVisible();
  expect(screen.queryByText(launch)).toBeNull();
});

it('после ошибки чтения или конфликта при запуске обновляет состояние без повторного POST', async () => {
  const methods: string[] = [];
  const responses = [
    new Response(null, { status: 503 }),
    Response.json(state('idle')),
    new Response(null, { status: 409 }),
    Response.json(ready),
  ];
  const select = mount(async (input, init) => {
    methods.push(new Request(input, init).method);
    return responses.shift()!;
  });
  select(0);
  await screen.findByText(/Не удалось получить/);
  click('Обновить результат');
  fireEvent.click(await screen.findByText(launch));
  await screen.findByText(/Не удалось запустить/);
  expect(screen.queryByText(launch)).toBeNull();
  click('Обновить результат');
  await screen.findByText('Вариант сервера');
  expect(methods).toEqual(['GET', 'GET', 'POST', 'GET']);
});

it('учитывает лист, на котором все рамки удержаны', async () => {
  const select = mount(async () =>
    Response.json({
      ...ready,
      entries: [],
      holds: [{ index: 0, reason: 'ambiguous_frame' }, ...ready.holds],
    }),
  );
  select(0);
  await screen.findByText(/несколько возможных границ/);
  expect(screen.getByText('layers')).toBeVisible();
});

it.each([
  [state('unavailable'), /для этого листа нельзя/],
  [state('failed'), /Не удалось построить/],
  [{ ...ready, entries: [{ ...entry, accepted: true }] }, /Не удалось подтвердить/],
  [
    {
      ...ready,
      entries: [{ ...entry, proposal: { ...proposal, updatedAt: '2026-01-01T10:00:00.001002Z' } }],
    },
    /Не удалось подтвердить/,
  ],
  [{ ...ready, holds: ready.holds.slice(1) }, /Не удалось подтвердить/],
  [
    { ...ready, holds: [...ready.holds.slice(1), { index: 0, reason: 'material' }] },
    /Не удалось подтвердить/,
  ],
  [
    { ...ready, holds: [...ready.holds.slice(1), { index: 1, reason: 'bad reason' }] },
    /Не удалось подтвердить/,
  ],
  [
    { ...ready, entries: [{ ...entry, proposal: { ...proposal, variant: original } }] },
    /Проверьте рамку/,
  ],
] as const)('не рисует при отказе или ошибке пакета #%#', async (response, message) => {
  const select = mount(async () => Response.json(response));
  select(0);
  await screen.findByText(message);
  expect(screen.queryByText(launch)).toBeNull();
  expect(screen.queryByText('После')).toBeNull();
  expect(screen.getByText('layers')).toBeVisible();
});
