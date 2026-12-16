import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { expect, it, vi } from 'vitest';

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
  api.update.mockResolvedValue({ data: sheet });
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
  await waitFor(() => expect(result.current.sourceSnap).toBeUndefined());
  expect(result.current.paintData?.masks.elements[0]?.polygons_pt).toEqual([[original]]);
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

it('после рамки фокусирует поле, сохраняет исходную область при смене контура и повторяет запись после ошибки', async () => {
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
  api.sheets.mockResolvedValue({
    data: {
      revision_id: 'r',
      latest_job: { stage_mode: 'auto_masks', job_id: 'j', status: 'succeeded' },
      sheets: [sheet, { ...sheet, page_index: 5 }],
    },
  });
  api.masks.mockResolvedValue({
    data: {
      revision_id: 'r',
      page_index: 2,
      page_size_pt: [100, 100],
      elements: ['p', 'q'].map((id) => ({ id, element_class: 'slab', polygons_pt: [] })),
    },
  });
  const onFit = vi.fn();
  const camera = new Camera();
  const saved = {
    ...sheet,
    updated_at: 'v3',
    review_frames: [{ comment: 'Отверстие у оси А', bbox_norm: [0.25, 0, 0.5, 0.75] }],
  };
  api.update
    .mockReset()
    .mockRejectedValueOnce(new Error('Ошибка сети'))
    .mockImplementationOnce(() => {
      api.sheets.mockResolvedValue({
        data: {
          revision_id: 'r',
          latest_job: { stage_mode: 'auto_masks', job_id: 'j', status: 'succeeded' },
          sheets: [saved, { ...sheet, page_index: 5 }],
        },
      });
      return { data: saved };
    });
  function Panel() {
    const { side } = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId: 'r',
      pageIndex: 1,
      load: true,
      onOpenPage,
      onFit,
    });
    return side?.review && side.masks ? (
      <>
        <aside>
          <MaskAcceptance {...side} review={side.review} />
        </aside>
        {side.review.draft && (
          <MaskFramePopover
            camera={camera}
            page={{ width: 100, height: 100 }}
            rect={side.review.draft}
            number={1}
            busy={side.updating}
            error={side.updateError}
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
  render(
    <QueryClientProvider client={client}>
      <Panel />
    </QueryClientProvider>,
  );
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
