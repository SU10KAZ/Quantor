import type * as ApiClient from '@quantor/api-client';
import type {
  CadMonolithRevisionRead,
  CadMonolithSheetMasksRead,
  CadMonolithSheetRead,
  CadPipelineSheetRead,
  CadPipelineStageRead,
  CadPipelineViewRead,
} from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  pipeline: vi.fn(),
  sheets: vi.fn(),
  createJob: vi.fn(),
  monolithSheets: vi.fn(),
  monolithMasks: vi.fn(),
  updateMonolithSheet: vi.fn(),
  createMonolithJob: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiClient>()),
  readCadPipeline: mocks.pipeline,
  listRevisionSheets: mocks.sheets,
  createCadJob: mocks.createJob,
  readCadMonolithSheets: mocks.monolithSheets,
  readCadMonolithSheetMasks: mocks.monolithMasks,
  updateCadMonolithSheet: mocks.updateMonolithSheet,
  createCadMonolithJob: mocks.createMonolithJob,
}));

import { DocumentCadPipeline } from './DocumentCadPipeline';

const stage = (overrides: Partial<CadPipelineStageRead> = {}): CadPipelineStageRead => ({
  job_id: 'job-9',
  job_type: 'cad_pdf_convert',
  status: 'succeeded',
  progress: 1,
  stage: null,
  result_status: 'completed_requires_review',
  error_code: null,
  created_at: '2026-11-11T10:00:00Z',
  finished_at: '2026-11-11T10:01:00Z',
  ...overrides,
});

const sheet = (
  pageIndex: number,
  overrides: Partial<CadPipelineSheetRead> = {},
): CadPipelineSheetRead => ({
  page_index: pageIndex,
  page_label: String(pageIndex + 1),
  title: null,
  is_plan: true,
  scale_source: null,
  calibrated: false,
  convert: null,
  views: [],
  state: 'idle',
  ...overrides,
});

const unconfirmed = stage({
  job_id: 'job-u',
  status: 'failed',
  result_status: null,
  error_code: 'CAD_AUTO_SCALE_UNCONFIRMED',
});

const doneView: CadPipelineViewRead = {
  page: 0,
  view: 1,
  has_dxf: true,
  walls: null,
  zones: null,
  zones_count: 0,
  approved: false,
  routes: null,
  routes_accepted: false,
  floor3d: null,
};

const respond = (sheets: CadPipelineSheetRead[]) =>
  mocks.pipeline.mockResolvedValue({
    data: { revision_id: 'rev-1', server_time: '2026-11-11T10:00:00Z', sheets },
  });

const makeMonolithSheet = (
  overrides: Partial<CadMonolithSheetRead> = {},
): CadMonolithSheetRead => ({
  id: 'm-1',
  revision_id: 'rev-1',
  page_index: 1,
  sheet_kind: 'horizontal',
  extraction_mode: 'vector_hatch',
  mask_status: 'ready',
  building_keys: ['К1'],
  title: 'Плита перекрытия 2 этажа',
  elevation_m: 3.6,
  counts: { slab: 1, column: 22, core: 2 },
  areas_m2: { slab: 1862 },
  has_masks: true,
  qa_notes: [],
  updated_at: '2026-12-01T10:00:00Z',
  ...overrides,
});

const respondMonolith = (
  sheets: CadMonolithSheetRead[],
  overrides: Partial<CadMonolithRevisionRead> = {},
) => {
  const data: CadMonolithRevisionRead = {
    revision_id: 'rev-1',
    total_sheets: sheets.length,
    ready_count: sheets.filter((s) => s.mask_status === 'ready').length,
    review_count: sheets.filter((s) => s.mask_status === 'needs_review').length,
    approved_count: sheets.filter((s) => s.mask_status === 'approved').length,
    failed_count: sheets.filter((s) => s.mask_status === 'failed').length,
    sheets,
    ...overrides,
  };
  mocks.monolithSheets.mockResolvedValue({ data });
};

const makeMonolithMasks = (
  overrides: Partial<CadMonolithSheetMasksRead> = {},
): CadMonolithSheetMasksRead => ({
  revision_id: 'rev-1',
  page_index: 1,
  sheet_kind: 'horizontal',
  mask_status: 'ready',
  page_size_pt: [842, 595],
  rotation: 0,
  window_pt: [50, 50, 750, 540],
  elements: [
    {
      id: 'el-slab-1',
      element_class: 'slab',
      area_m2: 1862,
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
  ],
  ...overrides,
});

const renderList = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <DocumentCadPipeline projectId="p-1" revisionId="rev-1" />
    </QueryClientProvider>,
  );
};

const checkbox = (page: string) =>
  screen.getByRole<HTMLInputElement>('checkbox', { name: `Выбрать лист ${page}` });

describe('конвейер CAD документа: массовый запуск', () => {
  beforeEach(() => {
    mocks.pipeline.mockReset();
    mocks.sheets.mockReset();
    mocks.createJob.mockReset();
    mocks.monolithSheets.mockReset();
    mocks.monolithMasks.mockReset();
    mocks.updateMonolithSheet.mockReset();
    mocks.createMonolithJob.mockReset();
    mocks.sheets.mockResolvedValue({ data: { items: [], total: 0 } });
    respondMonolith([]);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('листы по порядку страниц, название, сводка и индикаторы масштаба и отрисовки', async () => {
    respond([
      sheet(4, { title: 'План 5 этажа' }),
      sheet(1, { convert: stage(), scale_source: 'auto' }),
      sheet(0, { is_plan: false, convert: stage(), calibrated: true }),
    ]);
    renderList();

    expect(
      await screen.findByText('Планов: 2 · запускались: 1 · без обработки: 1'),
    ).toBeInTheDocument();
    expect(screen.getByText('1 / 2 запускались')).toBeInTheDocument();
    const labels = screen
      .getAllByRole('checkbox')
      .map((box) => box.getAttribute('aria-label'))
      .filter(Boolean);
    expect(labels).toEqual(['Выбрать лист 1', 'Выбрать лист 2', 'Выбрать лист 5']);
    expect(screen.getByText('План 5 этажа')).toBeInTheDocument();

    const manualRow = checkbox('1').closest('li') as HTMLElement;
    expect(within(manualRow).getByText('Масштаб: ручной')).toBeInTheDocument();
    expect(within(manualRow).getByText('Отрисован: CAD')).toBeInTheDocument();

    const autoRow = checkbox('2').closest('li') as HTMLElement;
    expect(within(autoRow).getByText('Масштаб: авто')).toBeInTheDocument();
    expect(within(autoRow).getByText('Отрисован: CAD')).toBeInTheDocument();

    const rawRow = checkbox('5').closest('li') as HTMLElement;
    expect(within(rawRow).getByText('Нет масштаба')).toBeInTheDocument();
    expect(within(rawRow).getByText('Не отрисован')).toBeInTheDocument();
  });

  it('недоступные листы: чекбокс неактивен (готово, масштаб не подтверждён)', async () => {
    respond([
      sheet(0),
      sheet(1, { convert: stage() }),
      sheet(2, { convert: unconfirmed }),
      sheet(3, { convert: unconfirmed, calibrated: true }),
    ]);
    renderList();

    await screen.findByText('Планов: 4 · запускались: 3 · без обработки: 1');
    expect(checkbox('1')).toBeEnabled();
    expect(checkbox('2')).toBeDisabled();
    expect(checkbox('3')).toBeDisabled();
    expect(checkbox('4')).toBeEnabled();
  });

  it('выбор листов обновляет кнопку; «Выбрать все» берёт только доступные', async () => {
    const user = userEvent.setup();
    respond([sheet(0), sheet(1, { convert: stage() }), sheet(2)]);
    renderList();

    await screen.findByText('Планов: 3 · запускались: 1 · без обработки: 2');
    const launch = screen.getByRole('button', { name: /Запустить конвейер/ });
    expect(launch).toBeDisabled();

    await user.click(checkbox('1'));
    expect(screen.getByRole('button', { name: 'Запустить конвейер (1)' })).toBeEnabled();
    expect(
      screen.getByRole<HTMLInputElement>('checkbox', { name: 'Выбрать все доступные' })
        .indeterminate,
    ).toBe(true);
    // Щелчок по чекбоксу не раскрывает строку.
    expect(screen.queryByRole('list', { name: 'Шаги листа' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('checkbox', { name: 'Выбрать все доступные' }));
    expect(screen.getByRole('button', { name: 'Запустить конвейер (2)' })).toBeEnabled();
    expect(checkbox('2').checked).toBe(false);
  });

  it('запуск: по заданию на лист с auto_scale, выбор сбрасывается, идёт партия', async () => {
    const user = userEvent.setup();
    respond([sheet(0), sheet(1), sheet(2, { convert: stage() })]);
    // После постановки конвейер показывает идущее преобразование.
    mocks.createJob.mockImplementation(() => {
      respond([
        sheet(0, { convert: stage({ status: 'running', progress: 0.1 }) }),
        sheet(1, { convert: stage({ status: 'running', progress: 0.1 }) }),
        sheet(2, { convert: stage() }),
      ]);
      return Promise.resolve({ data: { job_id: 'job-new' } });
    });
    renderList();

    await screen.findByText('Планов: 3 · запускались: 1 · без обработки: 2');
    await user.click(screen.getByRole('checkbox', { name: 'Выбрать все доступные' }));
    await user.click(screen.getByRole('button', { name: 'Запустить конвейер (2)' }));

    await waitFor(() => expect(mocks.createJob).toHaveBeenCalledTimes(2));
    const bodies = mocks.createJob.mock.calls.map((call) => (call[0] as { body: unknown }).body);
    expect(bodies).toEqual([
      { pages: [0], finishes: false, schedules: false, auto_scale: true },
      { pages: [1], finishes: false, schedules: false, auto_scale: true },
    ]);
    expect(await screen.findByText('Листов: закончено 0 из 2, идёт 2')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Остановить' })).toBeEnabled();
    expect(checkbox('1').checked).toBe(false);
    expect(checkbox('1')).toBeDisabled();
    expect(mocks.createJob).toHaveBeenCalledTimes(2);
  });

  it('лист с готовым преобразованием и не начатыми конструкциями выбираем', async () => {
    respond([sheet(0, { convert: stage(), views: [{ ...doneView }] })]);
    renderList();

    await screen.findByText('Планов: 1 · запускались все');
    expect(checkbox('1')).toBeEnabled();
  });

  it('отказ постановки: сводка по листу', async () => {
    const user = userEvent.setup();
    respond([sheet(0), sheet(1)]);
    mocks.createJob.mockImplementation(({ body }: { body: { pages: number[] } }) => {
      if (body.pages[0] === 1) {
        return Promise.reject({ status: 409, code: 'CAD_CALIBRATION_REQUIRED', message: 'x' });
      }
      // Принятый лист в конвейере уже идёт: защита от повтора его не трогает.
      respond([sheet(0, { convert: stage({ status: 'running', progress: 0.1 }) }), sheet(1)]);
      return Promise.resolve({ data: { job_id: 'job-new' } });
    });
    renderList();

    await screen.findByText('Планов: 2 · запускались: 0 · без обработки: 2');
    await user.click(screen.getByRole('checkbox', { name: 'Выбрать все доступные' }));
    await user.click(screen.getByRole('button', { name: 'Запустить конвейер (2)' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Листов с ошибкой: 1');
    expect(alert).toHaveTextContent('Лист 2:');
  });

  it('быстрые фильтры-чипы фильтруют листы по состоянию (Все / Требуют запуска / Готовые / Ошибки)', async () => {
    const user = userEvent.setup();
    const readyView: CadPipelineViewRead = {
      ...doneView,
      walls: stage({ job_type: 'cad_walls', result_status: 'walls_ready' }),
      zones: stage({ job_type: 'cad_zones', result_status: 'zones_ready' }),
      zones_count: 2,
      approved: true,
      routes: stage({ job_type: 'cad_mep_route' }),
      routes_accepted: true,
    };
    respond([
      sheet(0),
      sheet(1, { calibrated: true, convert: stage(), views: [readyView], state: 'done' }),
      sheet(2, {
        calibrated: true,
        convert: stage({ status: 'failed', error_code: 'CAD_ENGINE_FAILED', result_status: null }),
        state: 'failed',
      }),
    ]);
    renderList();

    await screen.findByText('Планов: 3 · запускались: 2 · без обработки: 1');
    const filters = screen.getByRole('group', { name: 'Фильтр листов по состоянию' });
    // Число «готово» - подсчёт состояния сервера: в плашке и в фильтре одно и то же.
    expect(screen.getByText('Готово: 1')).toBeInTheDocument();
    expect(within(filters).getByRole('button', { name: /Готовые/ })).toHaveTextContent('1');

    await user.click(within(filters).getByRole('button', { name: /Ошибки/ }));
    expect(screen.getByText('Лист 3')).toBeInTheDocument();
    expect(screen.queryByText('Лист 1')).not.toBeInTheDocument();
    expect(screen.queryByText('Лист 2')).not.toBeInTheDocument();

    await user.click(within(filters).getByRole('button', { name: /Готовые/ }));
    expect(screen.getByText('Лист 2')).toBeInTheDocument();
    expect(screen.queryByText('Лист 3')).not.toBeInTheDocument();

    await user.click(within(filters).getByRole('button', { name: /Требуют запуска/ }));
    expect(screen.getByText('Лист 1')).toBeInTheDocument();
    expect(screen.queryByText('Лист 2')).not.toBeInTheDocument();

    await user.click(within(filters).getByRole('button', { name: /Все/ }));
    expect(screen.getByText('Лист 1')).toBeInTheDocument();
    expect(screen.getByText('Лист 2')).toBeInTheDocument();
    expect(screen.getByText('Лист 3')).toBeInTheDocument();
  });

  it('объединяет листы конструктива КР в общий список: дорожка шагов, бейдж маски, сводка и встроенный Canvas2D-предпросмотр', async () => {
    const user = userEvent.setup();
    respond([]);
    respondMonolith([
      makeMonolithSheet({
        id: 'm-1',
        page_index: 1,
        mask_status: 'ready',
        extraction_mode: 'vector_hatch',
        title: 'Плита перекрытия 2 этажа',
        counts: { slab: 1, column: 22, core: 2 },
        areas_m2: { slab: 1862 },
        has_masks: true,
        qa_notes: ['Проверить проём у оси Б'],
      }),
      makeMonolithSheet({
        id: 'm-2',
        page_index: 2,
        mask_status: 'failed',
        extraction_mode: 'revit_raster_tiles',
        title: 'Стены подвала',
        counts: {},
        areas_m2: {},
        has_masks: false,
        qa_notes: [],
      }),
    ]);
    mocks.monolithMasks.mockResolvedValue({ data: makeMonolithMasks({ page_index: 1 }) });
    mocks.updateMonolithSheet.mockResolvedValue({
      data: makeMonolithSheet({ page_index: 1, mask_status: 'approved' }),
    });

    const fillSpy = vi.fn();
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
      stroke: vi.fn(),
      fillStyle: '',
      strokeStyle: '',
      lineWidth: 1,
    } as unknown as CanvasRenderingContext2D;

    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(((contextId: string) =>
      contextId === '2d' ? fakeContext : null) as HTMLCanvasElement['getContext']);

    renderList();

    const firstTitle = await screen.findByText('Плита перекрытия 2 этажа');
    expect(screen.getByText('Планов: 2 · запускались: 1 · без обработки: 1')).toBeInTheDocument();
    expect(screen.getByText('1 / 2 запускались')).toBeInTheDocument();

    const firstRow = firstTitle.closest('li') as HTMLElement;
    expect(within(firstRow).getByText('Маска готова')).toBeInTheDocument();
    expect(within(firstRow).getByText('плита 1862 м² · 22 кол · 2 ядра')).toBeInTheDocument();
    expect(within(firstRow).getByText('Масштаб: оси')).toBeInTheDocument();
    expect(within(firstRow).getByText('Отрисован: КР (вектор)')).toBeInTheDocument();
    // Лист уже отработан контуром монолита КР и не требует массового запуска CAD.
    expect(checkbox('1')).toBeDisabled();

    const steps = within(firstRow).getByRole('list', { name: 'Шаги конвейера' });
    expect(within(steps).getByText('оси')).toBeInTheDocument();
    expect(within(steps).getByText('вектор')).toBeInTheDocument();
    expect(within(steps).getByText('маска')).toBeInTheDocument();

    const secondRow = screen.getByText('Стены подвала').closest('li') as HTMLElement;
    expect(within(secondRow).getByText('Ошибка')).toBeInTheDocument();
    expect(within(secondRow).getByText('растр')).toBeInTheDocument();
    expect(within(secondRow).getByText('Не отрисован')).toBeInTheDocument();
    expect(within(secondRow).getByRole('button', { name: 'Маска' })).toBeDisabled();

    // Фильтры «Готовые», «Ошибки» и «Требуют запуска» учитывают статусы монолита.
    const filters = screen.getByRole('group', { name: 'Фильтр листов по состоянию' });
    expect(within(filters).getByRole('button', { name: /Готовые/ })).toHaveTextContent('1');
    expect(within(filters).getByRole('button', { name: /Ошибки/ })).toHaveTextContent('1');
    expect(within(filters).getByRole('button', { name: /Требуют запуска/ })).toHaveTextContent('1');

    // Открытие встроенного предпросмотра Canvas2D по кнопке «Маска».
    const maskBtn = within(firstRow).getByRole('button', { name: 'Маска' });
    expect(maskBtn).toBeEnabled();
    await user.click(maskBtn);

    expect(await within(firstRow).findByLabelText('Холст масок листа 1')).toBeInTheDocument();
    expect(within(firstRow).getByText(/Проверить проём у оси Б/)).toBeInTheDocument();
    await waitFor(() => expect(fillSpy).toHaveBeenCalledTimes(1));

    await user.click(within(firstRow).getByRole('button', { name: 'Принять маску' }));
    await waitFor(() => expect(mocks.updateMonolithSheet).toHaveBeenCalledTimes(1));
  });

  it('индикаторы отрисовки для совмещённого CAD + маска КР и растрового КР; лист с маской не требует запуска', async () => {
    respond([sheet(0, { convert: stage(), calibrated: true }), sheet(1)]);
    respondMonolith([
      makeMonolithSheet({
        id: 'm-both',
        page_index: 1,
        mask_status: 'ready',
        extraction_mode: 'vector_hatch',
        has_masks: true,
      }),
      makeMonolithSheet({
        id: 'm-raster',
        page_index: 2,
        mask_status: 'ready',
        extraction_mode: 'revit_raster_tiles',
        has_masks: true,
      }),
    ]);
    renderList();

    expect(await screen.findByText('Планов: 2 · запускались все')).toBeInTheDocument();
    expect(screen.getByText('2 / 2 запускались')).toBeInTheDocument();

    const bothRow = checkbox('1').closest('li') as HTMLElement;
    expect(within(bothRow).getByText('Масштаб: оси')).toBeInTheDocument();
    expect(within(bothRow).getByText('CAD + маска КР')).toBeInTheDocument();

    const rasterRow = checkbox('2').closest('li') as HTMLElement;
    expect(within(rasterRow).getByText('Масштаб: оси')).toBeInTheDocument();
    expect(within(rasterRow).getByText('Отрисован: КР (растр)')).toBeInTheDocument();
    expect(checkbox('2')).toBeDisabled();

    const filters = screen.getByRole('group', { name: 'Фильтр листов по состоянию' });
    expect(within(filters).getByRole('button', { name: /Требуют запуска/ })).toHaveTextContent('0');
  });

  it('показывает 4-этапную панель маскирования монолита КР над списком листов и запускает этапы', async () => {
    const user = userEvent.setup();
    respond([sheet(0)]);
    respondMonolith(
      [
        makeMonolithSheet({
          id: 'm-1',
          page_index: 1,
          mask_status: 'ready',
          has_axes: true,
          scale_confirmed: true,
        }),
      ],
      {
        active_profile: {
          name: 'probe',
          source: 'auto_probe',
          sha256: 'deadbeef',
          overridden_keys: [],
          sample_pages: [1],
        },
        pipeline_stages: {
          axes_pages: 1,
          scaled_pages: 1,
          masked_pages: 1,
          ai_reviewed_pages: 0,
          approved_pages: 0,
          recognition_plan_pages: 2,
          reconciliation_frozen: true,
          reconciliation_unlocked: false,
        },
      },
    );
    mocks.createMonolithJob.mockResolvedValue({
      data: {
        job_id: 'job-stage-1',
        revision_id: 'rev-1',
        status: 'queued',
        attempt: 1,
        page_indexes: null,
        error_code: null,
        error_message: null,
        created_at: '2026-12-08T00:00:00Z',
        finished_at: null,
      },
    });

    renderList();

    const stagesSection = await screen.findByRole('region', {
      name: 'Этапность маскирования монолита КР',
    });
    expect(within(stagesSection).getByText('ROI планов: 2')).toBeInTheDocument();
    expect(within(stagesSection).getByText('Черновик зонда (0)')).toBeInTheDocument();
    expect(within(stagesSection).getByText('Заморожен')).toBeInTheDocument();

    await user.click(within(stagesSection).getByRole('button', { name: 'Построить оси и базу' }));
    await waitFor(() => expect(mocks.createMonolithJob).toHaveBeenCalledTimes(1));
    expect(mocks.createMonolithJob).toHaveBeenLastCalledWith({
      throwOnError: true,
      path: { project_id: 'p-1', revision_id: 'rev-1' },
      body: { stage_mode: 'axes_only', force: true },
    });
  });
});
