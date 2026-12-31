import type {
  CadMaskIfcRead,
  CadMaskIfcReport,
  CadModelIfcVerificationRead,
} from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState, type ComponentProps, type FC } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { MASK_IFC_POLL_MS, maskIfcFileName } from '@/lib/cad/mask-ifc-queries';
import type { ISheetSource, ISheetVolume, SheetFrame } from '@/lib/cad/sheet-building';
import type { ISheetVolumeState } from '@/lib/cad/sheet-building-queries';

import { SheetBuilding } from './SheetBuilding';
import { NO_IFC_CHOICE, SheetBuildingIfc } from './SheetBuildingIfc';

const api = vi.hoisted(() => ({
  readCadMaskIfc: vi.fn(),
  createCadMaskIfc: vi.fn(),
  downloadCadMaskIfc: vi.fn(),
  downloadCadMaskIfcReport: vi.fn(),
  readCadSheetBuilding: vi.fn(),
}));
const flags = vi.hoisted(() => ({ value: {} as Record<string, boolean> }));

vi.mock('@quantor/api-client', async (original) => ({
  ...(await original<object>()),
  ...api,
}));
vi.mock('@/lib/queries', async (original) => ({
  ...(await original<object>()),
  useFeatures: () => flags.value,
}));
// WebGL в jsdom нет.
vi.mock('@/lib/cad/building-viewer-scene', () => ({
  createBuildingViewer: () => ({
    setPlan: vi.fn(),
    setColors: vi.fn(),
    setStyle: vi.fn(),
    setMeasuring: vi.fn(),
    setExploded: vi.fn(),
    fit: vi.fn(),
    dispose: vi.fn(),
  }),
}));

const source = (id: string): ISheetSource => ({
  revisionId: id,
  jobId: `masks-${id}`,
  filename: `Том ${id}.pdf`,
  name: `Том ${id}`,
});

const READY = {
  job_id: 'job-1',
  status: 'succeeded',
  created_at: '2026-12-26T12:00:00Z',
  error_message: null,
  file: {
    job_id: 'job-1',
    created_at: '2026-12-26T12:00:00Z',
    verification: null,
    report: {
      preliminary: true,
      revision_id: 'a',
      masks_job_id: 'masks-a',
      filename: 'Том a.pdf',
      generator_version: 'v',
      frame: 'building',
      grid_release_id: 'release-1',
      views_total: 9,
      views_exported: 7,
      storeys: 3,
      elements: { floor_slab: 2, monolith_wall: 4 },
      skipped: [{ building: '', floor: 'Вид 9.2', reason: 'На виде нет сетки осей', count: 1 }],
      unmapped_kinds: [],
      notes: ['Сетки осей в файле нет.'],
      slabs_m3: 1,
      verticals_m3: 2,
      beams_m3: 0,
      size: 10,
      sha256: 'x',
    },
  },
} satisfies CadMaskIfcRead;

const wrap = (node: React.ReactElement) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(node, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
};

const RELEASE = 'release-1';

const excludedView = (page: number, ...reasons: string[]) => ({
  key: `${page}.1`,
  page,
  partial: false,
  reasons,
});

/** Том с одним этажом на каждую названную систему координат. */
const volume = (
  id: string,
  frames: readonly SheetFrame[],
  notBuilt: ISheetVolume['notBuilt'] = [],
): ISheetVolume => ({
  revisionId: id,
  note: '',
  gridReleaseId: RELEASE,
  viewsTotal: frames.length + notBuilt.length,
  viewsSeated: frames.length,
  slabsM3: 0,
  verticalsM3: 0,
  split: null,
  gapM3: 0,
  storeys: frames.map((frame, index) => ({
    key: `${id}:${index}`,
    revisionId: id,
    view: String(index + 1),
    page: index + 1,
    title: null,
    frame,
    frameNote: null,
    floor: 1,
    topMm: 0,
    slabs: [],
    verticals: [],
    beams: [],
    gaps: [],
  })),
  notBuilt,
  omitted: [],
});

const state = (
  id: string,
  frames: readonly SheetFrame[] = ['building'],
  changes: Partial<ISheetVolumeState> = {},
): ISheetVolumeState => ({
  source: source(id),
  volume: volume(id, frames),
  loading: false,
  error: null,
  retry: vi.fn(),
  ...changes,
});

/** Готовый файл с правками отчёта. */
const ready = (changes: Partial<CadMaskIfcReport>): CadMaskIfcRead => ({
  ...READY,
  file: { ...READY.file, report: { ...READY.file.report, ...changes } },
});

const withVerification = (
  verification: Omit<CadModelIfcVerificationRead, 'job_id' | 'created_at'>,
  viewDefinition = 'ReferenceView_V1.2',
): CadMaskIfcRead => ({
  ...READY,
  file: {
    ...READY.file,
    report: { ...READY.file.report, view_definition: viewDefinition },
    verification: { job_id: 'verify-1', created_at: READY.created_at, ...verification },
  },
});

const VERIFIED = withVerification({
  status: 'succeeded',
  moscow_content_verified: true,
  report_ready: true,
  submission_ready: false,
});

const mockDownload = () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const names: string[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    names.push(this.download);
  });
  const revoke = vi.fn();
  vi.stubGlobal(
    'URL',
    class extends URL {
      static override createObjectURL = () => 'blob:1';
      static override revokeObjectURL = revoke;
    },
  );
  return { names, revoke };
};

/** Выбор тома и системы хранит экран. */
const Host: FC<Omit<ComponentProps<typeof SheetBuildingIfc>, 'choice' | 'onChoice'>> = (props) => {
  const [choice, setChoice] = useState(NO_IFC_CHOICE);
  return <SheetBuildingIfc {...props} choice={choice} onChoice={setChoice} />;
};

const show = (
  data: CadMaskIfcRead | null,
  volumes: readonly ISheetVolumeState[] = [state('a')],
  solo: string | null = null,
): void => {
  api.readCadMaskIfc.mockResolvedValue({ data });
  wrap(<Host projectId="p1" volumes={volumes} solo={solo} />);
};

const openExclusions = (views: ISheetVolume['notBuilt']) => {
  show(null, [state('a', [], { volume: volume('a', [], views) })]);
  const title = `Причины исключения: ${views.length}`;
  fireEvent.click(screen.getByText(title, { selector: 'details > summary' }));
  const list = screen.getByRole('list', { name: 'Почему том не построен' });
  expect(list).toBeVisible();
  return within(list)
    .getAllByRole('listitem')
    .map((item) => item.textContent);
};

const frameSelect = () => screen.getByRole('combobox', { name: 'Система координат' });
const asked = (revision_id: string, frame: SheetFrame) =>
  expect.objectContaining({ query: { revision_id, frame } });

beforeEach(() => {
  vi.clearAllMocks();
  flags.value = {};
  api.readCadSheetBuilding.mockReturnValue(new Promise(() => undefined));
});

describe('SheetBuildingIfc', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('готовит IFC от постановки в очередь до проверки RV 1.2 и скачивания файла и отчёта', async () => {
    const { names } = mockDownload();
    api.downloadCadMaskIfc.mockResolvedValue({ data: new Blob(['ISO']) });
    api.downloadCadMaskIfcReport.mockResolvedValue({ data: new Blob(['<html></html>']) });
    api.createCadMaskIfc.mockResolvedValue({ data: { ...READY, status: 'queued', file: null } });
    api.readCadMaskIfc
      .mockResolvedValueOnce({ data: null })
      .mockResolvedValueOnce({ data: { ...READY, status: 'running', file: null } });
    show(VERIFIED);
    const button = await screen.findByRole('button', { name: 'Подготовить IFC' });
    await waitFor(() => expect(button).toBeEnabled());
    expect(screen.queryByRole('button', { name: /^Скачать/ })).toBeNull();
    // Система одна: выбора нет, но она названа.
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.getByText(/Система координат:/)).toHaveTextContent('Сетка здания · 1 эт.');
    fireEvent.click(button);
    expect(await screen.findByRole('button', { name: 'Готовим файл…' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: /^Скачать/ })).toBeNull();
    expect(api.createCadMaskIfc).toHaveBeenCalledWith(
      expect.objectContaining({ body: { revision_id: 'a', frame: 'building' } }),
    );
    await act(() => vi.advanceTimersByTimeAsync(MASK_IFC_POLL_MS));
    expect(api.readCadMaskIfc).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('button', { name: 'Готовим файл…' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: /^Скачать/ })).toBeNull();

    await act(() => vi.advanceTimersByTimeAsync(MASK_IFC_POLL_MS));
    expect(await screen.findByText('Проверка RV 1.2 пройдена')).toBeVisible();
    expect(screen.getByText('Внешние проверки не пройдены. Файл не готов к сдаче.')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Подготовить заново' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Скачать IFC' }));
    await waitFor(() => expect(names).toHaveLength(1));
    fireEvent.click(screen.getByRole('button', { name: 'Скачать отчёт проверки' }));
    await waitFor(() =>
      expect(names).toEqual([
        'Предварительно, не принято — Том a.ifc',
        'quantor-ifc-report-p1.html',
      ]),
    );
    await act(() => vi.advanceTimersByTimeAsync(MASK_IFC_POLL_MS * 2));
    expect(api.readCadMaskIfc).toHaveBeenCalledTimes(3);
  });

  it('у готового файла показывает пометку, полноту и причины пропуска', async () => {
    show(READY);
    expect(await screen.findByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
    expect(screen.getByText('Предварительно, не принято')).toBeInTheDocument();
    expect(screen.getByText('Видов в файле: 7 из 9, элементов: 6')).toBeInTheDocument();
    expect(screen.getByText('Сетки осей в файле нет.')).toBeInTheDocument();
    expect(screen.getByText('Вид 9.2: На виде нет сетки осей')).toBeInTheDocument();
    expect(screen.queryByText(/обновил/)).toBeNull();
  });

  it('показывает покрытие видов и число этажей в одной строке', async () => {
    show(ready({ views_exported: 8, views_total: 12, storeys: 4 }));
    expect(await screen.findByText(/Видов в файле: 8 из 12/)).toHaveTextContent(
      'Видов в файле: 8 из 12, элементов: 6, этажей: 4',
    );
  });

  it('суммирует пропуски по причинам в постоянном порядке и сохраняет все строки', async () => {
    const view = { building: '', floor: 'Вид 2' };
    const skipped = [
      { ...view, reason: 'Край плиты не подтверждён' },
      { ...view, reason: 'Нет тел плит и вертикалей' },
      { ...view, reason: 'Плита без подтверждённой толщины', count: 3 },
      { ...view, reason: 'Проем не подтверждён' },
      {
        ...view,
        reason: 'Стена или колонна без подтверждённой высоты. Не определена толщина плиты',
        count: 5,
      },
      { ...view, reason: 'На проверке у человека', count: 2 },
      { ...view, reason: 'Место неоднозначно' },
      { ...view, reason: 'Отметка не определена' },
      { ...view, reason: 'Не удалось выделить план' },
      { ...view, reason: 'Проём не вырезан', count: 4 },
    ];
    show(ready({ skipped }));
    const summary = await screen.findByRole('list', { name: 'Сводка не вошедших' });
    expect(summary).toBeVisible();
    const rows = within(summary).getAllByRole('listitem');
    expect(rows.map((row) => row.textContent)).toEqual([
      'Проёмы: 5',
      'Высоты стен/колонн: 5',
      'Толщины плит: 3',
      'Сетка осей: 1',
      'Отметки: 1',
      'На проверке у человека: 2',
      'Пустые виды / нет плана: 2',
      'Прочее: 1',
    ]);

    fireEvent.click(screen.getByText(`Не вошло: ${skipped.length}`));
    const details = within(screen.getByRole('list', { name: 'Не вошло в IFC' }));
    expect(details.getAllByRole('listitem')).toHaveLength(skipped.length);
    expect(details.getByText('Вид 2: Проём не вырезан (4)')).toBeVisible();
  });

  it('без пропусков не показывает сводку и раскрываемый список', async () => {
    show(ready({ skipped: [] }));
    expect(await screen.findByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
    expect(screen.queryByRole('list', { name: 'Сводка не вошедших' })).toBeNull();
    expect(screen.queryByText(/Не вошло:/)).toBeNull();
  });

  it('без проверки показывает профиль по умолчанию и только статус выгрузки', async () => {
    show(READY);
    expect(await screen.findByText('Профиль IFC: CoordinationView')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Файл готов');
    expect(screen.queryByText(/Внешние проверки/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Скачать отчёт проверки' })).toBeNull();
  });

  it('показывает профиль Москвы и скачивает HTML-отчёт по заданию выгрузки', async () => {
    const { names, revoke } = mockDownload();
    api.downloadCadMaskIfcReport.mockResolvedValue({ data: new Blob(['<html></html>']) });
    show(VERIFIED);
    expect(await screen.findByText('Профиль IFC: ReferenceView_V1.2 (Москва)')).toBeInTheDocument();
    expect(screen.getByText('Проверка RV 1.2 пройдена')).toBeInTheDocument();
    expect(
      screen.getByText('Внешние проверки не пройдены. Файл не готов к сдаче.'),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Скачать отчёт проверки' }));
    await waitFor(() => expect(names).toEqual(['quantor-ifc-report-p1.html']));
    expect(api.downloadCadMaskIfcReport).toHaveBeenCalledWith({
      throwOnError: true,
      parseAs: 'blob',
      path: { project_id: 'p1', job_id: 'job-1' },
    });
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(revoke).toHaveBeenCalledWith('blob:1');
  });

  it('для CoordinationView показывает несовпадение профиля и доступный отчёт', async () => {
    show(withVerification({ status: 'succeeded', report_ready: true }, 'CoordinationView'));
    expect(await screen.findByText('Профиль IFC: CoordinationView')).toBeInTheDocument();
    expect(
      screen.getByText('Проверка завершена: профиль не ReferenceView_V1.2'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Скачать отчёт проверки' })).toBeEnabled();
  });

  it('опрашивает проверку до результата и не блокирует скачивание IFC', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.readCadMaskIfc
      .mockResolvedValueOnce({ data: withVerification({ status: 'queued' }) })
      .mockResolvedValueOnce({ data: withVerification({ status: 'running' }) });
    show(
      withVerification({
        status: 'succeeded',
        issues: ['Замечание'],
        disallowed_entities: ['IfcProxy'],
        schema_issues: ['Ошибка схемы'],
        report_ready: true,
      }),
    );
    expect(await screen.findByText('Проверка IFC в очереди…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
    await act(() => vi.advanceTimersByTimeAsync(MASK_IFC_POLL_MS));
    expect(await screen.findByText('Проверка IFC выполняется…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Подготовить заново' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Скачать отчёт проверки' })).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(MASK_IFC_POLL_MS));
    expect(await screen.findByText('Проверка выявила замечания (3)')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Скачать отчёт проверки' })).toBeEnabled();
    await act(() => vi.advanceTimersByTimeAsync(MASK_IFC_POLL_MS * 2));
    expect(api.readCadMaskIfc).toHaveBeenCalledTimes(3);
  });

  it('раскрывает замечания по категориям и ограничивает каждую первыми десятью строками', async () => {
    const issues = Array.from({ length: 12 }, (_, index) => `Замечание ${index + 1}`);
    show(
      withVerification({
        status: 'succeeded',
        issues,
        disallowed_entities: ['IfcProxy'],
        schema_issues: ['Ошибка схемы'],
        report_ready: true,
      }),
    );
    const summary = await screen.findByText('Список замечаний: 14', {
      selector: 'details > summary',
    });
    expect(screen.getByText('Проверка выявила замечания (14)')).toBeVisible();
    expect(screen.getByText('Замечания модели: 12')).not.toBeVisible();
    fireEvent.click(summary);
    expect(screen.getByText('Замечания модели: 12')).toBeVisible();
    const rows = (name: string) =>
      within(screen.getByRole('list', { name }))
        .getAllByRole('listitem')
        .map((item) => item.textContent);
    expect(rows('Замечания модели')).toEqual(issues.slice(0, 10));
    expect(screen.getByText('… и ещё 2')).toBeVisible();
    expect(rows('Запрещённые сущности')).toEqual(['IfcProxy']);
    expect(rows('Ошибки схемы')).toEqual(['Ошибка схемы']);
    fireEvent.click(summary);
    expect(screen.getByText('… и ещё 2')).not.toBeVisible();
  });

  it('при сбое проверки предупреждает и оставляет скачивание IFC доступным', async () => {
    show(withVerification({ status: 'failed', error_message: 'Истекло время ожидания' }));
    expect(
      await screen.findByText('Проверка IFC не выполнена: Истекло время ожидания'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Скачать отчёт проверки' })).toBeNull();
  });

  it('показывает ошибку скачивания отчёта и позволяет повторить попытку', async () => {
    const { names } = mockDownload();
    api.downloadCadMaskIfcReport
      .mockRejectedValueOnce({ detail: { code: 'CAD_RESULT_NOT_READY' } })
      .mockResolvedValueOnce({ data: new Blob(['<html></html>']) });
    show(withVerification({ status: 'succeeded', report_ready: true }));
    const button = await screen.findByRole('button', { name: 'Скачать отчёт проверки' });
    fireEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('Результат расчёта ещё не готов.');
    expect(button).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
    fireEvent.click(button);
    await waitFor(() => expect(names).toEqual(['quantor-ifc-report-p1.html']));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('по умолчанию берёт том, открытый отдельно, и замечает обновлённые контуры', async () => {
    show(READY, [state('b'), state('c')], 'c');
    expect(await screen.findByText(/Контуры обновились после выгрузки/)).toBeInTheDocument();
    const volumes = screen.getByRole('combobox', { name: 'Том' });
    expect(volumes).toHaveValue('c');
    fireEvent.change(volumes, { target: { value: 'b' } });
    await waitFor(() => expect(api.readCadMaskIfc).toHaveBeenCalledWith(asked('b', 'building')));
  });

  it.each([
    [null, 'building'],
    ['a', 'volume'],
  ] as const)('открыт отдельно: %s - система по умолчанию %s', async (solo, frame) => {
    show(null, [state('a', ['building', 'volume'])], solo);
    expect(frameSelect()).toHaveValue(frame);
    await waitFor(() => expect(api.readCadMaskIfc).toHaveBeenCalledWith(asked('a', frame)));
    expect(api.readCadMaskIfc).toHaveBeenCalledTimes(1);
  });

  it.each([
    { revision_id: 'x' },
    { masks_job_id: 'past' },
    { frame: 'volume' as const },
    { beams_m3: null },
  ])('другая версия или система %o не выдаётся за текущую', async (consequence) => {
    show(ready(consequence));
    expect(await screen.findByRole('button', { name: 'Обновить IFC' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Скачать IFC' })).toBeNull();
    expect(screen.queryByText(/Видов в файле/)).toBeNull();
  });

  it.each([
    ['контуров', { source: { ...source('a'), jobId: 'masks-new' } }, /Контуры обновились/],
    [
      'сетки',
      { volume: { ...volume('a', ['building']), gridReleaseId: 'release-2' } },
      /Сетка здания у файла и у модели на экране разная/,
    ],
  ] as const)(
    'при обновлении %s скрывает оба скачивания и результат прежней проверки',
    async (_, changes, reason) => {
      api.readCadMaskIfc.mockResolvedValue({ data: VERIFIED });
      const view = wrap(<Host projectId="p1" volumes={[state('a')]} solo={null} />);
      expect(await screen.findByText('Проверка RV 1.2 пройдена')).toBeVisible();
      expect(screen.getByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
      expect(screen.getByRole('button', { name: 'Скачать отчёт проверки' })).toBeEnabled();

      view.rerender(
        <Host projectId="p1" volumes={[state('a', ['building'], changes)]} solo={null} />,
      );
      expect(screen.getByText('Файл устарел')).toBeVisible();
      expect(screen.getByRole('list', { name: 'Почему файл устарел' })).toHaveTextContent(reason);
      expect(screen.getByRole('button', { name: 'Обновить IFC' })).toBeEnabled();
      expect(screen.queryByRole('button', { name: 'Скачать IFC' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Скачать отчёт проверки' })).toBeNull();
      expect(screen.queryByText('Проверка RV 1.2 пройдена')).toBeNull();
      expect(screen.queryByText(/Внешние проверки/)).toBeNull();
    },
  );

  it('считает этажи по системам координат и отключает подготовку при выборе пустого тома', async () => {
    show(null, [state('a', ['building', 'volume', 'building']), state('b', [])]);
    const frames = frameSelect();
    expect(within(frames).getByRole('option', { name: 'Сетка здания · 2 эт.' })).toHaveValue(
      'building',
    );
    expect(within(frames).getByRole('option', { name: 'Свои оси тома · 1 эт.' })).toHaveValue(
      'volume',
    );
    fireEvent.change(frames, { target: { value: 'volume' } });
    expect(frames).toHaveValue('volume');
    await waitFor(() => expect(api.readCadMaskIfc).toHaveBeenCalledWith(asked('a', 'volume')));

    fireEvent.change(screen.getByRole('combobox', { name: 'Том' }), { target: { value: 'b' } });
    expect(screen.queryByRole('combobox', { name: 'Система координат' })).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent(
      'В модели тома нет конструкций для выгрузки.',
    );
    expect(screen.getByRole('button', { name: 'Подготовить IFC' })).toBeDisabled();
  });

  it('смена системы не показывает файл прежней', async () => {
    api.readCadMaskIfc.mockImplementation(({ query }: { query: { frame: SheetFrame } }) =>
      Promise.resolve({ data: query.frame === 'building' ? READY : null }),
    );
    wrap(<Host projectId="p1" volumes={[state('a', ['building', 'volume'])]} solo={null} />);
    await screen.findByRole('button', { name: 'Скачать IFC' });
    fireEvent.change(frameSelect(), { target: { value: 'volume' } });
    expect(screen.queryByRole('button', { name: 'Скачать IFC' })).toBeNull();
    const button = await screen.findByRole('button', { name: 'Подготовить IFC' });
    await waitFor(() => expect(button).toBeEnabled());
    expect(screen.queryByRole('button', { name: 'Скачать IFC' })).toBeNull();
    fireEvent.click(button);
    await waitFor(() =>
      expect(api.createCadMaskIfc).toHaveBeenCalledWith(
        expect.objectContaining({ body: { revision_id: 'a', frame: 'volume' } }),
      ),
    );
  });

  it.each([
    ['грузится', { volume: null, loading: true }, /Собираем модель тома/],
    ['не построена', { volume: null, error: new Error('нет') }, /Модель тома не построена/],
    ['пуста', { volume: volume('a', []) }, /нет конструкций для выгрузки/],
    [
      'пуста, причины не указаны',
      { volume: volume('a', [], [excludedView(12)]) },
      /нет конструкций/,
    ],
  ] as const)('модель тома %s: ставить нечего, причина названа', (_, changes, reason) => {
    show(READY, [state('a', [], changes)]);
    expect(screen.getByRole('button', { name: 'Подготовить IFC' })).toBeDisabled();
    expect(screen.getByRole('status')).toHaveTextContent(reason);
    expect(screen.queryByRole('list', { name: 'Сводка не вошедших' })).toBeNull();
    expect(screen.queryByRole('list', { name: 'Почему том не построен', hidden: true })).toBeNull();
    expect(document.querySelector('details')).toBeNull();
    expect(api.readCadMaskIfc).not.toHaveBeenCalled();
  });

  it('для пустого тома показывает счётчики причин без запроса IFC', () => {
    const views = [
      excludedView(1, 'Нет сетки осей'),
      excludedView(2, 'Нет сетки осей', 'Нет отметки'),
    ];
    show(null, [state('a', [], { volume: volume('a', [], views) })]);
    expect(screen.getByRole('button', { name: 'Подготовить IFC' })).toBeDisabled();
    expect(screen.getByRole('status')).toHaveTextContent(
      'В модели тома нет конструкций для выгрузки.',
    );
    const summary = screen.getByRole('list', { name: 'Сводка не вошедших' });
    expect(summary).toBeVisible();
    const rows = within(summary).getAllByRole('listitem');
    expect(rows.map((row) => row.textContent)).toEqual(['Сетка осей: 2', 'Отметки: 1']);
    expect(screen.getByText('Причины исключения: 2')).toBeVisible();
    expect(api.readCadMaskIfc).not.toHaveBeenCalled();
  });

  it('объединяет несколько причин одного вида в одной строке', () => {
    const rows = openExclusions([excludedView(12, 'причина А', 'причина Б')]);
    expect(rows).toEqual(['Лист 12.1: причина А; причина Б']);
  });

  it.each([15, 37])('показывает первые 15 из %i исключённых видов', (length) => {
    const views = Array.from({ length }, (_, i) => excludedView(i + 1, 'Нет плана'));
    const rows = openExclusions(views);
    expect(rows).toEqual(views.slice(0, 15).map(({ key }) => `Лист ${key}: Нет плана`));
    if (length === 15) expect(screen.queryByText(/… и ещё/)).toBeNull();
    else expect(screen.getByText('… и ещё 22')).toBeVisible();
  });

  it('не показывает список причин, если в томе есть конструкции и исключённый вид', async () => {
    const model = volume('a', ['building'], [excludedView(2, 'Нет сетки осей')]);
    show(null, [state('a', ['building'], { volume: model })]);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Подготовить IFC' })).toBeEnabled(),
    );
    expect(screen.queryByRole('list', { name: 'Почему том не построен', hidden: true })).toBeNull();
  });

  it.each([
    ['building', 'release-0', true],
    ['building', RELEASE, false],
    ['volume', 'release-0', true],
    ['volume', RELEASE, false],
    // Файл сделан, когда сетки не было: теперь часть видов могла на неё сесть.
    ['volume', null, true],
  ] as const)('файл в системе %s от выпуска %s: предупреждение %s', async (frame, id, warned) => {
    show(ready({ frame, grid_release_id: id }), [state('a', [frame])]);
    await screen.findByRole('button', { name: warned ? 'Обновить IFC' : 'Подготовить заново' });
    expect(screen.queryAllByRole('button', { name: 'Скачать IFC' })).toHaveLength(warned ? 0 : 1);
    expect(screen.queryAllByText(/Сетка здания у файла и у модели на экране разная/)).toHaveLength(
      warned ? 1 : 0,
    );
  });

  it.each([
    ['failed', 'Выгружать нечего', 'Выгружать нечего'],
    ['failed', null, 'Выгрузка не удалась'],
    ['cancelled', null, 'Выгрузка отменена'],
  ] as const)('состояние %s (%s): причина и прежний файл на месте', async (status, text, seen) => {
    show({ ...READY, status, error_message: text });
    expect(await screen.findByRole('alert')).toHaveTextContent(seen);
    expect(screen.getByRole('button', { name: 'Скачать IFC' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Подготовить заново' })).toBeEnabled();
  });

  it('новая постановка убирает старую ошибку скачивания', async () => {
    api.downloadCadMaskIfc.mockRejectedValue(new Error('обрыв'));
    api.createCadMaskIfc.mockResolvedValue({ data: { ...READY, status: 'queued' } });
    show(READY);
    fireEvent.click(await screen.findByRole('button', { name: 'Скачать IFC' }));
    await screen.findByRole('alert');
    fireEvent.click(screen.getByRole('button', { name: 'Подготовить заново' }));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  });

  it('ответ постановки потерян, но задание появилось: ошибка не висит у готового файла', async () => {
    api.createCadMaskIfc.mockRejectedValue(new Error('обрыв'));
    show(null);
    const button = await screen.findByRole('button', { name: 'Подготовить IFC' });
    await waitFor(() => expect(button).toBeEnabled());
    api.readCadMaskIfc.mockResolvedValue({ data: READY });
    fireEvent.click(button);
    await screen.findByRole('button', { name: 'Скачать IFC' });
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent('Файл готов');
  });

  it('постановка не дошла: ошибка видна', async () => {
    api.createCadMaskIfc.mockRejectedValue(new Error('обрыв'));
    show(READY);
    fireEvent.click(await screen.findByRole('button', { name: 'Подготовить заново' }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it('скачивает файл под именем с пометкой впереди', async () => {
    const named = { ...READY.file.report, filename: 'КР1.PDF' };
    expect(maskIfcFileName(named)).toBe('Предварительно, не принято — КР1.ifc');
    expect(maskIfcFileName({ ...named, frame: 'volume' })).toBe(
      'Предварительно, не принято — КР1, свои оси.ifc',
    );
    api.downloadCadMaskIfc.mockResolvedValue({ data: new Blob(['ISO']) });
    const { names } = mockDownload();
    show(READY);
    fireEvent.click(await screen.findByRole('button', { name: 'Скачать IFC' }));
    await waitFor(() => expect(names).toEqual(['Предварительно, не принято — Том a.ifc']));
    expect(api.downloadCadMaskIfc).toHaveBeenCalledWith(
      expect.objectContaining({ path: { project_id: 'p1', job_id: 'job-1' } }),
    );
  });
});

describe('IFC черновика в панели «Скачать модель»', () => {
  const building = (ids: readonly string[] = ['a']) =>
    wrap(
      <SheetBuilding
        projectId="p1"
        sources={ids.map(source)}
        solo={null}
        onSolo={vi.fn()}
        onOpen={vi.fn()}
      />,
    );

  const toggle = () => fireEvent.click(screen.getByRole('button', { name: 'Скачать модель' }));

  it('без выключателя выгрузки скачивать нечего', () => {
    flags.value = { 'cad.export': true };
    building();
    expect(screen.queryByRole('button', { name: 'Скачать модель' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Черновик в IFC' })).toBeNull();
  });

  it('с выключателем панель открывает выгрузку тома', async () => {
    flags.value = { 'cad.export': true, 'cad.ifc_export': true };
    api.readCadMaskIfc.mockResolvedValue({ data: null });
    building();
    toggle();
    // Модель тома в этом тесте не приходит: панель получает её от той же загрузки, что и сцена.
    const draft = within(await screen.findByRole('region', { name: 'Черновик в IFC' }));
    expect(draft.getByRole('button', { name: 'Подготовить IFC' })).toBeDisabled();
    expect(screen.getByText(/Собираем модель тома/)).toBeInTheDocument();
  });

  it('выбранный том остаётся после закрытия панели', async () => {
    flags.value = { 'cad.export': true, 'cad.ifc_export': true };
    building(['a', 'b']);
    toggle();
    fireEvent.change(screen.getByRole('combobox', { name: 'Том' }), { target: { value: 'b' } });
    toggle();
    expect(screen.queryByRole('combobox', { name: 'Том' })).toBeNull();
    toggle();
    expect(screen.getByRole('combobox', { name: 'Том' })).toHaveValue('b');
  });
});
