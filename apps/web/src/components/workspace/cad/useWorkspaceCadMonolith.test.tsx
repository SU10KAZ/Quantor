import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { expect, it, vi } from 'vitest';

import { cadMonolithSheetsKey } from '@/lib/cad/monolith-queries';
import { Camera } from '@/lib/viewer/camera';

import { MaskAcceptance } from './MaskAcceptance';
import { MaskFramePopover } from './MaskFramePopover';
import { useWorkspaceCadMonolith } from './useWorkspaceCadMonolith';

const api = vi.hoisted(() => ({ sheets: vi.fn(), masks: vi.fn(), update: vi.fn() }));
vi.mock('@quantor/api-client', () => ({
  readCadMonolithSheets: api.sheets,
  readCadMonolithSheetMasks: api.masks,
  updateCadMonolithSheet: api.update,
  createCadMonolithJob: vi.fn(),
}));

it('примерка не заменяет маску, отключает приёмку и связывает замечание с опубликованным срезом', async () => {
  const client = new QueryClient();
  const sheet = {
    page_index: 1,
    has_masks: true,
    updated_at: 'v1',
    qa_notes: ['Проверить масштаб'],
  };
  const original = [
    [20.2, 10],
    [50, 10],
    [50, 30],
    [20.2, 30],
    [20.2, 10],
  ];
  const source = [
    [20, 10],
    [50, 10],
    [50, 30],
    [20, 30],
  ];
  api.sheets.mockResolvedValue({
    data: {
      revision_id: 'r',
      sheets: [sheet],
      published_job_id: 'published',
      latest_job: { stage_mode: 'auto_masks', job_id: 'failed', status: 'failed' },
    },
  });
  api.masks.mockResolvedValue({
    data: {
      revision_id: 'r',
      page_index: 1,
      page_size_pt: [100, 100],
      rotation: 0,
      elements: [
        {
          id: 'm',
          element_class: 'review',
          polygons_pt: [[original]],
          details: {
            primitive_review: {
              schema: 'cad_monolith.primitive_review.v1',
              ambiguous: 0,
              source_ring_pt: source,
              edge_match: true,
              edge_count: 4,
              edges: [0, 1, 2, 3].map((side) => ({ side, primitive: `1:10:0:${side}` })),
            },
          },
        },
      ],
    },
  });
  api.update.mockReset().mockRejectedValueOnce({ detail: { code: 'CAD_RESULT_NOT_READY' } });
  const { result } = renderHook(
    () =>
      useWorkspaceCadMonolith({
        projectId: 'p',
        revisionId: 'r',
        pageIndex: 0,
        load: true,
        onOpenPage: vi.fn(),
        onFit: vi.fn(),
      }),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
  await waitFor(() => expect(result.current.side?.masks?.elements).toHaveLength(1));
  act(() => result.current.side?.onFocusMask?.('m'));
  act(() => result.current.side?.onSourcePreview?.(true));
  expect(result.current.paintData?.masks.elements[0]?.polygons_pt).toEqual([[source]]);
  expect(result.current.side?.masks?.elements[0]?.polygons_pt).toEqual([[original]]);
  expect(result.current.sourceSnap?.points[0]).toEqual([0.2, 0.1]);
  expect(result.current.sourceSnap?.selected).toEqual({ snapshot_id: 'published', mask_id: 'm' });
  act(() => result.current.side?.onSetStatus('approved'));
  expect(api.update).not.toHaveBeenCalled();
  act(() => result.current.side?.review?.startFrame());
  act(() => result.current.side?.review?.drawFrame([0.1, 0.1, 0.5, 0.5]));
  api.sheets.mockResolvedValue({
    data: {
      revision_id: 'r',
      sheets: [{ ...sheet, updated_at: 'v2' }],
      published_job_id: 'new',
      latest_job: { stage_mode: 'auto_masks', job_id: 'new', status: 'succeeded' },
    },
  });
  act(() => result.current.side?.review?.saveFrame('Сместить грань'));
  await waitFor(() =>
    expect(api.update).toHaveBeenCalledWith(
      expect.objectContaining({
        body: {
          mask_status: 'needs_review',
          expected_updated_at: 'v1',
          add_frame: {
            comment: 'Сместить грань',
            bbox_norm: [0.1, 0.1, 0.5, 0.5],
            snapshot_id: 'published',
            edge_ids: ['1:10:0:0', '1:10:0:1', '1:10:0:2', '1:10:0:3'],
          },
        },
      }),
    ),
  );
  await waitFor(() => expect(result.current.side?.review?.frameIssue?.recheck).toBeDefined());
  expect(result.current.sourceSnap).toBeUndefined();
  expect(result.current.paintData?.masks.elements[0]?.polygons_pt).toEqual([[original]]);
  act(() => result.current.side?.review?.saveFrame('Сместить грань'));
  act(() => result.current.side?.review?.frameIssue?.recheck?.());
  expect(api.update).toHaveBeenCalledOnce();
  api.update.mockResolvedValueOnce({
    data: { ...sheet, revision_id: 'r', mask_status: 'needs_review', updated_at: 'v3' },
  });
  const save = result.current.side?.review?.saveFrame;
  act(() => {
    save?.('Сместить грань');
    save?.('Сместить грань');
  });
  await waitFor(() => expect(result.current.side?.review?.draft).toBeNull());
  expect(api.update).toHaveBeenCalledTimes(2);
  expect(api.update).toHaveBeenLastCalledWith(
    expect.objectContaining({
      body: {
        mask_status: 'needs_review',
        expected_updated_at: 'v2',
        add_frame: {
          comment: 'Сместить грань',
          bbox_norm: [0.1, 0.1, 0.5, 0.5],
          snapshot_id: 'new',
        },
      },
    }),
  );
});

it('показывает слои, ждёт решения сервера и переходит к следующей готовой маске тома', async () => {
  const client = new QueryClient();
  const onOpenPage = vi.fn();
  const sheet = {
    id: 's',
    revision_id: 'r',
    page_index: 1,
    mask_status: 'ready',
    updated_at: 'v1',
    has_masks: true,
    counts: { slab: 1 },
    qa_notes: ['Проверить масштаб'],
  };
  api.sheets.mockResolvedValue({
    data: {
      revision_id: 'r',
      latest_job: { stage_mode: 'auto_masks', job_id: 'j', status: 'succeeded' },
      sheets: [
        sheet,
        { ...sheet, page_index: 2, mask_status: 'approved' },
        { ...sheet, page_index: 3, has_masks: false },
        {
          ...sheet,
          page_index: 4,
          review_frames: [{ comment: 'Пропущено', bbox_norm: [0.1, 0.1, 0.5, 0.5] }],
        },
        { ...sheet, page_index: 6 },
      ],
    },
  });
  api.masks.mockResolvedValue({
    data: {
      revision_id: 'r',
      page_index: 1,
      elements: [{ id: 'p', element_class: 'slab', polygons_pt: [] }],
    },
  });
  api.update
    .mockReset()
    .mockRejectedValueOnce(new Error('Ошибка сохранения'))
    .mockResolvedValueOnce({ data: { ...sheet, mask_status: 'approved' } });
  function Panel() {
    const { side, paintData } = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId: 'r',
      pageIndex: 0,
      load: true,
      onOpenPage,
      onFit: vi.fn(),
    });
    return side?.review ? (
      <>
        <MaskAcceptance {...side} review={side.review} />
        <output>
          {side.updateError
            ? 'Ошибка'
            : paintData?.visibleLayers.slab
              ? 'Плита видна'
              : 'Плита скрыта'}
        </output>
      </>
    ) : null;
  }
  render(
    <QueryClientProvider client={client}>
      <Panel />
    </QueryClientProvider>,
  );
  const start = await screen.findByText('Начать со сверки осей');
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  expect(screen.getByText('Плита скрыта')).toBeVisible();
  fireEvent.click(screen.getByText(/Сверено/));
  expect(screen.getByText('Плита видна')).toBeVisible();
  fireEvent.click(screen.getByText('Только PDF'));
  expect(screen.getByText(/Сверено/)).toBeDisabled();
  fireEvent.click(screen.getByText('Вернуть обводку'));
  for (let i = 0; i < 3; i++) fireEvent.click(screen.getByText(/Сверено/));
  expect(api.update).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Принять лист → лист 6'));
  await screen.findByText('Ошибка');
  expect(onOpenPage).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Принять лист → лист 6'));
  await waitFor(() => expect(onOpenPage).toHaveBeenCalledWith(5));
  expect(api.update).toHaveBeenLastCalledWith(
    expect.objectContaining({ body: { mask_status: 'approved', expected_updated_at: 'v1' } }),
  );
});

it('возвращает в очередь прежние замечания только после публикации и приближает первую открытую рамку', async () => {
  const client = new QueryClient();
  const onFit = vi.fn();
  const row = {
    revision_id: 'r',
    has_masks: true,
    updated_at: 'v1',
    mask_status: 'needs_review',
    counts: { slab: 1 },
    qa_notes: ['Сверить марки'],
  };
  const pending = {
    snapshot_id: 'old',
    bbox_norm: [0.125, 0.25, 0.375, 0.75],
    comment: 'Сверить проём',
  };
  const report = {
    revision_id: 'r',
    latest_job: { stage_mode: 'auto_masks', job_id: 'failed', status: 'failed' },
    published_job_id: 'old',
    sheets: [
      { ...row, page_index: 1 },
      { ...row, page_index: 2, review_frames: [{ ...pending, snapshot_id: null }] },
      {
        ...row,
        page_index: 3,
        review_frames: [{ ...pending, resolved: true, comment: 'История' }, pending],
      },
    ],
  };
  api.update.mockReset();
  api.sheets.mockResolvedValue({ data: report });
  api.masks.mockImplementation(
    ({ path }: { path: { page_index: number; revision_id: string } }) => ({
      data: { ...path, elements: [{ id: 'p', element_class: 'slab', polygons_pt: [] }] },
    }),
  );
  function Panel({ pageIndex }: { pageIndex: number }) {
    const { side } = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId: 'r',
      pageIndex,
      load: true,
      onOpenPage: vi.fn(),
      onFit,
    });
    return side?.review ? (
      <>
        <output>{side.review.next ?? 'Конец'}</output>
        <MaskAcceptance {...side} review={side.review} />
      </>
    ) : null;
  }
  const page = (index: number) => (
    <QueryClientProvider client={client}>
      <Panel pageIndex={index} />
    </QueryClientProvider>
  );
  const { rerender } = render(page(0));
  await screen.findByText('Конец');
  act(() => {
    client.setQueryData(cadMonolithSheetsKey('p', 'r'), { ...report, published_job_id: 'new' });
  });
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('3'));
  rerender(page(2));
  const jump = await screen.findByText('К замечанию №2');
  fireEvent.click(screen.getByText('Диагностика листа · 1'));
  expect(screen.getByText('Сверить марки')).toBeVisible();
  await waitFor(() => expect(jump).toBeEnabled());
  fireEvent.click(jump);
  expect(onFit).toHaveBeenCalledWith({ x: 0.125, y: 0.25, width: 0.25, height: 0.5 });
  expect(screen.getByText('№1 · Закрыт')).toBeVisible();
  expect(screen.getByText('№2 · Сверить заново')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('1');
  expect(api.update).not.toHaveBeenCalled();
});

async function mountReviewPanel() {
  const client = new QueryClient();
  const onOpenPage = vi.fn();
  const sheet = {
    id: 's',
    revision_id: 'r',
    page_index: 2,
    mask_status: 'needs_review',
    updated_at: 'v2',
    has_masks: true,
    counts: { slab: 2 },
    qa_notes: ['Старая запись'],
  };
  const report = {
    revision_id: 'r',
    latest_job: { stage_mode: 'auto_masks', job_id: 'j', status: 'succeeded' },
    sheets: [sheet, { ...sheet, page_index: 5 }],
  };
  const publish = (next: typeof report) => {
    api.sheets.mockResolvedValue({ data: next });
    act(() => {
      client.setQueryData(cadMonolithSheetsKey('p', next.revision_id), next);
    });
  };
  api.sheets.mockResolvedValue({ data: report });
  api.masks
    .mockReset()
    .mockImplementation(({ path }: { path: { revision_id: string; page_index: number } }) => ({
      data: {
        ...path,
        page_size_pt: [100, 100],
        elements: ['p', 'q'].map((id) => ({ id, element_class: 'slab', polygons_pt: [] })),
      },
    }));
  const onFit = vi.fn();
  const camera = new Camera();
  api.update.mockReset();
  function Panel({ revisionId, pageIndex }: { revisionId: string; pageIndex: number }) {
    const { side } = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId,
      pageIndex,
      load: true,
      onOpenPage,
      onFit,
    });
    return side?.review ? (
      <>
        <aside>
          <MaskAcceptance {...side} review={side.review} />
        </aside>
        {side.review.draft && (
          <MaskFramePopover
            key={`${revisionId}:${pageIndex}`}
            camera={camera}
            page={{ width: 100, height: 100 }}
            rect={side.review.draft}
            number={1}
            busy={side.updating}
            error={side.updateError}
            issue={side.review.frameIssue}
            rechecking={side.review.rechecking}
            onSave={side.review.saveFrame}
            onCancel={side.review.cancelFrame}
          />
        )}
        {side.review.drawing && (
          <button onClick={() => side.review?.drawFrame([0.25, 0, 0.5, 0.75])}>Рамка</button>
        )}
        {['p', 'q'].map((id) => (
          <button key={id} onClick={() => side.onFocusMask?.(id)}>
            {id}
          </button>
        ))}
      </>
    ) : null;
  }
  const panel = (revisionId: string, pageIndex: number) => (
    <QueryClientProvider client={client}>
      <Panel revisionId={revisionId} pageIndex={pageIndex} />
    </QueryClientProvider>
  );
  const { rerender } = render(panel('r', 1));
  const navigate = (revision: string, page: number) => rerender(panel(revision, page));
  await waitFor(() => expect(screen.getByText('Начать со сверки осей')).toBeEnabled());
  return { onOpenPage, onFit, report, sheet, publish, navigate };
}

it('обходит открытые рамки по номерам списка, синхронизирует прямой переход и не уводит от черновика', async () => {
  const { report, sheet, publish, onFit, onOpenPage } = await mountReviewPanel();
  const marked = {
    ...sheet,
    review_frames: [
      { comment: 'История', resolved: true, bbox_norm: [0, 0, 0.25, 0.25] },
      { comment: 'Плита', snapshot_id: 'j', bbox_norm: [0.25, 0, 0.5, 0.25] },
      { comment: 'Исправлено', resolved: true, bbox_norm: [0.5, 0, 0.75, 0.25] },
      { comment: 'Проём', snapshot_id: 'old', bbox_norm: [0.75, 0, 1, 0.25] },
      { comment: 'Стена', bbox_norm: [0, 0.5, 0.25, 1] },
    ],
  };
  publish({ ...report, sheets: [marked] });
  const jump = await screen.findByText('К замечанию №2');
  const group = screen.getByRole('group', { name: 'Открытые замечания' });
  expect(group).toHaveTextContent('Открытых замечаний: 3');
  expect(screen.getByText(/На доработке · сверить/)).toBeVisible();
  expect(onFit).not.toHaveBeenCalled();
  fireEvent.click(jump);
  const previous = screen.getByRole('button', { name: 'Предыдущее замечание' });
  const next = screen.getByRole('button', { name: 'Следующее замечание' });
  expect(previous).toBeDisabled();
  expect(group).toHaveTextContent('№2 · 1 из 3 открытых');
  fireEvent.click(next);
  expect(group).toHaveTextContent('№4 · 2 из 3 открытых');
  expect(group).toHaveTextContent('Проём');
  expect(screen.getByRole('button', { current: true })).toHaveTextContent('№4 · Сверить заново');
  expect(onFit).toHaveBeenLastCalledWith({ x: 0.75, y: 0, width: 0.25, height: 0.25 });
  fireEvent.click(previous);
  expect(onFit).toHaveBeenLastCalledWith({ x: 0.25, y: 0, width: 0.25, height: 0.25 });
  fireEvent.click(screen.getByRole('button', { name: /Стена/ }));
  expect(group).toHaveTextContent('№5 · 3 из 3 открытых');
  expect(next).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: /История/ }));
  expect(onFit).toHaveBeenLastCalledWith({ x: 0, y: 0, width: 0.25, height: 0.25 });
  expect(screen.queryByRole('button', { current: true })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /Проём/ }));
  fireEvent.click(screen.getByText('Отметить на PDF'));
  expect(screen.getByRole('button', { name: 'Следующее замечание' })).toBeDisabled();
  fireEvent.click(screen.getByText('Рамка'));
  expect(screen.getByRole('button', { name: 'Предыдущее замечание' })).toBeDisabled();
  expect(screen.getByText('К замечанию №4')).toBeDisabled();
  expect(screen.getByRole('button', { name: /Стена/ })).toBeDisabled();
  expect(onFit).toHaveBeenCalledTimes(6);
  expect(onOpenPage).not.toHaveBeenCalled();
  expect(api.update).not.toHaveBeenCalled();
});

it('повторная сверка: смена листа, версии или публикации сбрасывает выбор без перехода и записи', async () => {
  const { report, sheet, publish, navigate, onFit } = await mountReviewPanel();
  const marked = {
    ...sheet,
    review_frames: [
      { comment: 'Ось', snapshot_id: 'old', bbox_norm: [0, 0, 0.25, 0.25] },
      { comment: 'Вырез', snapshot_id: 'old', bbox_norm: [0, 0.5, 0.25, 1] },
    ],
  };
  const initial = { ...report, sheets: [marked, { ...marked, page_index: 5 }] };
  publish(initial);
  await screen.findByText('Повторная сверка');
  fireEvent.click(screen.getByText('К замечанию №1'));
  fireEvent.click(screen.getByRole('button', { name: 'Следующее замечание' }));
  expect(screen.getByRole('button', { current: true })).toHaveTextContent('Вырез');
  navigate('r', 4);
  expect(screen.queryByRole('button', { current: true })).toBeNull();
  navigate('r', 1);
  expect(screen.queryByRole('button', { current: true })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /Вырез/ }));
  const changed = { ...initial, sheets: [{ ...marked, updated_at: 'v3' }] };
  publish(changed);
  await screen.findByText('Открытых замечаний: 2');
  fireEvent.click(screen.getByRole('button', { name: /Вырез/ }));
  const published = { ...changed, published_job_id: 'next' };
  publish(published);
  await screen.findByText('Открытых замечаний: 2');
  expect(screen.queryByRole('button', { current: true })).toBeNull();
  expect(onFit).toHaveBeenCalledTimes(4);
  expect(api.update).not.toHaveBeenCalled();
});

async function openDraft() {
  const panel = await mountReviewPanel();
  fireEvent.click(await screen.findByText('Отметить на PDF'));
  expect(screen.queryByRole('textbox')).toBeNull();
  fireEvent.keyDown(document, { key: 'Escape' });
  expect(screen.queryByText('Рамка')).toBeNull();
  fireEvent.click(screen.getByText('Отметить на PDF'));
  fireEvent.click(screen.getByText('Рамка'));
  expect(screen.getByRole('textbox')).toHaveFocus();
  expect(screen.getByRole('dialog')).toContainElement(screen.getByRole('textbox'));
  expect(screen.getByRole('complementary')).not.toContainElement(screen.getByRole('textbox'));
  expect(screen.getByText('Сохранить')).toBeDisabled();
  expect(screen.getByText('Начать со сверки осей')).toBeDisabled();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Отверстие у оси А' } });
  return panel;
}

it('после рамки фокусирует поле, сохраняет исходную область при смене контура и повторяет запись после ошибки', async () => {
  const { onOpenPage, onFit, report, sheet } = await openDraft();
  const saved = {
    ...sheet,
    updated_at: 'v3',
    review_frames: [{ comment: 'Отверстие у оси А', bbox_norm: [0.25, 0, 0.5, 0.75] }],
  };
  api.update.mockRejectedValueOnce(new Error('Ошибка сети')).mockImplementationOnce(() => {
    api.sheets.mockResolvedValue({
      data: { ...report, sheets: [saved, { ...sheet, page_index: 5 }] },
    });
    return { data: saved };
  });
  fireEvent.click(screen.getByText('q'));
  fireEvent.click(screen.getByText('Сохранить'));
  await screen.findByRole('alert');
  expect(screen.getByRole('textbox')).toHaveValue('Отверстие у оси А');
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter', ctrlKey: true });
  await waitFor(() =>
    expect(api.update).toHaveBeenCalledWith(
      expect.objectContaining({
        body: {
          mask_status: 'needs_review',
          expected_updated_at: 'v2',
          add_frame: {
            comment: 'Отверстие у оси А',
            bbox_norm: [0.25, 0, 0.5, 0.75],
            snapshot_id: 'j',
          },
        },
      }),
    ),
  );
  expect(onOpenPage).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByText('Отверстие у оси А'));
  expect(screen.getByRole('complementary')).toHaveTextContent('Комментарии на листе · 1');
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(onFit).toHaveBeenCalledWith({ x: 0.25, y: 0, width: 0.25, height: 0.75 });
  expect(screen.queryByRole('textbox')).toBeNull();
  fireEvent.click(screen.getByText('Следующий лист → 5'));
  expect(onOpenPage).toHaveBeenCalledWith(4);
});

it('требует новой сверки после каждой смены версии листа и публикации, даже без смены даты', async () => {
  const { publish, report, sheet, onFit } = await openDraft();
  const changed = { ...report, sheets: [{ ...sheet, updated_at: 'v3' }] };
  publish(changed);
  const recheck = await screen.findByText('Перепроверить на PDF');
  expect(screen.getByRole('textbox')).toHaveValue('Отверстие у оси А');
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter', ctrlKey: true });
  fireEvent.click(recheck);
  expect(onFit).toHaveBeenCalledWith({ x: 0.25, y: 0, width: 0.25, height: 0.75 });
  expect(screen.getByText('Сохранить после сверки')).toBeEnabled();
  publish({ ...changed, latest_job: { ...report.latest_job, job_id: 'next' } });
  fireEvent.click(await screen.findByText('Перепроверить на PDF'));
  expect(api.update).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toHaveValue('Отверстие у оси А');
  api.update.mockResolvedValueOnce({ data: { ...sheet, updated_at: 'v4' } });
  fireEvent.click(screen.getByText('Сохранить после сверки'));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(api.update).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({
      body: {
        mask_status: 'needs_review',
        expected_updated_at: 'v3',
        add_frame: {
          comment: 'Отверстие у оси А',
          bbox_norm: [0.25, 0, 0.5, 0.75],
          snapshot_id: 'next',
        },
      },
    }),
  );
});

it('после 409 и сбоя чтения не разрешает повтор из кеша, обновление не отправляет текст', async () => {
  const { sheet, report } = await openDraft();
  api.update.mockRejectedValueOnce({ status: 409 });
  api.sheets.mockRejectedValueOnce(new Error('Нет связи'));
  fireEvent.click(screen.getByText('Сохранить'));
  const retry = await screen.findByText('Обновить лист');
  expect(screen.getByRole('textbox')).toHaveValue('Отверстие у оси А');
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter', ctrlKey: true });
  api.sheets.mockResolvedValue({ data: { ...report, sheets: [{ ...sheet, updated_at: 'v5' }] } });
  fireEvent.click(retry);
  fireEvent.click(await screen.findByText('Перепроверить на PDF'));
  expect(screen.getByRole('textbox')).toHaveValue('Отверстие у оси А');
  expect(api.update).toHaveBeenCalledOnce();
});

it('при исчезновении маски, строки и принятии листа можно забрать текст или отменить', async () => {
  const { publish, report, sheet } = await openDraft();
  publish({
    ...report,
    sheets: [
      { ...sheet, has_masks: false },
      { ...sheet, page_index: 5 },
    ],
  });
  await screen.findByText('Обновить лист');
  expect(screen.getByRole('textbox')).toHaveValue('Отверстие у оси А');
  publish({ ...report, sheets: [] });
  await screen.findByText('Принято в томе: 0 из 0');
  expect(screen.getByRole('textbox')).toBeEnabled();
  publish({ ...report, sheets: [{ ...sheet, mask_status: 'approved', updated_at: 'v4' }] });
  expect(await screen.findByText('Вернуть на проверку')).toBeDisabled();
  expect(screen.getByRole('alert')).toHaveTextContent('Лист уже принят');
  expect(screen.getByRole('textbox')).toHaveValue('Отверстие у оси А');
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter', ctrlKey: true });
  fireEvent.click(screen.getByText('Отмена'));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(api.update).not.toHaveBeenCalled();
});

function delayUpdate(reply: () => unknown) {
  let release: () => void;
  const pending = new Promise<void>((resolve) => {
    release = resolve;
  });
  api.update.mockReturnValueOnce(pending.then(reply));
  return () => release();
}

it('успешная запись, пришедшая после перепубликации, не оставляет дубль для отправки', async () => {
  const { publish, report, sheet, onOpenPage } = await openDraft();
  const complete = delayUpdate(() => ({ data: { ...sheet, updated_at: 'v3' } }));
  fireEvent.click(screen.getByText('Сохранить'));
  await screen.findByText('Сохраняем…');
  publish({ ...report, latest_job: { ...report.latest_job, job_id: 'second' } });
  await waitFor(() => expect(api.masks).toHaveBeenCalledTimes(2));
  expect(screen.getByRole('textbox')).toHaveValue('Отверстие у оси А');
  complete();
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(api.update).toHaveBeenCalledOnce();
  expect(onOpenPage).not.toHaveBeenCalled();
});

it.each([
  ['r', 4],
  ['other', 1],
] as const)('поздний 409 не переносит ввод и ошибку на %s, страницу %i', async (revision, page) => {
  const { navigate, publish, report, sheet } = await openDraft();
  const complete = delayUpdate(() => Promise.reject({ status: 409 }));
  fireEvent.click(screen.getByText('Сохранить'));
  await screen.findByText('Сохраняем…');
  if (revision !== 'r') {
    publish({ ...report, revision_id: revision, sheets: [{ ...sheet, revision_id: revision }] });
  }
  navigate(revision, page);
  expect(screen.queryByRole('dialog')).toBeNull();
  complete();
  await waitFor(() => expect(screen.getByText('Начать со сверки осей')).toBeEnabled());
  fireEvent.click(screen.getByText('Отметить на PDF'));
  fireEvent.click(screen.getByText('Рамка'));
  expect(screen.getByRole('textbox')).toHaveValue('');
  expect(screen.queryByRole('alert')).toBeNull();
  navigate('r', 1);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(api.update).toHaveBeenCalledOnce();
});

it('учитывает depth_groups в счётчике слоя depth_label', async () => {
  const client = new QueryClient();
  const sheet = {
    id: 's',
    revision_id: 'r',
    page_index: 1,
    mask_status: 'ready',
    updated_at: 'v1',
    has_masks: true,
    counts: { slab: 1 },
    qa_notes: [],
  };
  api.sheets.mockResolvedValue({
    data: {
      revision_id: 'r',
      latest_job: { stage_mode: 'auto_masks', job_id: 'j', status: 'succeeded' },
      sheets: [sheet],
    },
  });
  api.masks.mockResolvedValue({
    data: {
      revision_id: 'r',
      page_index: 1,
      elements: [{ id: 'p', element_class: 'slab', polygons_pt: [] }],
      depth_groups: [
        { bounds_pt: [10, 10, 20, 20], thickness_mm: 200, owners: ['slab'], rows: [], nearby: [] },
        { bounds_pt: [30, 10, 40, 20], thickness_mm: 250, owners: ['slab'], rows: [], nearby: [] },
      ],
      depth_conflict: true,
    },
  });
  function Probe() {
    const { side } = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId: 'r',
      pageIndex: 0,
      load: true,
      onOpenPage: vi.fn(),
      onFit: vi.fn(),
    });
    return side ? <output data-testid="depth-count">{side.layerCounts.depth_label}</output> : null;
  }
  render(
    <QueryClientProvider client={client}>
      <Probe />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(screen.getByTestId('depth-count')).toHaveTextContent('2'));
});
