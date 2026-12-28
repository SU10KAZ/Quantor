import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { expect, it, vi } from 'vitest';

import { cadMonolithSheetsKey } from '@/lib/cad/monolith-queries';
import { MONOLITH_LAYERS } from '@/lib/cad/monolith-painter';
import { Camera } from '@/lib/viewer/camera';

import { DecisionBar } from '../sheet-frame/decision-fixture';
import { CadMonolithLayers, CadMonolithPanel } from './CadMonolithPanel';
import { MaskAcceptance } from './MaskAcceptance';
import { MaskFramePopover } from './MaskFramePopover';
import type { IWorkspaceCadMonolith } from './types';
import { useSheetApproval, type SheetApprovalTarget } from './useSheetApproval';
import { useWorkspaceCadMonolith } from './useWorkspaceCadMonolith';

const api = vi.hoisted(() => ({
  volumes: vi.fn(),
  sheets: vi.fn(),
  masks: vi.fn(),
  update: vi.fn(),
}));
vi.mock('@quantor/api-client', () => ({
  readCadFrameReview: async () => ({ data: { status: 'idle', entries: [], holds: [] } }),
  readCadMonolithSheets: api.sheets,
  readCadMonolithSheetMasks: api.masks,
  updateCadMonolithSheet: api.update,
  createCadMonolithJob: vi.fn(),
  listCadMonolithVolumes: api.volumes,
}));

/** Решение по листу КР над чертежом - так же, как его собирает страница. */
const useApproval = (
  state: ReturnType<typeof useWorkspaceCadMonolith>,
  onOpen: (target: SheetApprovalTarget) => void,
) =>
  useSheetApproval({
    sheets: [],
    masks: state.sheetsByPageIndex,
    mask: state.side,
    volumeRunning: state.jobActive,
    publication: state.publication,
    params: null,
    onOpen,
    onOpenRemarks: vi.fn(),
  });

it('необработанный том КР отличает от прочих документов по реестру томов', async () => {
  api.sheets.mockResolvedValue({ data: { revision_id: 'r', sheets: [], latest_job: null } });
  const open = () => {
    const client = new QueryClient();
    return renderHook(
      () =>
        useWorkspaceCadMonolith({
          projectId: 'pr',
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
    ).result;
  };
  api.volumes.mockResolvedValue({ data: [{ revision_id: 'r', suggested: true }] });
  const kr = open();
  await waitFor(() => expect(kr.current.volume).toEqual({ projectId: 'pr', revisionId: 'r' }));
  expect(kr.current.side).toBeNull();
  api.volumes.mockClear();
  api.volumes.mockResolvedValue({ data: [{ revision_id: 'r', suggested: false }] });
  const other = open();
  await waitFor(() => expect(api.volumes).toHaveBeenCalled());
  expect(other.current.volume).toBeNull();
});

it('сравнивает локальную кромку только в исходной рамке и снимает вариант при смене листа или вводе', async () => {
  const client = new QueryClient();
  const onFit = vi.fn();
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
  const frame = { comment: 'Край', snapshot_id: 'p', bbox_norm: [0.2, 0.05, 0.4, 0.15] };
  const sheet = {
    id: 's',
    revision_id: 'r',
    page_index: 2,
    mask_status: 'needs_review',
    has_masks: true,
    updated_at: 'v1',
    qa_notes: [],
    counts: { slab: 1 },
    review_frames: [frame, { ...frame, comment: 'Другой' }],
  };
  const report = {
    revision_id: 'r',
    sheets: [sheet],
    published_job_id: 'p',
    latest_job: { stage_mode: 'auto_masks', job_id: 'p', status: 'succeeded' },
  };
  const pdf = 'a'.repeat(64);
  const proposal = {
    schema: 'review.geometry.v1',
    check: 'geometry-verified',
    source: 'Проверка',
    pdf,
    publication: 'p',
    revision: 'r',
    updatedAt: 'v1',
    page: 2,
    size: [100, 100],
    rotation: 0,
    index: 0,
    frame: frame.bbox_norm,
    maskId: 'm',
    kind: 'slab',
    original,
    variant,
  };
  const text = async () => JSON.stringify([{ review_only: true, accepted: false, proposal }]);
  const file = Object.assign(new File(['x'], 'test.json'), { text });
  api.sheets.mockResolvedValue({ data: report });
  api.masks.mockResolvedValue({
    data: {
      revision_id: 'r',
      page_index: 2,
      rotation: 0,
      page_size_pt: [100, 100],
      elements: [{ id: 'm', element_class: 'slab', polygons_pt: [original] }],
    },
  });
  api.update.mockReset();
  const { result } = renderHook(
    () =>
      useWorkspaceCadMonolith({
        projectId: 'pr',
        revisionId: 'r',
        pageIndex: 1,
        load: true,
        sourceSha: pdf,
        onOpenPage: vi.fn(),
        onFit,
      }),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
  const review = () => result.current.side?.review;
  const trial = () => result.current.paintData?.frameTrial;
  await waitFor(() => expect(result.current.side?.masks?.elements).toHaveLength(1));
  act(() => review()?.locateFrame(0));
  expect(review()?.comparison?.message).toContain('Нет предложения');
  let release: ((value: string) => void) | undefined;
  const delayed = Object.assign(new File(['x'], 'late.json'), {
    text: () =>
      new Promise<string>((resolve) => {
        release = resolve;
      }),
  });
  act(() => review()?.comparison?.open(delayed));
  act(() => review()?.locateFrame(1));
  await act(async () => {
    release?.(await text());
  });
  act(() => review()?.locateFrame(0));
  expect(trial()).toBeUndefined();
  await act(async () => review()?.comparison?.open(file));
  expect(trial()?.mode).toBe('before');
  onFit.mockClear();
  for (const mode of ['after', 'overlay', 'before'] as const) {
    act(() => review()?.comparison?.show(mode));
    expect(trial()?.mode).toBe(mode);
    expect(trial()?.candidate.polygons_pt).toEqual([variant]);
    expect(result.current.paintData?.masks.elements[0]?.polygons_pt).toEqual([original]);
    expect(result.current.sourceSnap).toBeUndefined();
    act(() => result.current.side?.onSetStatus('approved'));
  }
  expect(onFit).not.toHaveBeenCalled();
  act(() => review()?.locateFrame(1));
  expect(trial()).toBeUndefined();
  act(() => review()?.locateFrame(0));
  act(() => review()?.comparison?.show('overlay'));
  act(() => review()?.startFrame());
  expect(trial()).toBeUndefined();
  act(() => review()?.cancelFrame());
  expect(trial()?.mode).toBe('before');
  act(() =>
    client.setQueryData(cadMonolithSheetsKey('pr', 'r'), {
      ...report,
      sheets: [{ ...sheet, updated_at: 'v2' }],
    }),
  );
  await waitFor(() => expect(trial()).toBeUndefined());
  expect(api.update).not.toHaveBeenCalled();
});

it('примерка не заменяет маску, отключает приёмку и связывает замечание с опубликованным срезом', async () => {
  const client = new QueryClient();
  const onFit = vi.fn();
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
        onFit,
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
  const toggle = result.current.side?.onSourcePreview;
  expect(result.current.paintData?.original).toBe(result.current.side?.masks?.elements[0]);
  expect(result.current.paintData?.masks.elements[0]?.polygons_pt).toEqual([[source]]);
  expect(result.current.side?.masks?.elements[0]?.polygons_pt).toEqual([[original]]);
  expect(result.current.sourceSnap?.points[0]).toEqual([0.2, 0.1]);
  expect(result.current.sourceSnap?.selected).toEqual({ snapshot_id: 'published', mask_id: 'm' });
  act(() => result.current.side?.onSetStatus('approved'));
  expect(api.update).not.toHaveBeenCalled();
  act(() => result.current.side?.review?.startFrame());
  act(() => result.current.side?.review?.drawFrame([0.1, 0.1, 0.5, 0.5]));
  act(() => {
    toggle?.(false);
    result.current.side?.onFocusMask?.('');
    result.current.side?.onFitMask?.('');
    result.current.side?.onToggleLayer('review');
    result.current.side?.onVisibleChange(false);
  });
  expect(result.current.side?.sourcePreview).toBe(true);
  expect(result.current.side?.focusId).toBe('m');
  expect(onFit).not.toHaveBeenCalled();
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
  act(() => toggle?.(true));
  expect(result.current.paintData?.original).toBeUndefined();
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

it('сравнивает на одном листе, сохраняет выбор при возврате и защищает черновик при перепубликации', async () => {
  const client = new QueryClient();
  const onFit = vi.fn();
  const camera = new Camera();
  const report = {
    revision_id: 'r',
    latest_job: { stage_mode: 'auto_masks', job_id: 'j', status: 'succeeded', page_indexes: null },
    published_job_id: 'j',
    sheets: [
      {
        id: 's',
        revision_id: 'r',
        page_index: 1,
        updated_at: 'v1',
        mask_status: 'ready',
        has_masks: true,
        counts: { slab: 2 },
        qa_notes: [],
      },
    ],
  };
  const original = [
    [20, 10],
    [50, 10],
    [50, 30],
    [20, 30],
  ];
  const proof = {
    schema: 'cad_monolith.primitive_review.v1',
    ambiguous: 0,
    edge_match: true,
    source_ring_pt: [
      [10, 10],
      [50, 10],
      [50, 30],
      [10, 30],
    ],
    edge_count: 4,
    edges: original.map((_, side) => ({ side, primitive: `1:10:0:${side}` })),
  };
  api.sheets.mockResolvedValue({ data: report });
  api.masks.mockResolvedValue({
    data: {
      revision_id: 'r',
      page_index: 1,
      page_size_pt: [100, 100],
      rotation: 0,
      elements: ['a', 'b'].map((id) => ({
        id,
        element_class: 'slab',
        polygons_pt: [[original]],
        details: { primitive_review: { ...proof, ambiguous: id === 'a' ? 0 : 1 } },
      })),
    },
  });
  api.update.mockReset();
  function Panel() {
    const { side, paintData, sourceSnap } = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId: 'r',
      pageIndex: 0,
      load: true,
      onOpenPage: vi.fn(),
      onFit,
    });
    const review = side?.review;
    return side && review ? (
      <>
        <CadMonolithPanel {...side} />
        <CadMonolithLayers {...side} />
        <output data-testid="canvas">
          {JSON.stringify([
            paintData?.original?.id,
            paintData?.masks.elements[0]?.polygons_pt,
            sourceSnap?.selected,
          ])}
        </output>
        {review.drawing && (
          <button onClick={() => review.drawFrame([0.1, 0.1, 0.5, 0.5])}>Рамка</button>
        )}
        {review.draft && (
          <MaskFramePopover
            camera={camera}
            page={{ width: 100, height: 100 }}
            rect={review.draft}
            number={1}
            busy={side.updating}
            error={side.updateError}
            issue={review.frameIssue}
            onSave={review.saveFrame}
            onCancel={review.cancelFrame}
          />
        )}
      </>
    ) : null;
  }
  render(
    <QueryClientProvider client={client}>
      <Panel />
    </QueryClientProvider>,
  );
  const selection = await screen.findByLabelText('Выделить один контур');
  fireEvent.change(selection, { target: { value: 'a' } });
  const toggle = screen.getByLabelText('Примерить контур по рёбрам PDF');
  const before = screen.getByTestId('canvas').textContent;
  fireEvent.click(toggle);
  expect(screen.getByText('Исходный контур · пунктир')).toBeVisible();
  expect(screen.getByText('По рёбрам PDF · сплошная')).toBeVisible();
  expect(screen.getByTestId('canvas').textContent).toBe(
    JSON.stringify(['a', [[proof.source_ring_pt]], { snapshot_id: 'j', mask_id: 'a' }]),
  );
  fireEvent.click(screen.getByText('К контуру'));
  expect(onFit).toHaveBeenLastCalledWith({
    x: 0.1 - 0.16,
    y: 0.1 - 0.16,
    width: 0.4 + 0.32,
    height: 0.3 - 0.1 + 0.32,
  });
  fireEvent.click(screen.getByText('Вернуть исходный контур'));
  expect(selection).toHaveValue('a');
  expect(toggle).not.toBeChecked();
  expect(screen.getByTestId('canvas').textContent).toBe(before);
  expect(onFit).toHaveBeenCalledTimes(2);
  fireEvent.click(toggle);
  fireEvent.click(screen.getByLabelText('Следующий контур'));
  expect(selection).toHaveValue('b');
  expect(screen.queryByLabelText('Примерить контур по рёбрам PDF')).toBeNull();
  fireEvent.click(screen.getByLabelText('Предыдущий контур'));
  expect(screen.getByTestId('canvas').textContent).toBe(before);
  fireEvent.click(screen.getByLabelText('Примерить контур по рёбрам PDF'));
  fireEvent.click(screen.getByText('Отметить на PDF'));
  expect(screen.getByText('Вернуть исходный контур')).toBeDisabled();
  fireEvent.click(screen.getByText('Рамка'));
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Проверить грань' } });
  expect(screen.getByLabelText('Примерить контур по рёбрам PDF')).toBeDisabled();
  expect(screen.getByLabelText('Следующий контур')).toBeDisabled();
  expect(screen.getByLabelText('Контуры')).toBeDisabled();
  for (const button of screen.getAllByText('Весь лист')) expect(button).toBeDisabled();
  act(() => {
    client.setQueryData(cadMonolithSheetsKey('p', 'r'), { ...report, published_job_id: 'new' });
  });
  await screen.findByText('Перепроверить на PDF');
  expect(screen.getByRole('textbox')).toHaveValue('Проверить грань');
  expect(screen.queryByText('Вернуть исходный контур')).toBeNull();
  expect(screen.getByTestId('canvas').textContent).toBe(before);
  expect(api.update).not.toHaveBeenCalled();
  camera.dispose();
});

it('показывает слои, ждёт решения сервера и переходит к следующему непроверенному листу тома', async () => {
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
    const state = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId: 'r',
      pageIndex: 0,
      load: true,
      onOpenPage: vi.fn(),
      onFit: vi.fn(),
    });
    const { side, paintData } = state;
    const approval = useApproval(state, (target) => onOpenPage(target.pageIndex));
    return side?.review ? (
      <>
        {approval && <DecisionBar approval={approval} mask={side} />}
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
  fireEvent.click(screen.getByText('Вернуть контуры'));
  expect(screen.queryByText('Принять и дальше')).toBeNull();
  for (let i = 0; i < 3; i++) fireEvent.click(screen.getByText(/Сверено/));
  expect(api.update).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Принять и дальше'));
  await screen.findByText('Ошибка');
  expect(onOpenPage).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Принять и дальше'));
  await waitFor(() => expect(onOpenPage).toHaveBeenCalledWith(5));
  expect(api.update).toHaveBeenLastCalledWith(
    expect.objectContaining({ body: { mask_status: 'approved', expected_updated_at: 'v1' } }),
  );
});

it('прежние замечания выходят вперёд листов на доработке только после публикации и приближает первую открытую рамку', async () => {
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
    const state = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId: 'r',
      pageIndex,
      load: true,
      onOpenPage: vi.fn(),
      onFit,
    });
    const { side } = state;
    const approval = useApproval(state, vi.fn());
    return side?.review ? (
      <>
        <output>{approval?.nextLabel ?? 'Конец'}</output>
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
  // Оба листа с замечаниями ждут новых контуров: очередь идёт по порядку страниц.
  await screen.findByText('лист 2');
  act(() => {
    client.setQueryData(cadMonolithSheetsKey('p', 'r'), { ...report, published_job_id: 'new' });
  });
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('лист 3'));
  rerender(page(2));
  const jump = await screen.findByText('К замечанию №2');
  fireEvent.click(screen.getByText('Диагностика листа · 1'));
  expect(screen.getByText('Сверить марки')).toBeVisible();
  await waitFor(() => expect(jump).toBeEnabled());
  fireEvent.click(jump);
  expect(onFit).toHaveBeenCalledWith({ x: 0.125, y: 0.25, width: 0.25, height: 0.5 });
  expect(screen.getByText('№1 · Закрыт')).toBeVisible();
  expect(screen.getByText('№2 · Сверить заново')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('лист 1');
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
    const state = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId,
      pageIndex,
      load: true,
      onOpenPage,
      onFit,
    });
    const { side } = state;
    const approval = useApproval(state, (target) => onOpenPage(target.pageIndex));
    return side?.review ? (
      <>
        {approval && <DecisionBar approval={approval} mask={side} />}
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

it.each([false, true])(
  'возвращает от рамки к листу перед приёмкой (закрыта: %s)',
  async (resolved) => {
    const { report, sheet, publish, onFit } = await mountReviewPanel();
    const marked = {
      ...sheet,
      review_frames: [{ comment: 'Уточнить край', resolved, bbox_norm: [0, 0, 0.25, 0.25] }],
    };
    publish({ ...report, sheets: [marked] });
    const jump = await screen.findByRole('button', { name: /Уточнить край/ });
    fireEvent.click(jump);
    fireEvent.click(screen.getByText('Начать со сверки осей'));
    expect(onFit).toHaveBeenLastCalledWith(null);
    for (let i = 0; i < 4; i++) fireEvent.click(screen.getByText('Сверено · далее →'));
    expect(screen.getByText('Принять лист')).toBeEnabled();
    fireEvent.click(jump);
    expect(onFit).toHaveBeenLastCalledWith({ x: 0, y: 0, width: 0.25, height: 0.25 });
    expect(screen.getByText('Принять лист')).toBeDisabled();
    expect(screen.getByRole('note')).toHaveTextContent('вернитесь к листу целиком');
    fireEvent.click(screen.getByText('Вернуться к листу целиком'));
    expect(onFit).toHaveBeenLastCalledWith(null);
    expect(screen.getByText('Принять лист')).toBeEnabled();
    expect(screen.queryByRole('button', { current: true })).toBeNull();
    expect(api.update).not.toHaveBeenCalled();
  },
);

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
  fireEvent.click(screen.getByText('Следующий лист'));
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

it('приближает марку со всеми отметками и номерами без повторного поворота или смены статуса', async () => {
  const client = new QueryClient();
  const onFit = vi.fn();
  const onOpenPlan = vi.fn();
  api.update.mockClear();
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
      latest_job: {
        stage_mode: 'auto_masks',
        job_id: 'j',
        status: 'succeeded',
        page_indexes: null,
      },
      sheets: [sheet],
    },
  });
  api.masks.mockResolvedValue({
    data: {
      revision_id: 'r',
      page_index: 1,
      page_size_pt: [200, 100],
      rotation: 90,
      elements: [{ id: 'p', element_class: 'slab', polygons_pt: [] }],
      depth_groups: [
        { bounds_pt: [10, 10, 20, 20], thickness_mm: 200, owners: [], rows: [], nearby: [] },
        {
          bounds_pt: [75, 65, 100, 75],
          thickness_mm: 250,
          owners: ['s1', 's2'],
          rows: [
            { top_mm: 0, bounds_pt: [70, 40, 100, 50], labels: [[1, [25, 40, 65, 50]]] },
            {
              top_mm: 3300,
              bounds_pt: [70, 25, 100, 35],
              labels: [
                [2, [50, 25, 65, 35]],
                [3, [52, 25, 66, 35]],
              ],
            },
          ],
          nearby: [
            { top_mm: 0, bounds_pt: [70, 40, 100, 50] },
            { top_mm: -120, bounds_pt: [100, 50, 150, 60] },
          ],
        },
      ],
      depth_conflict: true,
    },
  });
  function Probe() {
    const { side, paintData } = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId: 'r',
      pageIndex: 0,
      load: true,
      onOpenPage: vi.fn(),
      onOpenPlan,
      onFit,
    });
    return side ? (
      <>
        <output data-testid="depth-count">{side.layerCounts.depth_label}</output>
        <output data-testid="marks">{String(paintData?.visibleLayers.depth_label)}</output>
        <CadMonolithPanel {...side} />
      </>
    ) : null;
  }
  render(
    <QueryClientProvider client={client}>
      <Probe />
    </QueryClientProvider>,
  );
  await waitFor(() => expect(screen.getByTestId('depth-count')).toHaveTextContent('2'));
  expect(screen.getByTestId('marks')).toHaveTextContent('false');
  fireEvent.click(screen.getByText('Толщина и отметки (2) · есть расхождения'));
  expect(screen.getByRole('button', { name: /№1 · 200 мм/ })).toHaveTextContent(
    'контур не определён',
  );
  expect(screen.getByText('Отметка не найдена')).toBeVisible();
  const second = screen.getByRole('button', { name: /№2 · 250 мм/ });
  expect(second).toHaveTextContent('несколько контуров: s1, s2');
  expect(second).toHaveTextContent('Этаж 1 · 0.000');
  expect(second).toHaveTextContent('Номера рядом: 2, 3 · +3.300');
  expect(screen.getByText('Рядом без привязки: -0.120')).toBeVisible();
  fireEvent.click(second);
  expect(onFit).toHaveBeenCalledWith({ x: 0.125, y: 0.25, width: 0.625, height: 0.5 });
  expect(onOpenPlan).toHaveBeenCalledOnce();
  expect(screen.getByTestId('marks')).toHaveTextContent('true');
  fireEvent.click(screen.getByText('Начать со сверки осей'));
  expect(onFit).toHaveBeenLastCalledWith(null);
  expect(screen.queryByText(/Толщина и отметки/)).toBeNull();
  fireEvent.click(screen.getByText('Сверено · далее →'));
  expect(screen.getByText(/Толщина и отметки/)).toBeVisible();
  fireEvent.click(screen.getByText('Отметить на PDF'));
  expect(screen.queryByText(/Толщина и отметки/)).toBeNull();
  expect(screen.getByText('Показать контур')).toBeDisabled();
  expect(screen.queryByRole('link', { name: /Все листы тома/ })).toBeNull();
  fireEvent.click(screen.getByText('Отмена · Esc'));
  expect(screen.getByText('Показать контур')).toBeEnabled();
  expect(screen.getByRole('link', { name: /Все листы тома/ })).toBeVisible();
  expect(api.update).not.toHaveBeenCalled();
});

/** Кнопки, после которых сервер меняет лист: без права правки их быть не должно. «Принять» - над чертежом. */
const WRITE =
  /^(Отметить на PDF|Принять .+|Вернуть на проверку|На проверку|Доработать \(ИИ\)|Пересчитать|Построить контуры по замечаниям)$/;
const writeButtons = () =>
  screen
    .queryAllByRole('button')
    .map((button) => button.textContent ?? '')
    .filter((text) => WRITE.test(text));

const flags = <T,>(value: T) =>
  Object.fromEntries(MONOLITH_LAYERS.map(({ key }) => [key, value])) as Record<
    (typeof MONOLITH_LAYERS)[number]['key'],
    T
  >;

const rightsPanel = (
  status: string,
  step: number | null | 'без обхода',
): IWorkspaceCadMonolith => ({
  sheet: {
    id: 's',
    revision_id: 'r',
    page_index: 1,
    title: null,
    sheet_kind: 'horizontal',
    elevation_m: null,
    building_keys: [],
    extraction_mode: 'vector',
    mask_status: status,
    has_masks: true,
    counts: { slab: 1 },
    areas_m2: {},
    qa_notes: [],
    review_frames: [{ comment: 'Край', bbox_norm: [0, 0, 0.5, 0.5] }],
    updated_at: 'v1',
  },
  visible: true,
  onVisibleChange: vi.fn(),
  layers: flags(true),
  onToggleLayer: vi.fn(),
  layerCounts: flags(1),
  masks: {
    revision_id: 'r',
    page_index: 1,
    elements: [{ id: 'p', element_class: 'slab', polygons_pt: [] }],
  } as unknown as IWorkspaceCadMonolith['masks'],
  masksLoading: false,
  masksError: null,
  updating: false,
  updateError: null,
  onSetStatus: vi.fn(),
  onRefineWithAi: vi.fn(),
  onRecomputeSheet: vi.fn(),
  review:
    step === 'без обхода'
      ? undefined
      : {
          href: '/review',
          accepted: 0,
          total: 1,
          step,
          show: vi.fn(),
          accept: vi.fn(),
          drawing: false,
          draft: null,
          startFrame: vi.fn(),
          cancelFrame: vi.fn(),
          drawFrame: vi.fn(),
          saveFrame: vi.fn(),
          selectedFrame: 0,
          comparison: {
            mode: 'before',
            pending: false,
            local: false,
            stopped: false,
            launch: vi.fn(),
            open: vi.fn(),
            show: vi.fn(),
          },
          locateFrame: vi.fn(),
        },
});

const MARK = ['Отметить на PDF', 'Построить контуры по замечаниям'];
// Задание монолита не снимок: ИИ-доработка и пересчёт есть на листе в любом состоянии.
const RERUN = ['Доработать (ИИ)', 'Пересчитать'];

it.each([
  ['обход не начат', 'needs_review', null, [...MARK, ...RERUN]],
  ['решение по листу', 'needs_review', 4, [...MARK, ...RERUN]],
  ['принятый лист', 'approved', null, ['Вернуть на проверку', ...RERUN]],
  ['без обхода', 'ready', 'без обхода', RERUN],
  ['принятый без обхода', 'approved', 'без обхода', ['Вернуть на проверку', ...RERUN]],
] as const)('кнопки записи КР только с правом правки: %s', (_, status, step, expected) => {
  const props = rightsPanel(status, step);
  const { unmount } = render(<CadMonolithPanel {...props} />);
  expect(writeButtons()).toEqual(expected);
  unmount();
  render(<CadMonolithPanel {...props} canEdit={false} />);
  expect(writeButtons()).toEqual([]);
  expect(screen.queryByText('Решение по листу принимает инженер с правом правки.') !== null).toBe(
    step === 4,
  );
});

it('снимает отметки человека с листа без масок и не показывает кнопку, когда их нет', async () => {
  const client = new QueryClient();
  const sheet = {
    id: 's',
    revision_id: 'r',
    page_index: 1,
    mask_status: 'needs_review',
    has_masks: false,
    updated_at: 'v1',
    qa_notes: ['Обработка целого листа', 'Это не план'],
    counts: {},
    review_frames: [],
    marks: ['Это не план'],
  };
  const cleared = { ...sheet, updated_at: 'v2', qa_notes: ['Обработка целого листа'], marks: [] };
  const report = (row: typeof sheet) => ({
    data: {
      revision_id: 'r',
      sheets: [row],
      published_job_id: 'p',
      latest_job: {
        stage_mode: 'auto_masks',
        job_id: 'p',
        status: 'succeeded',
        page_indexes: null,
      },
    },
  });
  api.sheets.mockResolvedValue(report(sheet));
  api.update.mockReset().mockImplementation(async () => {
    api.sheets.mockResolvedValue(report(cleared));
    return { data: cleared };
  });
  function Panel() {
    const { side } = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId: 'r',
      pageIndex: 0,
      load: true,
      onOpenPage: vi.fn(),
      onFit: vi.fn(),
    });
    return side && <CadMonolithPanel {...side} launch={null} />;
  }
  render(
    <QueryClientProvider client={client}>
      <Panel />
    </QueryClientProvider>,
  );
  const group = await screen.findByRole('group', { name: 'Отметки на листе без контуров' });
  expect(group).toHaveTextContent('Это не план');
  expect(group).not.toHaveTextContent('Обработка целого листа');
  fireEvent.click(screen.getByRole('button', { name: 'Снять отметки' }));
  await waitFor(() =>
    expect(api.update).toHaveBeenCalledWith(
      expect.objectContaining({
        path: expect.objectContaining({ page_index: 1 }),
        body: { mask_status: 'needs_review', expected_updated_at: 'v1', clear_marks: true },
      }),
    ),
  );
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Снять отметки' })).toBeNull());
});

it('читатель видит отметки на листе без масок, но не кнопку снятия', () => {
  const props = rightsPanel('needs_review', null);
  const sheet = { ...props.sheet, marks: ['Это не план'] };
  render(<CadMonolithPanel {...props} sheet={sheet} onClearMarks={vi.fn()} canEdit={false} />);
  expect(screen.getByRole('group', { name: 'Отметки на листе без контуров' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Снять отметки' })).toBeNull();
});
