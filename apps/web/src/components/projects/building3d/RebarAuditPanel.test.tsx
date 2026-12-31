import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ISheetVolumeState } from '@/lib/cad/sheet-building-queries';

import { RebarAuditPanel, type RebarAuditCell, type RebarAuditResponse } from './RebarAuditPanel';
import { NO_IFC_CHOICE, SheetBuildingIfc } from './SheetBuildingIfc';

const flags = vi.hoisted(() => ({ value: {} as Record<string, boolean> }));
const request = vi.fn<typeof fetch>();

vi.mock('@/lib/queries', async (original) => ({
  ...(await original<object>()),
  useFeatures: () => flags.value,
}));

const wrap = (node: ReactElement) =>
  render(<QueryClientProvider client={new QueryClient()}>{node}</QueryClientProvider>);

const cell = (changes: Partial<RebarAuditCell>): RebarAuditCell => ({
  cell_id: 'E1:x_top',
  area_m2: 1,
  status: 'green',
  reasons: ['Дефицит не выявлен'],
  as_prov_mm2_per_m: 1000,
  as_req_mm2_per_m: 500,
  as_min_mm2_per_m: 175,
  as_governing_mm2_per_m: 500,
  k_a: 2,
  punching_util: null,
  acrc1_mm: null,
  deficit_kg_m2: 0,
  constructive_excess_kg_m2: 0,
  economic_excess_kg_m2: 0,
  deficit_tonnes: 0,
  constructive_excess_tonnes: 0,
  economic_excess_tonnes: 0,
  ...changes,
});

const CSV = 'element_id,x,y,area_m2,mx,my,mxy\n1,0,0,1,10,10,0\n';
const JSON_TABLE = '[{"element_id":"КЭ1","x":0,"y":0,"area_m2":1,"mx":10,"my":10,"mxy":0}]';
const DISCLAIMER =
  'Предварительная проверка армирования. Не является расчётом несущей способности и не заменяет расчёт и подпись ответственного конструктора. Зелёный цвет означает, что дефицит не выявлен, а не что прочность обеспечена.';
const SCOPE =
  'Поперечная сила, acrc2, acrc3, длительная ползучесть и нелинейные прогибы не проверяются.';
const RESPONSE: RebarAuditResponse = {
  mode: 'mode_b_import',
  revision_id: 'r1',
  masks_job_id: 'masks-1',
  slab_global_id: 'slab-1',
  rules_version: 'rules-v1',
  core_version: 'core-v2',
  source_sha256: 'a'.repeat(64),
  software: 'SCAD++',
  software_version: '21.1',
  submission_ready: false,
  applied_gamma_f: 1,
  applied_gamma_b: 0.9,
  applied_a_mm: 35,
  legal_disclaimer: DISCLAIMER,
  not_checked_scope_note: SCOPE,
  worker_exit_code: 0,
  status: 'OK',
  issues: [],
  cells: [
    cell({ cell_id: 'green-1:x_top', economic_excess_kg_m2: 4, economic_excess_tonnes: 0.004 }),
    cell({
      cell_id: 'grey-1:x_top',
      status: 'grey',
      reasons: ['NO_DATA', 'Нет заложенной арматуры'],
      as_prov_mm2_per_m: null,
      as_req_mm2_per_m: null,
      as_min_mm2_per_m: null,
      as_governing_mm2_per_m: null,
      k_a: null,
    }),
    cell({
      cell_id: 'yellow-1:x_top',
      status: 'yellow',
      reasons: ['Изгиб: малый запас'],
      k_a: 1.05,
    }),
    cell({
      cell_id: 'red-1:x_top',
      status: 'red',
      reasons: [
        'Изгиб: alpha_m больше alpha_r, требуемая арматура не определена',
        'Продавливание: использование 1.200 больше 1',
        'Трещины: acrc1 = 0.400 мм больше 0.300 мм',
      ],
      as_req_mm2_per_m: null,
      as_governing_mm2_per_m: null,
      k_a: null,
      punching_util: 1.2,
      acrc1_mm: 0.4,
    }),
    cell({ cell_id: 'Э:1:y_top', constructive_excess_kg_m2: 3, constructive_excess_tonnes: 0.003 }),
    cell({ cell_id: 'Э:1:x_bot', economic_excess_kg_m2: 2, economic_excess_tonnes: 0.002 }),
    cell({
      cell_id: 'red-2:y_bot',
      status: 'red',
      reasons: ['Изгиб: риск хрупкого разрушения по сжатой зоне'],
    }),
  ],
  summary: {
    total_cells: 7,
    counts: { red: 2, yellow: 1, green: 3, grey: 1 },
    area_m2: { red: 2, yellow: 1, green: 3, grey: 1 },
    undefined_deficit_cells: 1,
    deficit_tonnes: 0,
    constructive_excess_tonnes: 0.003,
    economic_excess_tonnes: 0.006,
  },
};

const reply = (body: unknown, status = 200) =>
  request.mockResolvedValue(new Response(JSON.stringify(body), { status }));

const sentBody = (): unknown => {
  const body = request.mock.calls[0]?.[1]?.body;
  if (typeof body !== 'string') throw new Error('Ожидается тело JSON');
  return JSON.parse(body);
};

const send = () => fireEvent.click(screen.getByRole('button', { name: 'Проверить армирование' }));
const type = (name: string, value: string) =>
  fireEvent.change(screen.getByRole('textbox', { name }), { target: { value } });
const choose = (name: string, value: string) =>
  fireEvent.change(screen.getByRole('combobox', { name }), { target: { value } });

const LAYERS = [
  ['Верх X', ':x_top', '5,65', '1.35'],
  ['Верх Y', ':y_top', '2.2', '0,5'],
  ['Низ X', ':x_bot', '3,25', '0.25'],
  ['Низ Y', ':y_bot', '5,65', '0'],
] as const;
const MASKS = 'Задание масок (masks_job_id)';
const SLAB = 'GlobalId плиты (slab_global_id)';
const DEPTH = 'Расстояние до центра тяжести арматуры a, мм (не защитный слой!)';

const GAMMA = 'Коэффициент γf';

const fill = (gamma = '1') => {
  type('Или вставьте текст таблицы', CSV);
  type(MASKS, ' masks-1 ');
  type(SLAB, 'slab-1');
  choose('Программа', 'SCAD++');
  choose('Единица моментов', 'tm/m');
  choose('Единица координат', 'mm');
  choose('Класс бетона', 'B30');
  choose('Класс стали', 'A500C');
  type('Версия программы', '21.1');
  type('Правило знаков', 'Растяжение снизу — плюс');
  type('Местные оси', 'X вдоль буквенных осей');
  type('Сочетание нагрузок', 'РСН 1');
  type('Толщина плиты, мм', '200');
  type(DEPTH, '35');
  if (gamma) type(GAMMA, gamma);
  for (const [layer, , background, additional] of LAYERS) {
    type(`Фоновое: ${layer}`, background);
    type(`Дополнительное: ${layer}`, additional);
  }
};

const showPanel = () => wrap(<RebarAuditPanel projectId="p1" revisionId="r1" />);
const sendForSummary = () => {
  send();
  return screen.findByRole('region', { name: 'Сводка армирования' });
};

/** Показывает панель с готовым ответом сервера. */
const showResult = async (body: RebarAuditResponse = RESPONSE) => {
  reply(body);
  showPanel();
  fill();
  return sendForSummary();
};

const itemOf = (id: string): HTMLElement => {
  const item = screen.getByText(id).closest('li');
  if (item === null) throw new Error(`Нет ячейки ${id}`);
  return item;
};

beforeEach(() => {
  flags.value = {};
  request.mockReset();
  vi.stubGlobal('fetch', request);
});
afterEach(() => vi.unstubAllGlobals());

describe('флаг cad.rebar_audit', () => {
  // Модели тома нет: выгрузка не запрашивается, проверяется только подключение панели.
  const volumes: readonly ISheetVolumeState[] = [
    {
      source: { revisionId: 'r1', jobId: 'masks-1', filename: 'КР.pdf', name: 'КР' },
      volume: null,
      loading: false,
      error: null,
      retry: vi.fn(),
    },
  ];
  const showIfc = () =>
    wrap(
      <SheetBuildingIfc
        projectId="p1"
        volumes={volumes}
        solo={null}
        choice={NO_IFC_CHOICE}
        onChoice={vi.fn()}
      />,
    );

  const disabled: readonly Record<string, boolean>[] = [{}, { 'cad.rebar_audit': false }];
  it.each(disabled)('не монтирует панель при %o', (value) => {
    flags.value = value;
    showIfc();
    expect(screen.getByRole('region', { name: 'Черновик в IFC' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Светофор армирования' })).toBeNull();
    expect(screen.queryByText(/армирован/i)).toBeNull();
    expect(request).not.toHaveBeenCalled();
  });

  it('монтирует панель при включённом флаге', () => {
    flags.value = { 'cad.rebar_audit': true };
    showIfc();
    expect(screen.getByRole('region', { name: 'Светофор армирования' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: MASKS })).toHaveValue('masks-1');
    expect(screen.getByRole('textbox', { name: MASKS })).toHaveAttribute('readonly');
  });
});

describe('RebarAuditPanel', () => {
  it('держит дисклеймер и границы проверки на экране без кнопки закрытия', async () => {
    reply(RESPONSE);
    showPanel();
    const note = screen.getByRole('note', { name: 'Ограничения проверки' });
    expect(note).toHaveTextContent(DISCLAIMER);
    expect(note).toHaveTextContent(SCOPE);
    fill();
    await sendForSummary();
    expect(note).toBeVisible();
    expect(note).toHaveTextContent(DISCLAIMER);
    expect(note).toHaveTextContent(SCOPE);
    expect(within(note).queryByRole('button')).toBeNull();
    expect(screen.queryByRole('button', { name: /закрыть|скрыть/i })).toBeNull();
  });

  it('не отправляет форму с пустыми обязательными полями', () => {
    showPanel();
    send();
    expect(screen.getByRole('alert')).toHaveTextContent('Данные не отправлены');
    const version = screen.getByRole('textbox', { name: 'Версия программы' });
    expect(version).toBeInvalid();
    expect(version).toHaveAccessibleDescription('Заполните поле');
    expect(screen.getByRole('textbox', { name: MASKS })).toBeInvalid();
    expect(screen.getByRole('textbox', { name: SLAB })).toBeInvalid();
    expect(request).not.toHaveBeenCalled();
  });

  it('объясняет расстояние a и блокирует отправку без явного γf от 1 до 2', () => {
    showPanel();
    fill('');
    expect(screen.getByRole('textbox', { name: DEPTH })).toHaveAccessibleDescription(
      'в запас берите внутренний ряд: a = c + d₁ + d₂/2 (не защитный слой c)',
    );
    const gamma = screen.getByRole('textbox', { name: GAMMA });
    expect(gamma).toBeRequired();
    expect(gamma).toHaveValue('');
    expect(screen.getByText(/В усилиях не учтён γf/)).toBeVisible();
    for (const value of ['', '0,9', '2.1']) {
      type(GAMMA, value);
      send();
      expect(gamma).toBeInvalid();
      expect(screen.getByRole('alert')).toHaveTextContent('Проверьте поля: 1');
      expect(request).not.toHaveBeenCalled();
    }
  });

  it('проверяет метаданные, расстояние до арматуры и диапазон γf', () => {
    showPanel();
    fill();
    choose('Единица моментов', '');
    type(DEPTH, '200');
    type(GAMMA, '0');
    send();
    expect(screen.getByRole('alert')).toHaveTextContent('Проверьте поля: 3');
    expect(screen.getByRole('combobox', { name: 'Единица моментов' })).toBeInvalid();
    expect(request).not.toHaveBeenCalled();
  });

  it('отправляет только поля режима Б в JSON, переводит сумму из см²/м в мм²/м', async () => {
    await showResult();
    expect(request).toHaveBeenCalledTimes(1);
    const [url, init] = request.mock.calls[0]!;
    expect(String(url)).toMatch(/\/api\/v1\/projects\/p1\/rebar-audit\/mode-b$/);
    expect(init).toMatchObject({ method: 'POST', credentials: 'include' });
    expect(new Headers(init?.headers).get('Content-Type')).toBe('application/json');
    expect(sentBody()).toStrictEqual({
      mode: 'mode_b_import',
      provenance: { revision_id: 'r1', masks_job_id: 'masks-1', slab_global_id: 'slab-1' },
      slab: { h_mm: 200, a_mm: 35, concrete_grade: 'B30', steel_grade: 'A500C', gamma_b: 0.9 },
      provided_rebar: { x_top: 700, y_top: 270, x_bot: 350, y_bot: 565 },
      metadata: {
        software: 'SCAD++',
        software_version: '21.1',
        moment_unit: 'tm/m',
        coord_unit: 'mm',
        sign_convention: 'Растяжение снизу — плюс',
        local_axes: 'X вдоль буквенных осей',
        load_combination: 'РСН 1',
        includes_gamma_f: false,
      },
      file_format: 'csv',
      table_text: CSV,
      apply_gamma_f: 1,
    });
  });

  it('читает файл вместо текста, сохраняет BOM и не применяет γf повторно', async () => {
    reply(RESPONSE);
    showPanel();
    fill();
    type(GAMMA, '1,2');
    const table = '\uFEFF' + JSON_TABLE + '\r\n';
    const file = new File([table], 'усилия.JSON');
    fireEvent.change(screen.getByLabelText('Файл усилий, CSV или JSON'), {
      target: { files: [file] },
    });
    fireEvent.click(screen.getByRole('checkbox', { name: /γf учтён/ }));
    expect(screen.queryByRole('textbox', { name: 'Коэффициент γf' })).toBeNull();
    await sendForSummary();
    expect(sentBody()).toMatchObject({
      file_format: 'json',
      table_text: table,
      metadata: { includes_gamma_f: true },
    });
    expect(sentBody()).not.toHaveProperty('apply_gamma_f');
    fireEvent.click(screen.getByRole('checkbox', { name: /γf учтён/ }));
    expect(screen.getByRole('textbox', { name: GAMMA })).toHaveValue('');
  });

  it('учитывает выбор формата вставленного текста и явный коэффициент γf', async () => {
    reply({ ...RESPONSE, applied_gamma_f: 1.2 });
    showPanel();
    fill();
    choose('Формат вставленной таблицы', 'json');
    type('Или вставьте текст таблицы', JSON_TABLE);
    type(GAMMA, '1,2');
    const summary = await sendForSummary();
    expect(summary).toHaveTextContent('γf = 1,2 · γb = 0,9 · a = 35 мм');
    expect(sentBody()).toMatchObject({
      file_format: 'json',
      table_text: JSON_TABLE,
      metadata: { includes_gamma_f: false },
      apply_gamma_f: 1.2,
    });
  });

  it('переключает четыре слоя армирования', async () => {
    await showResult();
    const tabs = within(screen.getByRole('tablist', { name: 'Слои армирования' }));
    expect(tabs.getAllByRole('tab').map((tab) => tab.textContent)).toEqual(
      LAYERS.map(([name]) => name),
    );
    for (const [name, suffix] of LAYERS) {
      fireEvent.click(tabs.getByRole('tab', { name }));
      expect(tabs.getByRole('tab', { name })).toHaveAttribute('aria-selected', 'true');
      expect(tabs.getAllByRole('tab', { selected: true })).toHaveLength(1);
      const panel = within(screen.getByRole('tabpanel', { name }));
      for (const { cell_id } of RESPONSE.cells) {
        expect(panel.queryByText(cell_id) !== null).toBe(cell_id.endsWith(suffix));
      }
    }
  });

  it('сохраняет все ячейки при нестандартных именах, включая красную и серую', async () => {
    const cells = RESPONSE.cells.map((item) =>
      item.status === 'grey' || item.status === 'red'
        ? { ...item, cell_id: item.cell_id.replace(':', '/') }
        : item,
    );
    await showResult({ ...RESPONSE, cells });
    for (const [name] of LAYERS) {
      fireEvent.click(screen.getByRole('tab', { name }));
      const panel = within(screen.getByRole('tabpanel', { name }));
      expect(panel.getByText(/показаны все ячейки/)).toBeInTheDocument();
      for (const { cell_id } of cells) expect(panel.getByText(cell_id)).toBeInTheDocument();
    }
  });

  it('показывает статусы ячеек по важности, а серую не выдаёт за ноль или зелёную', async () => {
    await showResult();
    const list = screen.getByRole('list', { name: 'Ячейки слоя' });
    const ordered = ['red-1:x_top', 'yellow-1:x_top', 'grey-1:x_top', 'green-1:x_top'].map(itemOf);
    expect(within(list).getAllByRole('listitem')).toEqual(ordered);

    const red = itemOf('red-1:x_top');
    for (const text of ['Дефицит / критическое', 'продавливание', 'трещины', 'αm > αR']) {
      expect(within(red).getByText(text)).toBeInTheDocument();
    }
    expect(within(red).getByText('Дефицит не определён')).toBeInTheDocument();
    expect(within(itemOf('yellow-1:x_top')).getByText('Малый запас')).toBeInTheDocument();
    expect(itemOf('green-1:x_top')).toHaveTextContent('Дефицит не выявлен');
    expect(itemOf('green-1:x_top')).toHaveTextContent('Заложено 10 см²/м, требуется 5 см²/м');

    const grey = itemOf('grey-1:x_top');
    expect(within(grey).getByText('Не проверено')).toBeInTheDocument();
    expect(within(grey).getByText('NO_DATA')).toBeInTheDocument();
    expect(grey).toHaveTextContent('Нет заложенной арматуры');
    expect(grey).not.toHaveTextContent(/не выявлен|см²|кг|0/);

    fireEvent.click(screen.getByRole('tab', { name: 'Низ Y' }));
    expect(within(itemOf('red-2:y_bot')).getByText('ξ > ξR')).toBeInTheDocument();
  });

  it('отделяет массы от ВОР и не пишет ноль вместо неопределённого дефицита', async () => {
    const summary = await showResult();
    expect(summary).toHaveTextContent(
      'Отдельно от ВОР и объёмов (не входит в Measurement / ExpectedQuantity)',
    );
    expect(summary).toHaveTextContent('Дефицит не определён, ячеек: 1');
    expect(summary).not.toHaveTextContent(/(^|\D)0 т/);
    // 3 и 6 кг на 6 м² проверенных ячеек.
    expect(summary).toHaveTextContent('Конструктивный избыток0,5 кг/м² · 0,003 т');
    expect(summary).toHaveTextContent('Экономический избыток1 кг/м² · 0,006 т');
    expect(screen.getByText('Не для экспертизы')).toBeInTheDocument();
  });

  const noData = (status: 'HOLD' | 'IMPORT_REJECTED'): RebarAuditResponse => {
    const grey = status === 'HOLD' ? 1 : 0;
    return {
      ...RESPONSE,
      worker_exit_code: 1,
      status,
      issues: [grey ? 'Нет данных для проверки армирования' : 'Таблица усилий пуста'],
      cells: grey ? RESPONSE.cells.filter((item) => item.status === 'grey') : [],
      summary: {
        total_cells: grey,
        counts: { red: 0, yellow: 0, green: 0, grey },
        area_m2: { red: 0, yellow: 0, green: 0, grey },
        undefined_deficit_cells: 0,
        deficit_tonnes: 0,
        constructive_excess_tonnes: 0,
        economic_excess_tonnes: 0,
      },
    };
  };

  it('не показывает нулевые массы, когда ничего не проверено', async () => {
    const summary = await showResult(noData('HOLD'));
    expect(within(summary).getAllByText('Не определено')).toHaveLength(3);
    expect(screen.getByRole('alert')).toHaveTextContent('Нет данных для проверки армирования');
    expect(summary).not.toHaveTextContent('Дефицит не выявлен');
  });

  it('показывает источник отчёта и предупреждает о правке формы после проверки', async () => {
    await showResult();
    fireEvent.click(screen.getByText('Исходные данные проверки'));
    expect(screen.getByText(/rules-v1/)).toHaveTextContent('core-v2');
    expect(screen.getByText(/SHA-256/)).toHaveTextContent('a'.repeat(64));
    expect(screen.getByText(/код завершения/)).toHaveTextContent('OK · код завершения 0');
    expect(screen.queryByText(/Форма изменена/)).toBeNull();
    type('Толщина плиты, мм', '250');
    expect(screen.getByText(/Форма изменена/)).toBeInTheDocument();
  });

  it.each([
    ['отказ сервера', { detail: { code: 'X', message: 'Таблица усилий пуста' } }, 422, /пуста/],
    ['отказ импорта', noData('IMPORT_REJECTED'), 200, /Таблица отклонена.*пуста/],
    ['неполный ответ', { submission_ready: false, cells: [] }, 200, /не распознан/],
    [
      'лишнее поле ячейки',
      { ...RESPONSE, cells: [{ ...cell({}), layer: 'x_top' }] },
      200,
      /не распознан/,
    ],
    ['изменённое предупреждение', { ...RESPONSE, legal_disclaimer: 'OK' }, 200, /не распознан/],
    ['иной γf', { ...RESPONSE, applied_gamma_f: 1.1 }, 200, /не соответствует/],
    ['иной γb', { ...RESPONSE, applied_gamma_b: 1 }, 200, /не соответствует/],
    ['иное a', { ...RESPONSE, applied_a_mm: 15 }, 200, /не соответствует/],
    ['чужая плита', { ...RESPONSE, slab_global_id: 'slab-2' }, 200, /не соответствует/],
    ['submission_ready: true', { ...RESPONSE, submission_ready: true }, 200, /не распознан/],
  ] as const)('называет ошибку: %s', async (_name, body, status, text) => {
    reply(body, status);
    showPanel();
    fill();
    send();
    expect(await screen.findByRole('alert')).toHaveTextContent(text);
    expect(screen.queryByRole('region', { name: 'Сводка армирования' })).toBeNull();
    expect(screen.getByText('Не для экспертизы')).toBeInTheDocument();
  });
});
