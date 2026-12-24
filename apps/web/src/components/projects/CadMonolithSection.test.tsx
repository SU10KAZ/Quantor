import type * as ApiClient from '@quantor/api-client';
import type {
  CadMonolithJobRead,
  CadMonolithRevisionRead,
  CadMonolithSheetMasksRead,
  CadMonolithSheetRead,
} from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  readSheets: vi.fn(),
  readMasks: vi.fn(),
  updateSheet: vi.fn(),
  createJob: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiClient>()),
  readCadMonolithSheets: mocks.readSheets,
  readCadMonolithSheetMasks: mocks.readMasks,
  updateCadMonolithSheet: mocks.updateSheet,
  createCadMonolithJob: mocks.createJob,
}));

vi.mock('@/lib/session', () => ({ useHasPermission: () => true }));

import {
  CadMonolithMaskPreview,
  CadMonolithSection,
  monolithCompactSummary,
  monolithKindLabel,
  monolithModeLabel,
  monolithStatusBadge,
  rotateMaskPoint,
} from './CadMonolithSection';
import { STAIR_CAPTION_COLOR, STAIR_CAPTION_HALO } from '@/lib/cad/stair-captions';

const makeSheet = (overrides: Partial<CadMonolithSheetRead> = {}): CadMonolithSheetRead => ({
  id: 'sheet-1',
  revision_id: 'rev-1',
  page_index: 1,
  sheet_kind: 'horizontal',
  extraction_mode: 'vector_hatch',
  mask_status: 'ready',
  building_keys: ['К1'],
  title: 'Плита перекрытия на отм. +3.600',
  elevation_m: 3.6,
  counts: { slab: 1, slab_hole: 2 },
  areas_m2: { slab: 145.3 },
  has_masks: true,
  qa_notes: [],
  updated_at: '2026-12-01T10:00:00Z',
  ...overrides,
});

const makeJob = (overrides: Partial<CadMonolithJobRead> = {}): CadMonolithJobRead => ({
  job_id: 'job-monolith-1',
  revision_id: 'rev-1',
  status: 'queued',
  attempt: 1,
  page_indexes: null,
  error_code: null,
  error_message: null,
  created_at: '2026-12-01T10:00:00Z',
  finished_at: null,
  ...overrides,
});

const makeRevision = (
  sheets: CadMonolithSheetRead[],
  overrides: Partial<CadMonolithRevisionRead> = {},
): CadMonolithRevisionRead => ({
  revision_id: 'rev-1',
  total_sheets: sheets.length,
  ready_count: sheets.filter((s) => s.mask_status === 'ready').length,
  review_count: sheets.filter((s) => s.mask_status === 'needs_review').length,
  approved_count: sheets.filter((s) => s.mask_status === 'approved').length,
  failed_count: sheets.filter((s) => s.mask_status === 'failed').length,
  latest_job: null,
  current_generator_version: 'cad_monolith.v0.20',
  sheets,
  ...overrides,
});

const makeMasks = (
  overrides: Partial<CadMonolithSheetMasksRead> = {},
): CadMonolithSheetMasksRead => ({
  revision_id: 'rev-1',
  page_index: 1,
  sheet_kind: 'horizontal',
  mask_status: 'ready',
  page_size_pt: [842, 595],
  rotation: 90,
  window_pt: [50, 50, 750, 540],
  elements: [
    {
      id: 'el-slab-1',
      element_class: 'slab',
      area_m2: 145.3,
      polygons_pt: [
        [
          [
            [100, 100],
            [400, 100],
            [400, 300],
            [100, 300],
          ],
        ],
      ],
      details: {},
    },
    {
      id: 'el-col-1',
      element_class: 'column',
      area_m2: 0.36,
      polygons_pt: [
        [
          [
            [150, 150],
            [170, 150],
            [170, 170],
            [150, 170],
          ],
        ],
      ],
      details: {},
    },
  ],
  ...overrides,
});

const renderWithQuery = (node: ReactNode) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
};

describe('секция конструктива КР (CadMonolithSection)', () => {
  beforeEach(() => {
    mocks.readSheets.mockReset();
    mocks.readMasks.mockReset();
    mocks.updateSheet.mockReset();
    mocks.createJob.mockReset();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('при 0 листов или ошибке 404 ничего не рендерит', async () => {
    mocks.readSheets.mockResolvedValueOnce({ data: makeRevision([]) });
    const emptyRender = renderWithQuery(<CadMonolithSection projectId="p-1" revisionId="rev-1" />);
    await waitFor(() => expect(mocks.readSheets).toHaveBeenCalledTimes(1));
    expect(emptyRender.container.firstChild).toBeNull();
    emptyRender.unmount();

    mocks.readSheets.mockRejectedValueOnce({ status: 404, detail: 'Not found' });
    const errorRender = renderWithQuery(<CadMonolithSection projectId="p-1" revisionId="rev-2" />);
    await waitFor(() => expect(mocks.readSheets).toHaveBeenCalledTimes(2));
    expect(errorRender.container.firstChild).toBeNull();
  });

  it('отображает таблицу листов со статусами, режимами и сводкой элементов', async () => {
    mocks.readSheets.mockResolvedValue({
      data: makeRevision([
        makeSheet({
          id: 's-1',
          page_index: 1,
          sheet_kind: 'horizontal',
          extraction_mode: 'vector_hatch',
          mask_status: 'ready',
          counts: { slab: 1 },
          areas_m2: { slab: 145.3 },
          has_masks: true,
        }),
        makeSheet({
          id: 's-2',
          page_index: 2,
          sheet_kind: 'vertical',
          extraction_mode: 'revit_raster_tiles',
          mask_status: 'needs_review',
          title: 'Стены и колонны',
          counts: { column: 12, wall: 6 },
          areas_m2: {},
          has_masks: true,
          qa_notes: ['Проверить угол'],
        }),
        makeSheet({
          id: 's-3',
          page_index: 3,
          sheet_kind: 'foundation',
          extraction_mode: 'vector_fill',
          mask_status: 'approved',
          title: null,
          elevation_m: -3.2,
          counts: { foundation: 1 },
          areas_m2: { foundation: 210.5 },
          has_masks: false,
        }),
        makeSheet({
          id: 's-4',
          page_index: 4,
          sheet_kind: 'unknown',
          extraction_mode: 'vector_legend',
          mask_status: 'failed',
          title: null,
          elevation_m: null,
          counts: {},
          areas_m2: {},
          has_masks: false,
        }),
      ]),
    });

    renderWithQuery(<CadMonolithSection projectId="p-1" revisionId="rev-1" />);

    expect(await screen.findByText('Конструктив КР (монолит)')).toBeInTheDocument();
    expect(screen.getByText('Листов: 4')).toBeInTheDocument();
    expect(screen.getByText('Перекрытия')).toBeInTheDocument();
    expect(screen.getByText('Вертикал')).toBeInTheDocument();
    expect(screen.getByText('Фундамент')).toBeInTheDocument();
    expect(screen.getByText('растр-тайлы')).toBeInTheDocument();
    expect(screen.getAllByText('вектор').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('Маска готова')).toBeInTheDocument();
    expect(screen.getByText('На проверке')).toBeInTheDocument();
    expect(screen.getByText('Принято')).toBeInTheDocument();
    expect(screen.getByText('Ошибка')).toBeInTheDocument();
    expect(screen.getByText('Плиты: 1 (145.3 м²)')).toBeInTheDocument();
    expect(screen.getByText('Колонны: 12 · Стены: 6')).toBeInTheDocument();
    expect(screen.getByText('Проверить угол')).toBeInTheDocument();

    const previewButtons = screen.getAllByRole('button', { name: 'Предпросмотр' });
    expect(previewButtons).toHaveLength(4);
    expect(previewButtons[0]).toBeEnabled();
    expect(previewButtons[2]).toBeDisabled();
    expect(previewButtons[3]).toBeDisabled();
  });

  it('показывает зону лестницы отдельным слоем, а не бетоном, и подписывает проём', async () => {
    const user = userEvent.setup();
    const box = (x: number, y: number, u: number, v: number) => [
      [
        [
          [x, y],
          [u, y],
          [u, v],
          [x, v],
        ],
      ],
    ];
    mocks.readMasks.mockResolvedValue({
      data: makeMasks({
        elements: [
          { id: 'zone', element_class: 'stair_review', polygons_pt: box(100, 100, 300, 200) },
          { id: 'hole', element_class: 'slab_hole', polygons_pt: box(150, 120, 200, 180) },
        ],
      }),
    });
    const fillText = vi.fn();
    const strokeText = vi.fn();
    const setLineDash = vi.fn();
    const fakeContext = {
      clearRect: vi.fn(),
      fillRect: vi.fn(),
      strokeRect: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      closePath: vi.fn(),
      fill: vi.fn(),
      stroke: vi.fn(),
      setLineDash,
      fillText,
      strokeText,
    } as unknown as CanvasRenderingContext2D;
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(((contextId: string) =>
      contextId === '2d' ? fakeContext : null) as HTMLCanvasElement['getContext']);

    renderWithQuery(
      <CadMonolithMaskPreview
        projectId="p-1"
        revisionId="rev-1"
        sheet={makeSheet()}
        onClose={vi.fn()}
      />,
    );

    const toggle = await screen.findByRole('checkbox', { name: /Лестницы на проверку \(1\)/ });
    expect(screen.queryByRole('checkbox', { name: /Прочие/ })).not.toBeInTheDocument();
    const labels = () => fillText.mock.calls.map(([label]) => label);
    await waitFor(() => expect(labels()).toEqual(['Лестница · на проверку', 'Вероятно, лестница']));
    expect(setLineDash).toHaveBeenCalledWith([6, 3]);
    // Та же обводка и тот же цвет, что на листе.
    expect(strokeText.mock.calls.map(([label]) => label)).toEqual(labels());
    expect(fakeContext.strokeStyle).toBe(STAIR_CAPTION_HALO);
    expect(fakeContext.fillStyle).toBe(STAIR_CAPTION_COLOR);

    fillText.mockClear();
    await user.click(toggle);
    await waitFor(() => expect(labels()).toEqual(['Вероятно, лестница']));
  });

  it('открывает предпросмотр на Canvas2D, переключает слои и обновляет статус листа', async () => {
    const user = userEvent.setup();
    const sheet = makeSheet({ page_index: 1, mask_status: 'ready' });
    mocks.readSheets.mockResolvedValue({ data: makeRevision([sheet]) });
    mocks.readMasks.mockResolvedValue({ data: makeMasks() });
    mocks.updateSheet.mockResolvedValue({
      data: makeSheet({ page_index: 1, mask_status: 'approved' }),
    });

    const fillSpy = vi.fn();
    const strokeSpy = vi.fn();
    const fakeContext = {
      clearRect: vi.fn(),
      fillRect: vi.fn(),
      strokeRect: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      setLineDash: vi.fn(),
      closePath: vi.fn(),
      fill: fillSpy,
      stroke: strokeSpy,
      fillStyle: '',
      strokeStyle: '',
      lineWidth: 1,
    } as unknown as CanvasRenderingContext2D;

    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(((contextId: string) =>
      contextId === '2d' ? fakeContext : null) as HTMLCanvasElement['getContext']);

    renderWithQuery(<CadMonolithSection projectId="p-1" revisionId="rev-1" />);

    const previewBtn = await screen.findByRole('button', { name: 'Предпросмотр' });
    await user.click(previewBtn);

    expect(await screen.findByLabelText('Холст масок листа 1')).toBeInTheDocument();
    expect(screen.getByText('Поворот 90°')).toBeInTheDocument();
    expect(mocks.readMasks).toHaveBeenCalledWith({
      throwOnError: true,
      path: { project_id: 'p-1', revision_id: 'rev-1', page_index: 1 },
    });

    // Оба элемента (slab + column) были отрисованы.
    await waitFor(() => expect(fillSpy).toHaveBeenCalledTimes(2));
    expect(fillSpy).toHaveBeenCalledWith('evenodd');

    // Отключаем слой колонн — при перерисовке рисуется только 1 элемент (плита).
    fillSpy.mockClear();
    const columnCheckbox = screen.getByRole('checkbox', { name: /Колонны \/ пилоны/ });
    await user.click(columnCheckbox);
    await waitFor(() => expect(fillSpy).toHaveBeenCalledTimes(1));

    // Нажимаем «Принять маску».
    await user.click(screen.getByRole('button', { name: 'Принять маску' }));
    await waitFor(() => expect(mocks.updateSheet).toHaveBeenCalledTimes(1));
    expect(mocks.updateSheet).toHaveBeenCalledWith({
      throwOnError: true,
      path: { project_id: 'p-1', revision_id: 'rev-1', page_index: 1 },
      body: { mask_status: 'approved', expected_updated_at: '2026-12-01T10:00:00Z' },
    });

    // Нажимаем «На проверку».
    await user.click(screen.getByRole('button', { name: 'На проверку' }));
    await waitFor(() => expect(mocks.updateSheet).toHaveBeenCalledTimes(2));
    expect(mocks.updateSheet).toHaveBeenLastCalledWith({
      throwOnError: true,
      path: { project_id: 'p-1', revision_id: 'rev-1', page_index: 1 },
      body: { mask_status: 'needs_review', expected_updated_at: '2026-12-01T10:00:00Z' },
    });
  });

  it('корректно поворачивает координаты для rotation 0 / 90 / 180 / 270', () => {
    expect(rotateMaskPoint(100, 200, 842, 595, 0)).toEqual([100, 200]);
    expect(rotateMaskPoint(100, 200, 842, 595, 90)).toEqual([395, 100]);
    expect(rotateMaskPoint(100, 200, 842, 595, 180)).toEqual([742, 395]);
    expect(rotateMaskPoint(100, 200, 842, 595, 270)).toEqual([200, 742]);
  });

  it('экспортируемые хелперы и CadMonolithMaskPreview работают самостоятельно', async () => {
    expect(
      monolithCompactSummary(
        makeSheet({
          counts: { slab: 1, column: 22, core: 2 },
          areas_m2: { slab: 1862 },
        }),
      ),
    ).toBe('плита 1862 м² · 22 кол · 2 ядра');
    expect(monolithStatusBadge('ready')).toEqual({ label: 'Маска готова', tone: 'accent' });
    expect(monolithStatusBadge('approved')).toEqual({ label: 'Принято', tone: 'success' });
    expect(monolithModeLabel('revit_raster_tiles')).toBe('растр-тайлы');
    expect(monolithModeLabel('single_raster')).toBe('единый растр');
    expect(monolithModeLabel('mixed')).toBe('растр и вектор');
    expect(monolithModeLabel('vector_hatch')).toBe('вектор');
    expect(monolithKindLabel('horizontal')).toBe('Перекрытия');

    mocks.readMasks.mockResolvedValue({ data: makeMasks() });
    const onClose = vi.fn();
    renderWithQuery(
      <CadMonolithMaskPreview
        projectId="p-1"
        revisionId="rev-1"
        sheet={makeSheet({ qa_notes: ['Проверить отметку'] })}
        onClose={onClose}
      />,
    );

    expect(await screen.findByText(/Проверить отметку/)).toBeInTheDocument();
  });

  it('запускает/перезапускает задание cad_monolith и показывает статус latest_job', async () => {
    const user = userEvent.setup();
    mocks.readSheets.mockResolvedValue({ data: makeRevision([makeSheet()]) });
    mocks.createJob.mockResolvedValue({ data: makeJob({ status: 'queued' }) });

    const { unmount } = renderWithQuery(<CadMonolithSection projectId="p-1" revisionId="rev-1" />);

    const restartBtn = await screen.findByRole('button', { name: 'Построить заново' });
    expect(restartBtn).toBeEnabled();
    await user.click(restartBtn);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Построить заново' }));
    await waitFor(() => expect(mocks.createJob).toHaveBeenCalledTimes(1));
    expect(mocks.createJob).toHaveBeenCalledWith({
      throwOnError: true,
      path: { project_id: 'p-1', revision_id: 'rev-1' },
      body: { force: true },
    });
    unmount();

    // Активное задание блокирует кнопку и отображает статус «Выполняется».
    mocks.readSheets.mockResolvedValue({
      data: makeRevision([], { latest_job: makeJob({ status: 'running' }) }),
    });
    const runningRender = renderWithQuery(
      <CadMonolithSection projectId="p-1" revisionId="rev-1" />,
    );
    expect(await screen.findByText('Идёт построение')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Построить маски КР' })).toBeDisabled();
    runningRender.unmount();

    // Ошибка latest_job показывает текст error_message и позволяет повторный запуск.
    mocks.createJob.mockClear();
    mocks.readSheets.mockResolvedValue({
      data: makeRevision([], {
        latest_job: makeJob({
          status: 'failed',
          error_message: 'Не удалось прочитать PDF ревизии',
        }),
      }),
    });
    renderWithQuery(<CadMonolithSection projectId="p-1" revisionId="rev-1" />);
    expect(await screen.findByText('Ошибка: Не удалось прочитать PDF ревизии')).toBeInTheDocument();
    const startBtn = screen.getByRole('button', { name: 'Построить маски КР' });
    expect(startBtn).toBeEnabled();
    await user.click(startBtn);
    await waitFor(() => expect(mocks.createJob).toHaveBeenCalledTimes(1));
    expect(mocks.createJob).toHaveBeenCalledWith({
      throwOnError: true,
      path: { project_id: 'p-1', revision_id: 'rev-1' },
      body: { stage_mode: 'auto_masks' },
    });
  });

  it('повторяет поиск по опубликованному срезу, а не по последней ошибке', async () => {
    const user = userEvent.setup();
    mocks.readSheets.mockResolvedValue({
      data: makeRevision([makeSheet()], {
        published_job_id: 'published',
        latest_job: makeJob({ job_id: 'failed', stage_mode: 'auto_masks', status: 'failed' }),
      }),
    });
    mocks.createJob.mockResolvedValue({ data: makeJob({ status: 'queued' }) });
    renderWithQuery(<CadMonolithSection projectId="p-1" revisionId="rev-1" />);
    const retry = await screen.findByRole('button', { name: 'Построить заново' });
    expect(screen.getByText(/Показаны прежние маски/)).toBeInTheDocument();
    await user.click(retry);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Построить заново' }));
    await waitFor(() =>
      expect(mocks.createJob).toHaveBeenCalledWith(
        expect.objectContaining({
          body: { stage_mode: 'auto_masks', previous_job_id: 'published' },
        }),
      ),
    );
  });

  it('отображает 4-этапную панель CadMonolithStagesBar, маркеры Оси/ROI и запускает этапы', async () => {
    const user = userEvent.setup();
    mocks.readSheets.mockResolvedValue({
      data: makeRevision(
        [
          makeSheet({
            id: 's-1',
            page_index: 1,
            mask_status: 'needs_review',
            has_axes: true,
            has_plan_region: true,
            scale_confirmed: true,
          }),
          makeSheet({
            id: 's-2',
            page_index: 2,
            mask_status: 'approved',
            has_axes: true,
            has_plan_region: false,
            scale_confirmed: true,
            ai_reviewed: true,
          }),
        ],
        {
          active_profile: {
            name: 'kr-default',
            source: 'ai_calibrated',
            sha256: 'abc123',
            overridden_keys: ['slab_hatch', 'wall_width'],
            sample_pages: [1],
          },
          pipeline_stages: {
            axes_pages: 2,
            scaled_pages: 2,
            masked_pages: 2,
            ai_reviewed_pages: 1,
            approved_pages: 1,
            recognition_plan_pages: 3,
            reconciliation_frozen: true,
            reconciliation_unlocked: false,
            stages: [
              { stage: 1, key: 'axes', title: 'Масштаб и оси', status: 'ready', done: 2, total: 2 },
              {
                stage: 2,
                key: 'profile',
                title: 'Шаблон и прогон',
                status: 'ready',
                done: 2,
                total: 2,
              },
              {
                stage: 3,
                key: 'ai_review',
                title: 'ИИ-проверка',
                status: 'needs_review',
                done: 1,
                total: 2,
              },
              {
                stage: 4,
                key: 'reconciliation',
                title: 'Сверка',
                status: 'frozen',
                done: 0,
                total: 0,
              },
            ],
          },
        },
      ),
    });
    mocks.createJob.mockResolvedValue({ data: makeJob({ status: 'queued' }) });

    renderWithQuery(<CadMonolithSection projectId="p-1" revisionId="rev-1" />);

    expect(await screen.findByText('Этапность маскирования монолита КР')).toBeInTheDocument();
    expect(screen.getByText('ROI планов: 3')).toBeInTheDocument();
    expect(screen.getByText('Шаблон ИИ (2)')).toBeInTheDocument();
    expect(screen.getByText('Заморожен')).toBeInTheDocument();
    expect(
      screen.getByText('К сверке разделов не приступаем до доведения и приёмки масок монолита'),
    ).toBeInTheDocument();

    // Компактные маркеры Оси и ROI в таблице листов
    expect(screen.getAllByText('Оси').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('ROI')).toBeInTheDocument();

    // Запуск Этапа 1 (axes_only)
    await user.click(screen.getByRole('button', { name: 'Построить оси и базу' }));
    await waitFor(() => expect(mocks.createJob).toHaveBeenCalledTimes(1));
    expect(mocks.createJob).toHaveBeenLastCalledWith({
      throwOnError: true,
      path: { project_id: 'p-1', revision_id: 'rev-1' },
      body: { stage_mode: 'axes_only', force: true },
    });

    // Запуск Этапа 2 (calibrate_profile)
    await user.click(screen.getByRole('button', { name: 'Собрать шаблон и прогнать' }));
    await waitFor(() => expect(mocks.createJob).toHaveBeenCalledTimes(2));
    expect(mocks.createJob).toHaveBeenLastCalledWith({
      throwOnError: true,
      path: { project_id: 'p-1', revision_id: 'rev-1' },
      body: { stage_mode: 'calibrate_profile', force: true },
    });

    // Запуск Этапа 3 (ai_review для листа 1 со статусом needs_review)
    await user.click(screen.getByRole('button', { name: 'Доработать лист 1 (ИИ)' }));
    await waitFor(() => expect(mocks.createJob).toHaveBeenCalledTimes(3));
    expect(mocks.createJob).toHaveBeenLastCalledWith({
      throwOnError: true,
      path: { project_id: 'p-1', revision_id: 'rev-1' },
      body: {
        stage_mode: 'ai_review',
        run_ai_review: true,
        page_indexes: [1],
        force: true,
        max_iterations: 3,
      },
    });
  });
});
