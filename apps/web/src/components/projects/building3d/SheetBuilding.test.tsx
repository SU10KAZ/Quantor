import { client } from '@quantor/api-client/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { ScenePlan } from '@/lib/cad/building-viewer-geometry';
import type * as Scene from '@/lib/cad/building-viewer-scene';
import type { ISheetBuildingWire, ISheetSource, SheetFrame } from '@/lib/cad/sheet-building';

import { SheetBuilding } from './SheetBuilding';
import { storeyState } from './SheetBuildingStorey';

const scene = vi.hoisted(() => ({
  plan: null as ScenePlan | null,
  select: (() => undefined) as (key: string | null) => void,
  setExploded: vi.fn(),
  dispose: vi.fn(),
}));

// WebGL в jsdom нет: сцена запоминает последний план.
vi.mock('@/lib/cad/building-viewer-scene', () => ({
  createBuildingViewer: (_host: HTMLElement, options: Scene.IBuildingViewerOptions) => {
    scene.select = options.onSelect;
    return {
      setPlan: (plan: ScenePlan | null) => {
        scene.plan = plan;
      },
      setColors: vi.fn(),
      setStyle: vi.fn(),
      setMeasuring: vi.fn(),
      setExploded: scene.setExploded,
      fit: vi.fn(),
      dispose: scene.dispose,
    };
  },
}));

const upload = vi.hoisted(() => vi.fn());
vi.mock('./useSnapshotUpload', () => ({ useSnapshotUpload: upload }));

const source = (id: string): ISheetSource => ({
  revisionId: id,
  jobId: `job-${id}`,
  filename: `Том ${id}.pdf`,
  name: `Том ${id}`,
});

const model = (id: string, frame: SheetFrame = 'building'): ISheetBuildingWire => ({
  revision_id: id,
  job_id: `job-${id}`,
  note: 'Лестницы в модель не входят.',
  grid_release_id: 'g1',
  views_total: 9,
  views_seated: 7,
  views: [
    {
      view: '4',
      title: 'Плита на отм. +3,000',
      frame,
      frame_note: frame === 'volume' ? 'Марки осей только по одной стороне' : null,
      common_axes: [2, 2],
      residual_mm: 0,
    },
  ],
  floors: [
    {
      view: '4',
      frame,
      floor: 2,
      top_mm: 3000,
      slabs: [
        {
          shape: 's',
          kind: 'slab',
          top_mm: 3000,
          thickness_mm: 200,
          area_m2: 100,
          volume_m3: 20,
          holes: 0,
        },
      ],
      verticals: null,
      vertical_gaps: [
        { reason: 'Части разной высоты', count: 3, volume_gap_m3: 4.2 },
        { reason: 'Высота не подтверждена', count: 1, volume_gap_m3: null },
      ],
    },
  ],
  shapes_m: {
    s: [
      [
        [
          [0, 0],
          [10, 0],
          [10, 10],
        ],
      ],
    ],
  },
  verticals_m: {},
  excluded: { '4': ['Стена без высоты'], '7': ['край плиты не подтверждён, 118,4 м²'] },
  slabs_m3: 1234.5,
  verticals_m3: 67.8,
  volume_gap_m3: 4.2,
  omitted_zones: { count: 0, volume_m3: 0, without_volume: 0 },
  omitted_beams: { count: 5, volume_m3: 0, without_volume: 5 },
  omitted_capitals: { count: 5, volume_m3: 1.5, without_volume: 3 },
});

const beamModel = (id: string, frame: SheetFrame = 'building'): ISheetBuildingWire => {
  const data = model(id, frame);
  const floor = data.floors[0]!;
  const beam = {
    id: 'b',
    polygons_m: data.shapes_m.s!,
    top_mm: 2800,
    bottom_mm: 2400,
    width_mm: 400,
    height_mm: 600,
    volume_m3: 1.2,
    source: 'section',
  };
  return {
    ...data,
    beams_m3: 3.5,
    floors: [
      { ...floor, beams: [beam] },
      {
        ...floor,
        floor: 3,
        top_mm: 6000,
        slabs: [],
        beams: [{ ...beam, top_mm: 5800, bottom_mm: 5400, volume_m3: 2.3 }],
      },
    ],
    omitted_beams: { count: 2, volume_m3: 9, without_volume: 1 },
    split: {
      slabs_accepted_m3: 1234.5,
      slabs_review_m3: 0,
      verticals_accepted_m3: 0,
      verticals_review_m3: 67.8,
      beams_accepted_m3: 1.2,
      beams_review_m3: 2.3,
    },
  };
};

type Answer = () => Promise<unknown>;
let answers: Record<string, Answer>;

beforeEach(() => {
  scene.plan = null;
  scene.dispose.mockClear();
  scene.setExploded.mockClear();
  answers = {};
  vi.spyOn(client, 'get').mockImplementation(((options: { query: { revision_id: string } }) =>
    answers[options.query.revision_id]!().then((data) => ({ data }))) as never);
});
afterEach(() => vi.restoreAllMocks());

const show = (ids: readonly string[], solo: string | null = null) => {
  const onOpen = vi.fn();
  const onSolo = vi.fn();
  const queryClient = new QueryClient();
  const sources = ids.map(source);
  const ui = (next: string | null) => (
    <QueryClientProvider client={queryClient}>
      <SheetBuilding projectId="p1" sources={sources} solo={next} onSolo={onSolo} onOpen={onOpen} />
    </QueryClientProvider>
  );
  const view = render(ui(solo));
  return { ...view, onOpen, onSolo, reopen: (next: string | null) => view.rerender(ui(next)) };
};
const shownFloors = () =>
  scene.plan?.floors
    .map((item) => item.key)
    .filter((key) => scene.plan?.hidden?.get(key) !== 'all');
/** Тома, срез и слои - в панели «Конструкции». */
const openLayers = () => fireEvent.click(screen.getByRole('button', { name: 'Конструкции' }));
const row = (name: string) =>
  within(screen.getByRole('list', { name: 'Тома' }))
    .getByText(name)
    .closest('li')!;

it('тома появляются по мере готовности; ошибка одного не мешает остальным и повторяется отдельно', async () => {
  let finish: (data: unknown) => void = () => undefined;
  answers = {
    a: () => Promise.resolve(model('a')),
    b: () => new Promise((resolve) => (finish = resolve)),
    c: () => Promise.reject(new Error('сеть')),
  };
  show(['a', 'b', 'c']);
  openLayers();
  await waitFor(() => expect(shownFloors()).toEqual(['a:0']));
  expect(screen.getByRole('status')).toHaveTextContent('Загружено томов: 1 из 3');
  expect(within(row('Том b')).getByText('Загружаем…')).toBeVisible();
  expect(await within(row('Том c')).findByRole('alert')).toBeVisible();

  await act(async () => finish(model('b')));
  await waitFor(() => expect(shownFloors()).toEqual(['a:0', 'b:0']));
  expect(screen.queryByRole('status')).toBeNull();

  answers.c = () => Promise.resolve(model('c'));
  fireEvent.click(within(row('Том c')).getByRole('button', { name: 'Повторить' }));
  await waitFor(() => expect(shownFloors()).toEqual(['a:0', 'b:0', 'c:0']));
});

it('числа тома - из ответа сервера, одобрения на экране нет, уход освобождает сцену', async () => {
  answers = { a: () => Promise.resolve(model('a')) };
  const { unmount } = show(['a']);
  openLayers();
  expect(await screen.findByText('Виды на осях: 7 из 9')).toBeVisible();
  expect(screen.getByText(/Плиты 1\s234,5 м³ · стены и колонны 67,8 м³/)).toBeVisible();
  expect(screen.queryByRole('button', { name: /одобр|принять|утверд/i })).toBeNull();
  unmount();
  expect(scene.dispose).toHaveBeenCalledOnce();
});

it('нет ни одной вертикали - «не построены», а не 0 м³', async () => {
  answers = { a: () => Promise.resolve({ ...model('a'), verticals_m3: 0 }) };
  show(['a']);
  openLayers();
  expect(await screen.findByText(/стены и колонны не построены/)).toBeVisible();
});

it('балки в сводке и на этаже отделены от пропусков, фильтр не меняет объёмы', async () => {
  answers = { a: () => Promise.resolve(beamModel('a')) };
  show(['a']);
  await waitFor(() => expect(shownFloors()).toEqual(['a:0', 'a:1']));
  const card = within(screen.getByRole('region', { name: 'Всё здание' }));
  expect(card.getByRole('region', { name: 'Принято' })).toHaveTextContent('Балки1,2 м³');
  expect(card.getByRole('region', { name: 'На проверке' })).toHaveTextContent('Балки2,3 м³');
  expect(screen.getByText('Пропущено балок в томах КР · 2')).toBeVisible();
  fireEvent.click(screen.getByText('Не построено видов, 1'));
  expect(screen.getByText('1 шт., 9,0 м³, ещё 1 шт. без объёма')).toBeVisible();
  openLayers();
  expect(row('Том a')).toHaveTextContent('балки 3,5 м³');
  const beams = screen.getByRole('checkbox', { name: 'Балки' });
  expect(beams).toBeChecked();
  fireEvent.click(beams);
  await waitFor(() => expect(shownFloors()).toEqual(['a:0']));
  expect(scene.plan?.floors[0]?.maskBeams).toEqual([]);
  expect(row('Том a')).toHaveTextContent('балки 3,5 м³');
  fireEvent.click(beams);
  fireEvent.click(screen.getByRole('checkbox', { name: 'Плиты' }));
  await waitFor(() => expect(shownFloors()).toEqual(['a:0', 'a:1']));
  expect(scene.plan?.floors[0]?.levels).toEqual([]);
  expect(scene.plan?.floors[0]?.maskBeams?.[0]).toMatchObject({ top: 2.8, depth: 0.4 });
  act(() => scene.select('a:1'));
  const floor = screen.getByRole('region', { name: 'Этаж' });
  expect(floor).toHaveTextContent('Балки2,3 м³');
  fireEvent.click(within(floor).getByText('Подробнее'));
  expect(within(floor).getByText(/верх части \+5,800 м · низ \+5,400 м/)).toBeVisible();
});

it('балки тома в своих осях при разнесении, замере и выборе этажа', async () => {
  answers = { b: () => Promise.resolve(beamModel('b', 'volume')) };
  show(['b'], 'b');
  openLayers();
  await waitFor(() => expect(shownFloors()).toEqual(['b:0', 'b:1']));
  const explode = screen.getByRole('checkbox', { name: 'Разнести этажи' });
  fireEvent.click(explode);
  expect(scene.setExploded).toHaveBeenLastCalledWith(true);
  fireEvent.click(screen.getByRole('button', { name: 'Измерить' }));
  expect(scene.setExploded).toHaveBeenLastCalledWith(false);
  expect(explode).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Измерить' }));
  fireEvent.change(screen.getByRole('combobox', { name: 'Этаж' }), { target: { value: '3' } });
  await waitFor(() => expect(shownFloors()).toEqual(['b:1']));
  expect(scene.plan?.floors[1]?.maskBeams?.[0]).toMatchObject({ top: 5.8, depth: 0.4 });
  expect(explode).toBeDisabled();
});

it('единственный том без сетки открывается сразу, без пустой общей сцены', async () => {
  answers = { a: () => Promise.resolve(beamModel('a', 'volume')) };
  show(['a']);
  await waitFor(() => expect(scene.plan?.floors.length).toBeGreaterThan(0));
  expect(screen.getByText('Только Том a, в своих осях')).toBeVisible();
  openLayers();
  expect(screen.queryByText('Назад к зданию')).not.toBeInTheDocument();
});

it('том в своих осях виден рядом, открывается отдельно для замера', async () => {
  answers = {
    a: () => Promise.resolve(model('a')),
    b: () => Promise.resolve(model('b', 'volume')),
  };
  const { onSolo, reopen } = show(['a', 'b']);
  openLayers();
  await screen.findByText(/Не привязано к сетке здания видов: 1/);
  expect(screen.getByText('Марки осей только по одной стороне')).toBeVisible();
  await waitFor(() => expect(shownFloors()).toEqual(['a:0', 'b:0']));
  expect(scene.plan?.labels[1]?.note).toMatch(/Отдельно/);
  expect(within(row('Том b')).getByRole('checkbox')).toBeChecked();
  expect(screen.queryByRole('button', { name: 'Измерить' })).toBeNull();
  expect(upload.mock.lastCall?.[1]).toBeNull();
  fireEvent.click(within(row('Том b')).getByRole('checkbox'));
  await waitFor(() => expect(shownFloors()).toEqual(['a:0']));
  fireEvent.click(within(row('Том b')).getByRole('button', { name: 'Открыть отдельно' }));
  expect(onSolo).toHaveBeenCalledWith('b');

  reopen('b');
  await waitFor(() => expect(scene.plan?.floors.map((item) => item.key)).toEqual(['b:0']));
  expect(screen.getByText('Только Том b, в своих осях')).toBeVisible();
});

it('том на другом выпуске сетки здания показан отдельно в общей сцене', async () => {
  answers = {
    a: () => Promise.resolve(model('a')),
    b: () => Promise.resolve({ ...model('b'), grid_release_id: 'g0' }),
    c: () => Promise.resolve(model('c')),
  };
  show(['a', 'b', 'c']);
  openLayers();
  expect(await within(row('Том b')).findByText(/другом выпуске сетки здания/)).toBeVisible();
  expect(within(row('Том b')).getByRole('checkbox')).toBeChecked();
  await waitFor(() => expect(shownFloors()).toEqual(['a:0', 'b:0', 'c:0']));
  expect(scene.plan?.labels[1]?.note).toMatch(/другая сетка/);
  expect(scene.plan?.labels[1]?.x).not.toEqual(scene.plan?.labels[0]?.x);
  expect(scene.plan?.labels[2]?.x).toEqual(scene.plan?.labels[0]?.x);
});

it('том, виды конструкций и срез выключают тела; «Показать всё» возвращает', async () => {
  answers = {
    a: () => Promise.resolve(model('a')),
    b: () => Promise.resolve(model('b')),
  };
  show(['a', 'b']);
  openLayers();
  await waitFor(() => expect(shownFloors()).toEqual(['a:0', 'b:0']));
  fireEvent.click(within(row('Том a')).getByRole('checkbox'));
  await waitFor(() => expect(shownFloors()).toEqual(['b:0']));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Плиты' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Показать всё' }));
  await waitFor(() => expect(shownFloors()).toEqual(['a:0', 'b:0']));
});

it('«Не построено» называет лист и причину, «Не нарисовано» - числа без выдуманных нулей', async () => {
  answers = { a: () => Promise.resolve(model('a')) };
  const { onOpen } = show(['a']);
  fireEvent.click(await screen.findByText('Не построено видов, 1'));
  expect(screen.getByText('не построено: 1 · частично: 1')).toBeVisible();
  expect(screen.getByText('край плиты не подтверждён, 118,4 м²')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Лист 7' }));
  expect(onOpen).toHaveBeenLastCalledWith(7, 'a');
  const omitted = (title: string) => screen.getByText(title).nextSibling?.textContent;
  expect(omitted('Участки другой толщины, разница с плитой')).toBe('на листах нет');
  expect(
    screen.getByRole('link', { name: 'Проверить балки на листах в 3D' }).getAttribute('href'),
  ).toContain('list=1&revision=a&filter=beam');
  expect(omitted('Балки')).toBe('5 шт., объём не определён');
  expect(omitted('Капители')).toBe('2 шт., 1,5 м³, ещё 3 шт. без объёма');
  expect(omitted('Недостающий объём стен и колонн')).toBe('4,2 м³ и неизвестный остаток');
  expect(screen.getByText(/3 шт\., не хватает 4,2 м³\. Части разной высоты/)).toBeVisible();
  expect(screen.getByText(/1 шт\., не хватает неизвестного объёма/)).toBeVisible();
});

it('щелчок по модели показывает этаж и ведёт на его лист', async () => {
  answers = { a: () => Promise.resolve(model('a')) };
  const { onOpen } = show(['a']);
  await waitFor(() => expect(shownFloors()).toEqual(['a:0']));
  act(() => scene.select('a:0'));
  const card = screen.getByRole('region', { name: 'Этаж' });
  expect(within(card).getByRole('heading', { name: '2 этаж' })).toBeVisible();
  expect(card).toHaveTextContent('Том a');
  expect(card).toHaveTextContent('Отметка +3,000');
  expect(within(card).getByRole('region', { name: 'Количества' })).toHaveTextContent(
    'Плита 200 мм20 м³',
  );
  fireEvent.click(within(card).getByRole('button', { name: 'Открыть план этажа' }));
  expect(onOpen).toHaveBeenLastCalledWith(4, 'a');
});

it('список этажей: выбор открывает карточку, скрытый срезом этаж возвращается', async () => {
  answers = { a: () => Promise.resolve(model('a')) };
  show(['a']);
  await waitFor(() => expect(shownFloors()).toEqual(['a:0']));
  openLayers();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Плиты' }));
  await waitFor(() => expect(shownFloors()).toEqual([]));
  fireEvent.click(screen.getByRole('button', { name: /2 этаж/ }));
  await waitFor(() => expect(shownFloors()).toEqual(['a:0']));
  expect(screen.getByRole('region', { name: 'Этаж' })).toBeVisible();
});

it('всё здание: принятое и на проверке - раздельно, как их отдал сервер', async () => {
  const split = {
    slabs_accepted_m3: 34.5,
    slabs_review_m3: 1200,
    verticals_accepted_m3: 0,
    verticals_review_m3: 67.8,
  };
  answers = { a: () => Promise.resolve({ ...model('a'), split }) };
  show(['a']);
  const card = screen.getByRole('region', { name: 'Всё здание' });
  expect(await within(card).findByRole('region', { name: 'Принято' })).toHaveTextContent(
    'Плиты34,5 м³',
  );
  expect(within(card).getByRole('region', { name: 'На проверке' })).toHaveTextContent(
    /Плиты1\s200 м³Стены и колонны67,8 м³/,
  );
});

/** Лист 4 с двумя видами на проверке и принятый лист 5. */
const mixedModel = (id: string): ISheetBuildingWire => {
  const data = model(id);
  const view = data.views[0]!;
  const floor = data.floors[0]!;
  return {
    ...data,
    views: [
      { ...view, view: '4.1' },
      { ...view, view: '4.2', sheet_accepted: false },
      { ...view, view: '5', sheet_accepted: true },
    ],
    floors: [
      { ...floor, view: '4.1' },
      { ...floor, view: '4.2', floor: 3, top_mm: 6000 },
      { ...floor, view: '5', floor: 4, top_mm: 9000 },
    ],
  };
};

it('на проверке: сцена получает непринятые этажи, легенда считает листы каждого тома один раз', async () => {
  answers = {
    a: () => Promise.resolve(mixedModel('a')),
    b: () => Promise.resolve(mixedModel('b')),
  };
  show(['a', 'b']);
  await waitFor(() => expect(shownFloors()).toHaveLength(6));
  expect([...(scene.plan?.reviewKeys ?? [])]).toEqual(['a:0', 'a:1', 'b:0', 'b:1']);
  expect(screen.getByText('На проверке: 2 листа')).toBeVisible();
  // Фильтр этажа пометку не меняет, легенда материалов - по принятым.
  openLayers();
  expect(screen.getByText('Плиты и фундаменты')).toBeVisible();
  fireEvent.change(screen.getByRole('combobox', { name: 'Этаж' }), { target: { value: '4' } });
  await waitFor(() => expect(shownFloors()).toEqual(['a:2', 'b:2']));
  expect(scene.plan?.reviewKeys?.size).toBe(4);
});

it('выбранный этаж: непринятый лист назван, у принятого пометки нет', async () => {
  answers = { a: () => Promise.resolve(mixedModel('a')) };
  show(['a']);
  await waitFor(() => expect(shownFloors()).toHaveLength(3));
  act(() => scene.select('a:1'));
  const card = () => within(screen.getByRole('region', { name: 'Этаж' }));
  expect(card().getByText('На проверке: лист 4 не принят')).toBeVisible();
  act(() => scene.select('a:2'));
  expect(card().queryByText(/На проверке/)).toBeNull();
});

it('все листы приняты - ни легенды, ни пометок', async () => {
  const data = model('a');
  const views = data.views.map((view) => ({ ...view, sheet_accepted: true }));
  answers = { a: () => Promise.resolve({ ...data, views }) };
  show(['a']);
  await waitFor(() => expect(shownFloors()).toEqual(['a:0']));
  expect(scene.plan?.reviewKeys?.size).toBe(0);
  expect(screen.queryByText(/На проверке/)).toBeNull();
});

it('состояние «Принято» у непринятого в модели листа не показывается', () => {
  expect(storeyState({}, 'done')).toBe('review');
  expect(storeyState({ sheetAccepted: false }, 'done')).toBe('review');
  expect(storeyState({ sheetAccepted: true }, 'done')).toBe('done');
  expect(storeyState({ sheetAccepted: false }, 'failed')).toBe('failed');
  expect(storeyState({ sheetAccepted: false }, null)).toBeNull();
});

it('снимок для главной: пока грузится - нет, том с ошибкой - неполный, все тома - полный', async () => {
  let fail: (error: Error) => void = () => undefined;
  answers = {
    a: () => Promise.resolve(model('a')),
    b: () => new Promise((_, reject) => (fail = reject)),
  };
  show(['a', 'b']);
  openLayers();
  await waitFor(() => expect(shownFloors()).toEqual(['a:0']));
  expect(upload.mock.lastCall?.[1]).toBeNull();
  await act(async () => fail(new Error('сеть')));
  await waitFor(() => expect(upload.mock.lastCall?.[1]).toMatchObject({ partial: true }));
  answers.b = () => Promise.resolve(model('b'));
  fireEvent.click(within(row('Том b')).getByRole('button', { name: 'Повторить' }));
  await waitFor(() => expect(upload.mock.lastCall?.[1]).toMatchObject({ partial: false }));
});

it.each(['light', 'dark'])('независимая сетка и план подземного этажа · %s', async (theme) => {
  document.documentElement.dataset.theme = theme;
  try {
    const data = model('a', 'volume');
    data.views[0]!.title = 'План — Корпус 1';
    data.local_previews = [
      {
        reference: '8',
        views: [{ ...data.views[0]!, view: '8', title: 'План — Корпус 2' }],
        floors: [{ ...data.floors[0]!, view: '8' }],
        shapes_m: data.shapes_m,
        verticals_m: {},
      },
    ];
    data.plan_previews = [
      { view: '5', title: 'Фундамент', floor: null, outlines_m: data.shapes_m.s! },
      { view: '6', title: 'Подземная стоянка', floor: -2, outlines_m: data.shapes_m.s! },
    ];
    answers = { a: () => Promise.resolve(data) };
    const { onOpen, reopen } = show(['a']);
    await waitFor(() => expect(shownFloors()).toEqual(['a:0', 'a:preview:8:0']));
    expect(scene.plan?.labels.map((item) => item.note)).toEqual([
      'Корпус 1 · Отдельно · оси тома',
      'Корпус 2 · Отдельно · оси листа 8',
    ]);
    const [main, local] = scene.plan!.labels;
    expect([main?.x, main?.z]).not.toEqual([local?.x, local?.z]);
    expect(screen.queryByRole('button', { name: 'Измерить' })).toBeNull();
    expect(screen.getByText(/отдельные виды вне объёмов и IFC/)).toBeVisible();
    fireEvent.click(screen.getByText(/Планы без 3D, 2 · подземные этажи/));
    expect(screen.getByRole('img', { name: 'Контуры · Лист 6' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Открыть лист 6' }));
    expect(onOpen).toHaveBeenCalledWith(6, 'a');
    fireEvent.change(screen.getByRole('combobox', { name: 'План без 3D' }), {
      target: { value: 'a:5' },
    });
    expect(screen.getByRole('img', { name: 'Контуры · Лист 5' })).toBeVisible();
    act(() => scene.select('a:preview:8:0'));
    expect(await screen.findByText(/Локальная сетка по листу 8/)).toBeVisible();
    reopen('a');
    await waitFor(() => expect(shownFloors()).toEqual(['a:0']));
    expect(screen.getByRole('button', { name: 'Измерить' })).toBeVisible();
  } finally {
    delete document.documentElement.dataset.theme;
  }
});
