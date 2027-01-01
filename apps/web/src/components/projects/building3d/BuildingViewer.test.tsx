import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { floorKey } from '@/lib/cad/building3d-geometry';
import { sheetPlaces } from '@/lib/cad/sheet-places';
import { testFloor, testFloors, testGroup, testSheet } from '@/lib/overview/test-floors';

import { BuildingViewer, type IBuildingViewerSelection } from './BuildingViewer';
import { BuildingChromeContext, type IBuildingChrome } from './shell/building-chrome';

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readCadBuilding3D: vi.fn(),
  readCadJob: vi.fn(),
  readCadConstructions: vi.fn(),
  readMeta: vi.fn(),
  readTenderBuildingLayers: vi.fn(),
  readTenderCalcView: vi.fn(),
}));

// WebGL в jsdom нет: холст и подробный вид - подставки.
vi.mock('./BuildingViewerCanvas', () => ({
  BuildingViewerCanvas: ({
    selectedKey,
    allGroups,
    exploded,
    wallsHidden,
    measuring,
    onSelect,
    onOpenDetail,
  }: {
    selectedKey: string | null;
    allGroups: unknown[] | null;
    exploded: boolean;
    wallsHidden: boolean;
    measuring: boolean;
    onSelect: (key: string | null) => void;
    onOpenDetail: (key: string) => void;
  }) => (
    <div
      data-testid="canvas"
      data-selected={selectedKey ?? ''}
      data-all={String(allGroups !== null)}
      data-exploded={String(exploded)}
      data-walls-hidden={String(wallsHidden)}
      data-measuring={String(measuring)}
    >
      <button type="button" onClick={() => onSelect(null)}>
        снять выбор этажа
      </button>
      <button type="button" onClick={() => onSelect('j1:0:0')}>
        щелчок по этажу
      </button>
      <button type="button" onClick={() => onOpenDetail('j1:0:0')}>
        двойной щелчок по этажу
      </button>
    </div>
  ),
}));
vi.mock('@/components/workspace/cad/floor3d/CadFloor3dLazy', () => ({
  CadFloor3dLazy: ({ readOnly }: { readOnly?: boolean }) => (
    <div data-testid="floor3d" data-readonly={String(readOnly)} />
  ),
}));

const wall = {
  id: 'w1',
  kind: 'masonry' as const,
  shell: [
    [0, 0],
    [1000, 0],
    [1000, 200],
    [0, 200],
  ],
};

const EMPTY_CONSTRUCTIONS = {
  constructions: [],
  totals: [],
  warnings: [],
  summary: {
    door_openings_without_host: 0,
    height_missing_count: 0,
    thickness_check_count: 0,
    total_count: 1,
    unaccounted_gap_openings: 0,
  },
};

const floor = (
  patch: Partial<client.CadBuilding3dFloorRead> = {},
): client.CadBuilding3dFloorRead => ({
  job_id: 'j1',
  revision_id: 'r1',
  document_id: 'd1',
  page_index: 0,
  view: 0,
  label: '1 этаж',
  elevation_known: true,
  base_z_mm: 0,
  floor_z_mm: 0,
  floor_height_mm: 3000,
  floor_height_known: true,
  slab_thickness_mm: 200,
  slab_thickness_known: false,
  outline: [
    [0, 0],
    [10000, 0],
    [10000, 6000],
    [0, 6000],
  ],
  outline_source: 'slab',
  bbox: null,
  corps: '9',
  section: '3',
  group_key: 'k9s3',
  group_label: 'К9 · С3',
  offset_mm: [0, 0],
  alignment: 'reference',
  alignment_axes: [],
  alignment_message: null,
  walls: [wall, { ...wall, id: 'w2', kind: 'monolith_wall' }],
  ...patch,
});

const CHROME: IBuildingChrome = {
  places: new Map(),
  progress: null,
  onOpenSheet: null,
  masksUnverified: false,
  volumesHref: null,
  picker: null,
  menu: null,
  snapshotOf: null,
};

const mount = (
  selection: IBuildingViewerSelection,
  onSelectionChange = vi.fn(),
  chrome: Partial<IBuildingChrome> = {},
  onOpenSheet = vi.fn(),
  mep = false,
) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <BuildingChromeContext value={{ ...CHROME, ...chrome }}>
        <BuildingViewer
          projectId="p1"
          mep={mep}
          selection={selection}
          onSelectionChange={onSelectionChange}
          onOpenSheet={onOpenSheet}
        />
      </BuildingChromeContext>
    </QueryClientProvider>,
  );
  return onSelectionChange;
};

/** Пункт «Настроить модель» лежит в меню «Ещё». */
const openSetup = async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'Ещё по зданию' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Настроить модель' }));
  return screen.getByRole('region', { name: 'Настроить модель' });
};

const NOTHING: IBuildingViewerSelection = { group: null, floor: null, detail: false };

beforeEach(() => {
  vi.mocked(client.readCadBuilding3D).mockResolvedValue({
    data: {
      floors: [
        floor(),
        floor({ job_id: 'j2', label: '2 этаж', base_z_mm: 3000 }),
        floor({ job_id: 'j3', label: 'Кровля', elevation_known: false }),
      ],
      groups: [{ key: 'k9s3', label: 'К9 · С3', floor_count: 3 }],
      warnings: [],
    },
  } as never);
  vi.mocked(client.readCadJob).mockResolvedValue({
    data: {
      job_id: 'j1',
      revision_id: 'r1',
      result_attempt: 2,
      result_status: 'no_cad_review_required',
      pages: [],
    },
  } as never);
  vi.mocked(client.readCadConstructions).mockRejectedValue({
    detail: { code: 'CAD_WALLS_NOT_READY' },
  });
});

describe('Просмотрщик объекта', () => {
  it('запрашивает здание со стенами; ничего не выбрано - подсказка', async () => {
    mount(NOTHING);
    expect(await screen.findByText('Нажмите на этаж на модели или в списке')).toBeInTheDocument();
    expect(client.readCadBuilding3D).toHaveBeenCalledWith(
      expect.objectContaining({ path: { project_id: 'p1' }, query: { walls: true } }),
    );
  });

  it('этаж без отметки - в списке внизу с пометкой', async () => {
    mount(NOTHING);
    await screen.findByText('Кровля');
    const list = screen.getAllByRole('button').filter((row) => row.closest('ul') !== null);
    expect(list[list.length - 1]).toHaveTextContent('Кровля');
    expect(list[list.length - 1]).toHaveTextContent('отметка не определена');
  });

  it('выбор из списка идёт в адрес', async () => {
    const change = mount(NOTHING);
    fireEvent.click(await screen.findByRole('button', { name: /2 этаж/ }));
    expect(change).toHaveBeenCalledWith({
      ...NOTHING,
      floor: floorKey({ job_id: 'j2', page_index: 0, view: 0 }),
    });
  });

  it('панель этажа: типовая толщина плиты не «0», счёт конструкций по видам', async () => {
    mount({ ...NOTHING, floor: 'j1:0:0' });
    expect(
      await screen.findByText(/не определена, показана типовая \(0,2 м\)/),
    ).toBeInTheDocument();
    expect(screen.getByText('Монолит, конструкций').nextSibling).toHaveTextContent('1');
    expect(screen.getByText('Кладка, конструкций').nextSibling).toHaveTextContent('1');
    expect(await screen.findByText('Конструкции листа ещё не посчитаны.')).toBeInTheDocument();
  });

  it('панель объясняет, почему часть контуров не видна в 3D', async () => {
    vi.mocked(client.readCadBuilding3D).mockResolvedValue({
      data: {
        floors: [
          floor({
            walls: [
              { ...wall, height_pending: true },
              { ...wall, id: 'fr', kind: 'frame_partition', top_mm: 2500 },
            ],
          }),
        ],
        groups: [{ key: 'k9s3', label: 'К9 · С3', floor_count: 1 }],
        warnings: [],
      },
    } as never);
    mount({ ...NOTHING, floor: 'j1:0:0' });
    expect(await screen.findByText(/Участков стен без высоты: 1/)).toHaveTextContent(
      'не показаны в 3D',
    );
    expect(screen.getByText('Кладка, конструкций').nextSibling).toHaveTextContent('1');
    expect(screen.getByText('Перегородки ГКЛ, конструкций').nextSibling).toHaveTextContent('1');
  });

  it('панель копии типового листа: пометка, качество совмещения, высота по стопке, без итогов листа', async () => {
    vi.mocked(client.readCadBuilding3D).mockResolvedValue({
      data: {
        floors: [
          floor({ label: 'К9 · С3 · 5 эт. (по листу «5, 7 эт.»)' }),
          floor({
            label: 'К9 · С3 · 7 эт. (по листу «5, 7 эт.»)',
            base_z_mm: 6600,
            typical_of: 'К9 · С3 · 5, 7 эт.',
            alignment: 'axes',
            alignment_axes: ['3.1', '3.2', 'А'],
            alignment_rms_mm: 2.1,
            alignment_max_mm: 6,
            alignment_axes_common: 4,
            alignment_scale_permille: 0.4,
            floor_height_known: false,
            floor_height_source: 'derived_stack',
            floor_height_mm: 3300,
          }),
          floor({ job_id: 'j2', label: '8 эт.', base_z_mm: 9900 }),
        ],
        groups: [{ key: 'k9s3', label: 'К9 · С3', floor_count: 3 }],
        warnings: [],
      },
    } as never);
    mount({ ...NOTHING, floor: 'j1:0:0@6600' });
    expect(
      await screen.findByText(/Этаж показан по типовому листу «К9 · С3 · 5, 7 эт.»/),
    ).toBeInTheDocument();
    expect(screen.getByText('Качество совмещения').nextSibling).toHaveTextContent(
      'остаток 2,1 мм (до 6,0), согласных осей 3 из 4, наклон шкалы 0,40 ‰',
    );
    expect(screen.getByText('Высота этажа').nextSibling).toHaveTextContent(
      'не определена, показана по отметке следующего этажа (3,3 м)',
    );
    // Объёмы листа у копии не показываются: она в них не входит.
    expect(screen.queryByText('Конструкции листа ещё не посчитаны.')).toBeNull();
    // Светофор совмещения - в карточке: три оси - жёлтый. В списке его нет, пока этаж стоит на осях.
    const grade = screen.getByRole('img', { name: 'совмещение приблизительное', hidden: true });
    expect(screen.getByRole('region', { name: 'Этаж' })).toContainElement(grade);
  });

  it('«Конструкции»: «Разнести этажи» переключает режим холста, замер собирает этажи обратно', async () => {
    mount(NOTHING);
    await screen.findByTestId('canvas');
    fireEvent.click(screen.getByRole('button', { name: 'Конструкции' }));
    const explode = screen.getByRole('checkbox', { name: 'Разнести этажи' });
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-exploded', 'false');
    fireEvent.click(explode);
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-exploded', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Измерить' }));
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-exploded', 'false');
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-measuring', 'true');
    expect(screen.getByText('Отметьте на модели две точки')).toBeInTheDocument();
    expect(explode).toBeDisabled();
  });

  it('«Скрыть стены» в «Конструкциях» переключает режим холста', async () => {
    mount(NOTHING);
    await screen.findByTestId('canvas');
    fireEvent.click(screen.getByRole('button', { name: 'Конструкции' }));
    const box = screen.getByRole('checkbox', { name: 'Скрыть стены' });
    expect(box).not.toBeChecked();
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-walls-hidden', 'false');
    fireEvent.click(box);
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-walls-hidden', 'true');
    expect(box).toBeChecked();
    fireEvent.click(box);
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-walls-hidden', 'false');
  });

  it('карточка этажа: состояние листа, отметка, количества сервера под «На проверке», одна главная кнопка', async () => {
    vi.mocked(client.readCadConstructions).mockResolvedValue({
      data: {
        ...EMPTY_CONSTRUCTIONS,
        totals: [
          {
            kind: 'floor_slab',
            material: 'concrete',
            thickness_mm: 200,
            count: 1,
            length_m: null,
            wall_area_m2: null,
            volume_m3: 106.8,
          },
        ],
        summary: { ...EMPTY_CONSTRUCTIONS.summary, door_count: 32 },
      },
    } as never);
    const open = vi.fn();
    const places = sheetPlaces(testFloors([testGroup([testFloor(1, [testSheet(0, 'review')])])]));
    mount({ ...NOTHING, floor: 'j1:0:0' }, vi.fn(), { places }, open);
    const card = await screen.findByRole('region', { name: 'Этаж' });
    const review = await within(card).findByRole('region', { name: 'На проверке' });
    expect(review).toHaveTextContent('Плита 200 мм106,8 м³');
    expect(review).toHaveTextContent('Двери32 шт.');
    expect(within(card).getByRole('heading', { name: '1 этаж' })).toBeInTheDocument();
    expect(within(card).getByText('Проверить')).toBeInTheDocument();
    expect(within(card).getByText('Отметка 0,000')).toBeInTheDocument();
    // Лист не принят - одна пометка на модели; значок есть только у этажа, чей лист нашёлся.
    expect(screen.getByText('Не проверено человеком')).toBeInTheDocument();
    const rail = screen.getByRole('list', { name: 'Этажи' });
    expect(within(rail).getAllByRole('img', { name: 'Проверить' })).toHaveLength(3);
    fireEvent.click(within(card).getByRole('button', { name: 'Открыть план этажа' }));
    expect(open).toHaveBeenCalledWith(expect.objectContaining({ job_id: 'j1' }));
  });

  it('состояния листов не пришли - значков нет, количества не названы ни принятыми, ни на проверке', async () => {
    mount({ ...NOTHING, floor: 'j1:0:0' });
    await screen.findByTestId('canvas');
    expect(screen.queryByRole('img', { name: 'Проверить' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'На проверке' })).toBeNull();
  });

  it('«Не проверено человеком»: и пока состояние листов неизвестно; снимает только приёмка', async () => {
    mount(NOTHING);
    await screen.findByTestId('canvas');
    expect(screen.getByText('Не проверено человеком')).toBeInTheDocument();
    cleanup();

    const places = sheetPlaces(testFloors([testGroup([testFloor(1, [testSheet(0, 'done')])])]));
    mount(NOTHING, vi.fn(), { places });
    await screen.findByTestId('canvas');
    expect(screen.queryByText('Не проверено человеком')).toBeNull();
  });

  it('«Всё здание» снимает выбор; карточка здания - сколько листов принято и что проверить', async () => {
    const change = mount({ ...NOTHING, floor: 'j1:0:0' });
    await screen.findByTestId('canvas');
    fireEvent.click(
      within(screen.getByRole('toolbar', { name: 'Модель' })).getByRole('button', {
        name: 'Всё здание',
      }),
    );
    expect(change).toHaveBeenCalledWith(NOTHING);
    cleanup();

    const onOpenSheet = vi.fn();
    const next = testSheet(4, 'review');
    mount(NOTHING, vi.fn(), {
      progress: { done: 7, total: 9, review: 2, next },
      onOpenSheet,
      volumesHref: '/projects/p1/vor',
    });
    expect(await screen.findByText('Принято листов: 7 из 9')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Проверить, 2' }));
    expect(onOpenSheet).toHaveBeenCalledWith(next);
    expect(screen.getByRole('link', { name: 'Объёмы' })).toHaveAttribute(
      'href',
      '/projects/p1/vor',
    );
  });

  it('«Скачать модель»: без выбора - подсказка, у этажа - DXF', async () => {
    mount(NOTHING);
    await screen.findByTestId('canvas');
    fireEvent.click(screen.getByRole('button', { name: 'Скачать модель' }));
    expect(screen.getByText(/Чтобы скачать этаж в DXF/)).toBeInTheDocument();
    cleanup();
    mount({ ...NOTHING, floor: 'j1:0:0' });
    await screen.findByTestId('canvas');
    fireEvent.click(screen.getByRole('button', { name: 'Скачать модель' }));
    expect(await screen.findByRole('button', { name: 'Подготовить DXF' })).toBeInTheDocument();
  });

  it('двойной щелчок открывает подробный вид в адресе', async () => {
    const change = mount(NOTHING);
    fireEvent.click(await screen.findByRole('button', { name: 'двойной щелчок по этажу' }));
    expect(change).toHaveBeenCalledWith({ ...NOTHING, floor: 'j1:0:0', detail: true });
  });

  it('подробный вид: этаж только для чтения, «К зданию» снимает режим', async () => {
    const change = mount({ ...NOTHING, floor: 'j1:0:0', detail: true });
    expect(await screen.findByTestId('floor3d')).toHaveAttribute('data-readonly', 'true');
    expect(screen.queryByRole('toolbar', { name: 'Модель' })).toBeNull();
    expect(screen.queryByRole('checkbox', { name: 'Скрыть стены' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /К зданию/ }));
    expect(change).toHaveBeenCalledWith({ ...NOTHING, floor: 'j1:0:0', detail: false });
  });

  it('одно здание - в переключателе нет «Весь объект»', async () => {
    mount(NOTHING);
    await screen.findByTestId('canvas');
    expect(screen.queryByRole('option', { name: 'Весь объект' })).toBeNull();
  });

  it('холст снял выбор (повторный щелчок по этажу или в пустоту) - этаж уходит из адреса', async () => {
    const change = mount({ ...NOTHING, floor: 'j1:0:0' });
    fireEvent.click(await screen.findByRole('button', { name: 'снять выбор этажа' }));
    expect(change).toHaveBeenCalledWith(NOTHING);
  });

  it('Esc снимает выбор этажа', async () => {
    const change = mount({ ...NOTHING, floor: 'j1:0:0' });
    await screen.findByTestId('canvas');
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(change).toHaveBeenLastCalledWith(NOTHING);
  });

  it('Esc снимает выбор, даже когда фокус остался на переключателе корпуса', async () => {
    vi.mocked(client.readCadBuilding3D).mockResolvedValue({
      data: {
        floors: [floor(), floor({ job_id: 'k2', group_key: 'k2', group_label: 'К2 · С1' })],
        groups: [
          { key: 'k9s3', label: 'К9 · С3', floor_count: 1 },
          { key: 'k2', label: 'К2 · С1', floor_count: 1 },
        ],
        warnings: [],
      },
    } as never);
    const change = mount({ ...NOTHING, group: 'all', floor: 'j1:0:0' });
    const select = await screen.findByLabelText('Корпус');
    select.focus();
    fireEvent.keyDown(select, { key: 'Escape' });
    expect(change).toHaveBeenLastCalledWith({ ...NOTHING, group: 'all' });
  });

  it('на общем виде нет выбора конструкций: панели конструкции нет', async () => {
    mount({ ...NOTHING, floor: 'j1:0:0' });
    await screen.findByTestId('canvas');
    expect(screen.queryByRole('button', { name: 'Снять выбор' })).toBeNull();
  });
});

describe('Просмотрщик объекта: весь объект', () => {
  beforeEach(() => {
    vi.mocked(client.readCadBuilding3D).mockResolvedValue({
      data: {
        floors: [
          floor(),
          floor({
            job_id: 'k2',
            label: '1 этаж К2',
            group_key: 'k2',
            group_label: 'К2 · С1',
            corps: '2',
            section: '1',
          }),
        ],
        groups: [
          {
            key: 'k9s3',
            label: 'К9 · С3',
            floor_count: 1,
            aligned_count: 1,
            placement: 'reference',
          },
          {
            key: 'k2',
            label: 'К2 · С1',
            floor_count: 1,
            aligned_count: 1,
            placement: 'none',
            placement_message: 'нет общих осей с поставленными зданиями',
          },
        ],
        warnings: [
          { code: 'floor_missing', message: 'АР · лист 4 «План 4 этажа»: плана этажа нет в 3D.' },
        ],
        service_sheets: [
          {
            job_id: 's1',
            revision_id: 'r1',
            document_id: 'd1',
            page_index: 143,
            view: 1,
            label: 'АР · лист 144',
            reason: 'not_plan',
            message: 'АР · лист 144: не план этажа: по паспорту листа - разрез.',
          },
        ],
      },
    } as never);
  });

  it('по умолчанию открыт весь объект, в том числе по ссылке на этаж и с устаревшим корпусом', async () => {
    for (const selection of [
      NOTHING,
      { ...NOTHING, floor: 'j1:0:0' },
      { ...NOTHING, group: 'gone' },
    ]) {
      const view = mount(selection);
      expect(await screen.findByTestId('canvas')).toHaveAttribute('data-all', 'true');
      expect(screen.getByLabelText('Корпус')).toHaveValue('all');
      expect(view).not.toHaveBeenCalled();
      cleanup();
    }
  });

  it('«ВИС» без выбора открывает один корпус, весь объект - только по выбору', async () => {
    mount(NOTHING, vi.fn(), {}, vi.fn(), true);
    expect(await screen.findByTestId('canvas')).toHaveAttribute('data-all', 'false');
    expect(screen.getByLabelText('Корпус')).not.toHaveValue('all');
    cleanup();
    mount({ ...NOTHING, group: 'all' }, vi.fn(), {}, vi.fn(), true);
    expect(await screen.findByTestId('canvas')).toHaveAttribute('data-all', 'true');
  });

  it('в переключателе есть «Весь объект»; выбор корпуса уходит в адрес и сбрасывает этаж', async () => {
    const change = mount({ ...NOTHING, floor: 'j1:0:0' });
    const select = await screen.findByLabelText('Корпус');
    expect(screen.getByRole('option', { name: 'Весь объект' })).toBeInTheDocument();
    fireEvent.change(select, { target: { value: 'k2' } });
    expect(change).toHaveBeenCalledWith({ group: 'k2', floor: null, detail: false });
  });

  it('режим «Весь объект»: холст получает группы, не поставленный корпус назван с причиной', async () => {
    mount({ ...NOTHING, group: 'all' });
    const note = await screen.findByText(/Полупрозрачные корпуса не поставлены на объект/);
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-all', 'true');
    expect(screen.getByRole('list', { name: 'Этажи: К9 · С3' })).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Этажи: К2 · С1' })).toBeInTheDocument();
    // Пометка на модели ведёт туда, где причина и ручная привязка.
    fireEvent.click(note);
    const setup = screen.getByRole('region', { name: 'Настроить модель' });
    expect(within(setup).getByRole('region', { name: 'К2 · С1' })).toHaveTextContent(
      'Не поставлен на объект: нет общих осей с поставленными зданиями',
    );
    expect(within(setup).queryByRole('region', { name: 'К9 · С3' })).toBeNull();
  });

  it('обычный режим: пометки нет, холст без групп', async () => {
    mount({ ...NOTHING, group: 'k2' });
    expect(await screen.findByTestId('canvas')).toHaveAttribute('data-all', 'false');
    expect(screen.queryByText(/Полупрозрачные корпуса/)).toBeNull();
  });

  it('замечания сборки: чего нет в 3D и служебные листы', async () => {
    mount({ ...NOTHING, group: 'all' });
    expect(await screen.findByText('Не построено, 1')).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Не построено' })).toHaveTextContent(
      'плана этажа нет в 3D',
    );
    expect(screen.getByText('Служебные листы, 1: в здание не входят')).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Служебные листы' })).toHaveTextContent(
      'по паспорту листа - разрез',
    );
  });

  it('корпус, привязанный вручную, назван так в списке; без права записи кнопок привязки нет', async () => {
    vi.mocked(client.readCadBuilding3D).mockResolvedValue({
      data: {
        floors: [
          floor(),
          floor({
            job_id: 'k2',
            label: '1 этаж К2',
            group_key: 'k2',
            group_label: 'К2 · С1',
            corps: '2',
            section: '1',
          }),
        ],
        groups: [
          {
            key: 'k9s3',
            label: 'К9 · С3',
            floor_count: 1,
            aligned_count: 1,
            placement: 'reference',
          },
          {
            key: 'k2',
            label: 'К2 · С1',
            floor_count: 1,
            aligned_count: 1,
            placement: 'manual',
            site_pin_id: 'pin-1',
            placement_message: 'невязка 3 мм',
          },
        ],
        warnings: [],
      },
    } as never);
    mount({ ...NOTHING, group: 'all' });
    expect(await openSetup()).toHaveTextContent('Привязан вручную: невязка 3 мм');
    expect(screen.queryByText(/Полупрозрачные корпуса/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Снять привязку' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Привязать вручную' })).toBeNull();
  });

  it('выбор этажа в режиме сохраняет «all»', async () => {
    const change = mount({ ...NOTHING, group: 'all' });
    fireEvent.click(await screen.findByRole('button', { name: /1 этаж К2/ }));
    expect(change).toHaveBeenCalledWith(expect.objectContaining({ group: 'all', floor: 'k2:0:0' }));
  });
});

describe('Просмотрщик объекта: вкладка «ВИС (ЭОМ СС)»', () => {
  const layer = (id: string, discipline: string, system: string) => ({
    calc_id: id,
    version_id: `v-${id}`,
    discipline,
    system,
    title: id,
    number: 1,
    label: 'v1',
    view_keys: ['r1:0:0'],
  });

  beforeEach(() => {
    vi.mocked(client.readTenderCalcView).mockClear();
    vi.mocked(client.readMeta).mockResolvedValue({
      data: { features: { 'tender.exchange': true } },
    } as never);
    vi.mocked(client.readTenderBuildingLayers).mockResolvedValue({
      data: {
        layers: [
          layer('power', 'eom', 'power'),
          layer('fire', 'ss', 'ss_fire_alarm'),
          layer('vent', 'mech', 'ventilation'),
        ],
      },
    } as never);
    vi.mocked(client.readTenderCalcView).mockResolvedValue({
      data: { base_stale: false, polylines: [], elements: [] },
    } as never);
  });

  const mountMep = () => mount(NOTHING, vi.fn(), {}, vi.fn(), true);

  it('стены скрыты, грузятся только ЭОМ и СС', async () => {
    mountMep();
    await screen.findByTestId('canvas');
    // Модель открыта: панель сетей - по кнопке, а ход загрузки виден и без неё.
    expect(screen.queryByTestId('building-mep')).toBeNull();
    expect(await screen.findByText(/^Сети: загрузка \d+ %$/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Сети' }));
    expect(await screen.findByTestId('building-mep')).toBeInTheDocument();
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-walls-hidden', 'true');
    // Стенами на «ВИС» управляет одна галочка - «Архитектура».
    expect(screen.queryByRole('checkbox', { name: 'Скрыть стены' })).toBeNull();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Архитектура: стены' }));
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-walls-hidden', 'false');
    await vi.waitFor(() => expect(client.readTenderCalcView).toHaveBeenCalled());
    const versions = vi
      .mocked(client.readTenderCalcView)
      .mock.calls.map(([options]) => options.path.version_id);
    expect(new Set(versions)).toEqual(new Set(['v-power', 'v-fire']));
  });

  it('обычный вид: расчёты списком, стены видны, сети не грузятся сами', async () => {
    mount(NOTHING);
    await screen.findByTestId('canvas');
    fireEvent.click(screen.getByRole('button', { name: 'Конструкции' }));
    expect(await screen.findByRole('region', { name: 'Расчёты TENDER' })).toBeInTheDocument();
    expect(screen.queryByTestId('building-mep')).toBeNull();
    expect(screen.getByTestId('canvas')).toHaveAttribute('data-walls-hidden', 'false');
    expect(client.readTenderCalcView).not.toHaveBeenCalled();
  });
});
