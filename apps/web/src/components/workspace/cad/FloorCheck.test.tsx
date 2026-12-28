import type * as Api from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';

import { workspaceCadHref } from '@/lib/cad/workspace-url';
import { Camera } from '@/lib/viewer/camera';

import { useFloorCheck } from './FloorCheck';

const request = vi.hoisted(() => vi.fn());
const review = vi.hoisted(() => vi.fn());
vi.mock('@/lib/session', () => ({ useHasPermission: () => true }));
vi.mock('@quantor/api-client', async (original) => ({
  ...(await original<typeof Api>()),
  readCadFloorCheck: request,
  reviewCadFloorTrial: review,
}));

const revision = '11111111-1111-4111-8111-111111111111';
const control = {
  inputs_sha256: 'a'.repeat(64),
  publication_id: '22222222-2222-4222-8222-222222222222',
  grid: 'К1',
  floor: 3,
  direction: 'below',
  view: '7.1',
} as const;
const href = workspaceCadHref('p', { revision, position: 2, job: null, view: null, control });
const params = new URL(href, 'http://localhost').searchParams;
const camera = new Camera();
const navigate = vi.fn();
const goToPage = vi.fn();

function Page({ index, enabled }: { index: number; enabled: boolean }) {
  const check = useFloorCheck({
    projectId: 'p',
    revision,
    pageIndex: index,
    params,
    enabled,
    camera,
    navigate,
    pages: [{ page_index: 0 }, { page_index: 6 }, { page_index: 15 }, { page_index: 21 }],
    goToPage,
    page: { width: 1000, height: 500 },
    viewport: () => ({ width: 800, height: 600 }),
  });
  return (
    <>
      {check?.top}
      {check?.side}
      {check?.painter && <span>Слой активен</span>}
    </>
  );
}

it('показывает проекцию только на исходном листе, приближает расхождение и переключает сравнение', async () => {
  const user = userEvent.setup();
  const fit = vi.spyOn(camera, 'fitRect').mockImplementation(() => undefined);
  const client = new QueryClient();
  const show = (index: number, enabled = true) => (
    <QueryClientProvider client={client}>
      <Page index={index} enabled={enabled} />
    </QueryClientProvider>
  );
  const { rerender } = render(show(6, false));
  rerender(show(1));
  expect(request).not.toHaveBeenCalled();
  const current = {
    view: '7.1',
    grid: 'К1',
    floor: 3,
    top_mm: 9900,
    thickness_mm: 200,
    holes: 1,
    area_m2: 10,
    volume_m3: 2,
    section_page: null,
    vertical_top_mm: null,
  };
  const report: Api.CadFloorCheckRead = {
    revision_id: revision,
    inputs_sha256: control.inputs_sha256,
    accepted: false,
    current,
    neighbor: { ...current, floor: 2 },
    comparison: 'repeated_view',
    common_axes: null,
    residual_mm: null,
    slab_iou: null,
    vertical_iou: null,
    vertical_count: 2,
    outside_count: 1,
    section: {
      page: 16,
      status: 'single',
      observed_mm: 9900,
      delta_mm: 0,
      interval_mm: null,
      labels_norm: [[0.25, 0.5, 0.5, 0.75]],
    },
    gaps: [
      {
        floor: 4,
        plan_page: 22,
        reasons: ['Замечания к осям'],
        axes: [{ floor: 3, view: '7.1', common_axes: [5, 3], residual_mm: 2.45 }],
        thickness_mm: [250],
        plan_top_mm: 13200,
        section_top_mm: 13200,
        labels_norm: [
          [0.1, 0.2, 0.2, 0.25],
          [0.6, 0.2, 0.7, 0.25],
        ],
      },
    ],
    evidence: [
      {
        page: 1,
        region_id: revision,
        floor: 4,
        kind: 'gap',
        thickness_mm: 250,
        top_mm: 13200,
        status: 'context',
        quote: 'Плита в уровне +4-го этажа — 250 мм',
      },
    ],
    layers: [
      {
        kind: 'outside',
        area_m2: 0.01,
        clipped: false,
        polygons_norm: [
          [
            [
              [0.25, 0.5],
              [0.5, 0.5],
              [0.5, 0.75],
              [0.25, 0.5],
            ],
          ],
        ],
      },
    ],
  };
  request.mockResolvedValue({ data: report });
  rerender(show(6));
  expect(await screen.findByText(/повтор этого же плана/)).toBeVisible();
  expect(screen.queryByText(/100 %/)).toBeNull();
  expect(screen.getByText('Слой активен')).toBeVisible();
  expect(screen.getByText(/Пропущен этаж 4/)).toBeVisible();
  expect(screen.getByText('Замечания к осям')).toBeVisible();
  expect(screen.getByText('Отметка совпадает с запиской.')).toBeVisible();
  expect(screen.getByText(/Толщина на плане: 250 мм. Совпадает с запиской/)).toBeVisible();
  expect(screen.getByText(/оси 5 × 3, невязка 2,45 мм/)).toBeVisible();
  expect(screen.getByRole('link', { name: 'Проверить план · PDF 22' })).toHaveAttribute(
    'href',
    `/projects/p/workspace?revision=${revision}&page=4`,
  );
  expect(screen.getByText(/Плита в уровне/)).toBeVisible();
  expect(screen.getByRole('link', { name: 'PDF 1' })).toHaveAttribute(
    'href',
    expect.stringContaining(`region=${revision}&citation=${revision}`),
  );
  await user.click(screen.getByText('Открыть разрез'));
  expect(goToPage).toHaveBeenCalledWith(2, { sectionPage: '16', job: null, view: null });
  params.set('sectionPage', '16');
  rerender(show(15));
  expect(screen.getByText('Вернуться на план')).toBeVisible();
  await user.click(screen.getByText('Приблизить участок 1 из 2'));
  expect(fit).toHaveBeenCalledWith(
    expect.objectContaining({ x: 100, y: 100 }),
    expect.anything(),
    10,
  );
  expect(screen.queryByText('За плитой и в вырезах')).toBeNull();
  params.delete('sectionPage');
  rerender(show(6));
  await user.click(screen.getByText('Только PDF'));
  expect(screen.queryByText('Слой активен')).toBeNull();
  await user.click(screen.getByText(/Приблизить участок/));
  expect(fit).toHaveBeenCalledWith(
    { x: 250, y: 250, width: 250, height: 125 },
    { width: 800, height: 600 },
    10,
  );
  expect(screen.getByText('Слой активен')).toBeVisible();
  await user.click(screen.getByText('С этажом выше'));
  expect(navigate).toHaveBeenCalledWith({ compare: 'above' });
  await user.click(screen.getByText('Проверить пробную правку'));
  expect(navigate).toHaveBeenCalledWith({ trial: '1' });
  const digest = 'b'.repeat(64);
  params.set('trial', '1');
  request.mockResolvedValue({
    data: {
      ...report,
      trial: {
        status: 'review',
        candidate_sha256: digest,
        trimmed_ids: ['v'],
        removed_ids: [],
        outside_count: 0,
        vertical_iou: null,
        opposite_iou_before: null,
        opposite_iou_after: null,
        outside_m2: 0,
        layers: [],
      } satisfies Api.CadFloorTrialRead,
    },
  });
  rerender(show(6));
  await user.click(await screen.findByText('Показать кандидата'));
  expect(screen.getByText('Совпадение стен и колонн снизу: нет сравнения')).toBeVisible();
  expect(screen.getByText('Одобрить пробу')).toBeDisabled();
  await user.type(screen.getByLabelText('Обоснование решения'), 'Сверено');
  await user.click(screen.getByText('Одобрить пробу'));
  expect(review).toHaveBeenCalledWith(
    expect.objectContaining({
      body: expect.objectContaining({
        candidate_sha256: digest,
        previous_version: 0,
        approved: true,
        comment: 'Сверено',
      }),
    }),
  );
  params.delete('trial');
  rerender(show(7));
  expect(screen.queryByText('Слой активен')).toBeNull();
  request.mockResolvedValue({ data: { ...report, current: { ...current, view: '7.2' } } });
  rerender(show(6));
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.queryByText('Слой активен')).toBeNull();
});
