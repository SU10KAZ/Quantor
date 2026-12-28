import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { ScenePlan } from '@/lib/cad/building-viewer-geometry';

import type { IWorkspaceCadMask3d } from '../types';
import { MaskSheet3d } from './MaskSheet3d';

const scene = vi.hoisted(() => ({
  create: vi.fn(),
  setPlan: vi.fn(),
  setElement: vi.fn(),
  setColors: vi.fn(),
  dispose: vi.fn(),
  fit: vi.fn(),
}));
vi.mock('@/lib/cad/building-viewer-scene', () => ({
  createBuildingViewer: (...args: unknown[]) => {
    scene.create(...args);
    return scene;
  },
}));
const building = vi.hoisted(() => vi.fn());
vi.mock('@/lib/cad/useBuildingMasks', () => ({ useBuildingMasks: () => ({ data: building() }) }));
vi.mock('@/lib/theme', () => ({ useTheme: () => 'light' }));

beforeEach(() => {
  vi.clearAllMocks();
  building.mockReset();
});
afterEach(() => vi.unstubAllGlobals());

const masks = {
  page_index: 1,
  page_size_pt: [100, 100],
  rotation: 0,
  elements: [
    {
      id: 'w',
      element_class: 'wall',
      details: { view: '1.1' },
      polygons_pt: [
        [
          [
            [10, 10],
            [20, 10],
            [20, 20],
            [10, 20],
            [10, 10],
          ],
        ],
      ],
    },
  ],
};
const layers = { wall: true, slab: true };
const secondWall = { ...masks.elements[0]!, id: 'w2', details: { view: '1.2' } };
const twoViews = {
  ...masks,
  elements: [
    ...masks.elements,
    secondWall,
    { ...secondWall, id: 's', element_class: 'slab' },
    { ...secondWall, id: 'r', element_class: 'review' },
  ],
};
const sheetState = (focusId = '', onPickElement: IWorkspaceCadMask3d['onPickElement'] = vi.fn()) =>
  ({
    masks: twoViews,
    layers,
    sheet: { page_index: 1, revision_id: 'rev' },
    latestJob: { job_id: 'job' },
    focusId,
    onPickElement,
  }) as unknown as IWorkspaceCadMask3d;

/** Узкий экран: `matches` меняется, как при повороте планшета. */
const stubWidth = (initial: boolean) => {
  let narrow = initial;
  const listeners = new Set<() => void>();
  vi.stubGlobal('matchMedia', (query: string) => ({
    get matches() {
      return query.includes('max-width') && narrow;
    },
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }));
  return (next: boolean) =>
    act(() => {
      narrow = next;
      for (const listener of listeners) listener();
    });
};

it('выбор из сцены уходит в свежее состояние, смена выбора модель не пересобирает', () => {
  stubWidth(false);
  const first = vi.fn();
  const second = vi.fn();
  const state = sheetState('', first);
  const { rerender, unmount } = render(<MaskSheet3d projectId="p" state={state} />);
  rerender(<MaskSheet3d projectId="p" state={{ ...state, focusId: 'w', onPickElement: second }} />);
  expect(scene.setPlan).toHaveBeenCalledTimes(1);
  expect(scene.setElement).toHaveBeenLastCalledWith('w');
  scene.create.mock.calls[0]![1].onSelectElement('w');
  expect(second).toHaveBeenCalledWith('w');
  expect(first).not.toHaveBeenCalled();
  unmount();
  expect(scene.dispose).toHaveBeenCalled();
});

it('переходит ко второму виду и сохраняет ручное переключение до следующего выбора', () => {
  stubWidth(false);
  const show = (focusId: string) => <MaskSheet3d projectId="p" state={sheetState(focusId)} />;
  const { rerender } = render(show('w'));
  const view = screen.getByRole('combobox', { name: 'Вид плана' });
  expect(view).toHaveValue('1.1');
  rerender(show('w2'));
  expect(view).toHaveValue('1.2');
  expect(scene.setElement).toHaveBeenLastCalledWith('w2');

  fireEvent.change(view, { target: { value: '1.1' } });
  rerender(show('w2'));
  expect(view).toHaveValue('1.1');
  expect(scene.setElement).toHaveBeenLastCalledWith(null);
  expect(screen.getByRole('status')).toHaveTextContent('относится к виду 1.2');

  rerender(show('s'));
  expect(view).toHaveValue('1.2');
  expect(scene.setElement).toHaveBeenLastCalledWith('s');
  expect(screen.queryByRole('status')).toBeNull();
  rerender(show(''));
  expect(view).toHaveValue('1.2');
  expect(scene.setElement).toHaveBeenLastCalledWith(null);
  expect(scene.create).toHaveBeenCalledTimes(1);
});

it('дожидается масок и показывает замечание без тела при закрытой панели', () => {
  stubWidth(true);
  const state = sheetState('r');
  const loading = { ...state, masks: null, masksLoading: true };
  const { rerender } = render(<MaskSheet3d projectId="p" state={loading} />);
  expect(screen.queryByText(/только на плане/)).toBeNull();
  rerender(<MaskSheet3d projectId="p" state={state} />);
  expect(scene.setPlan).toHaveBeenCalledWith(
    expect.objectContaining({ floors: [expect.objectContaining({ key: '1.2' })] }),
    expect.anything(),
  );
  expect(scene.setElement).toHaveBeenLastCalledWith(null);
  expect(screen.getByText(/Контур r выделен только на плане/)).toBeVisible();
  rerender(<MaskSheet3d projectId="p" state={{ ...state, focusId: 'w2' }} />);
  expect(scene.setElement).toHaveBeenLastCalledWith('w2');
  expect(screen.queryByText(/только на плане/)).toBeNull();
  expect(scene.setPlan).toHaveBeenCalledTimes(1);
});

it('в сборке выделяет стену по id, но у общей плиты нет id маски', () => {
  stubWidth(false);
  const polygons = secondWall.polygons_pt;
  building.mockReturnValue({
    sources: [{ revision_id: 'rev', job_id: 'job' }],
    preview: {
      revision_id: 'rev',
      floors: [{ view: '1.2', floor: 2, top_mm: 6000, thickness_mm: 200, vertical_top_mm: 8800 }],
      shapes_m: { '1.2': polygons },
      verticals_m: { '1.2': [{ id: 'w2', kind: 'wall', polygons_m: polygons }] },
    },
  });
  const state = sheetState('w2');
  const { rerender } = render(<MaskSheet3d projectId="p" state={state} />);
  expect(screen.getByRole('combobox', { name: 'Вид плана' })).toHaveValue('1.2');
  expect(scene.setElement).toHaveBeenLastCalledWith('w2');
  rerender(<MaskSheet3d projectId="p" state={{ ...state, focusId: 's' }} />);
  expect(scene.setElement).toHaveBeenLastCalledWith(null);
  expect(screen.getByText(/Контур s выделен только на плане/)).toBeVisible();
  expect(scene.setPlan).toHaveBeenCalledTimes(1);
});

it('снимает подсветку скрытого слоя и возвращает её при включении', () => {
  stubWidth(false);
  const state = sheetState('w2');
  const { rerender } = render(<MaskSheet3d projectId="p" state={state} />);
  expect(scene.setElement).toHaveBeenLastCalledWith('w2');
  const hidden = { ...state, layers: { ...state.layers, wall: false } };
  rerender(<MaskSheet3d projectId="p" state={hidden} />);
  expect(scene.setElement).toHaveBeenLastCalledWith(null);
  expect(screen.getByText(/Контур w2 выделен только на плане/)).toBeVisible();
  rerender(<MaskSheet3d projectId="p" state={state} />);
  expect(scene.setElement).toHaveBeenLastCalledWith('w2');
  expect(screen.queryByText(/только на плане/)).toBeNull();
});

it('узкий экран: управление и сноска за «Вид 3D», сцена при раскрытии и повороте та же', () => {
  const resize = stubWidth(true);
  const state = sheetState();
  render(<MaskSheet3d projectId="p" state={state} />);
  const toggle = screen.getByRole('button', { name: /^Вид 3D/ });
  const model = screen.getByRole('img', { name: 'Модель листа' });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByRole('button', { name: 'Вписать' })).toBeNull();
  expect(screen.queryByRole('combobox', { name: 'Вид плана' })).toBeNull();
  expect(screen.getByText(/Схема одного вида/)).not.toBeVisible();

  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByRole('combobox', { name: 'Вид плана' })).toBeVisible();
  expect(screen.getByText(/Схема одного вида/)).toBeVisible();
  fireEvent.keyDown(document.body, { key: 'Escape' });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');

  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole('button', { name: 'Вписать' }));
  expect(scene.fit).toHaveBeenCalledTimes(1);
  expect(toggle).toHaveAttribute('aria-expanded', 'false');

  resize(false);
  expect(screen.queryByRole('button', { name: /^Вид 3D/ })).toBeNull();
  expect(screen.getByRole('button', { name: 'Вписать' })).toBeVisible();
  expect(screen.getByRole('img', { name: 'Модель листа' })).toBe(model);
  expect(scene.create).toHaveBeenCalledTimes(1);
  expect(scene.setPlan).toHaveBeenCalledTimes(1);
  expect(scene.dispose).not.toHaveBeenCalled();
});

const beam = {
  ...secondWall,
  id: 'beam',
  element_class: 'beam',
  polygons_pt: [...secondWall.polygons_pt, ...secondWall.polygons_pt],
};
const beamState = (focusId: string): IWorkspaceCadMask3d => {
  const state = sheetState(focusId);
  return {
    ...state,
    masks: {
      ...state.masks!,
      elements: [...twoViews.elements, beam, { ...beam, id: 'beam2' }],
    },
    layers: { ...state.layers, beam: true },
  };
};
const currentPlan = () => scene.setPlan.mock.lastCall?.[0] as ScenePlan;
const displaySelect = () => screen.getByRole('combobox', { name: 'Отображение конструкций' });

it('открывает схему с балками по фокусу, оставляет доступ к сборке и помнит выбранный этаж', () => {
  stubWidth(false);
  const state = beamState('w');
  const renderSheet = (focusId: string) => (
    <MaskSheet3d projectId="p" state={{ ...state, focusId }} />
  );
  const { rerender } = render(renderSheet('w'));
  expect(screen.queryByText(/Только балки/)).toBeNull();

  const row = { view: '1.2', floor: 2, top_mm: 6000, thickness_mm: 200, vertical_top_mm: 8800 };
  building.mockReturnValue({
    sources: [{ revision_id: 'rev', job_id: 'job' }],
    preview: {
      revision_id: 'rev',
      floors: [row, { ...row, floor: 3, top_mm: 9000, vertical_top_mm: null }],
      shapes_m: { '1.2': secondWall.polygons_pt },
      verticals_m: { '1.2': [{ id: 'w2', kind: 'wall', polygons_m: secondWall.polygons_pt }] },
    },
  });
  rerender(renderSheet('beam'));
  expect(screen.getByRole('combobox', { name: 'Вид плана' })).toHaveValue('1.2');
  expect(screen.getByTestId('scene3d-controls')).toContainElement(displaySelect());
  expect(displaySelect()).toHaveValue('masks');
  expect(screen.getByText('Балки · 2')).toBeVisible();
  expect(screen.getByText(/Сечение сверяйте по PDF/)).toBeVisible();
  expect(screen.queryByRole('combobox', { name: 'Этаж на листе' })).toBeNull();
  expect(currentPlan().floors[0]?.maskBeams).toHaveLength(4);
  expect(currentPlan().floors[0]?.levels[0]?.id).toBe('s');
  expect(scene.setElement).toHaveBeenLastCalledWith('beam');
  scene.create.mock.calls[0]![1].onSelectElement('beam2');
  expect(state.onPickElement).toHaveBeenCalledWith('beam2');
  const before = currentPlan();
  rerender(renderSheet('beam2'));
  expect(scene.setElement).toHaveBeenLastCalledWith('beam2');
  expect(currentPlan()).toBe(before);

  fireEvent.change(displaySelect(), { target: { value: 'assembly' } });
  expect(currentPlan().floors[0]?.maskBeams).toBeUndefined();
  expect(scene.setElement).toHaveBeenLastCalledWith(null);
  expect(screen.getByRole('status')).toHaveTextContent('Схема по маскам');
  const floor = screen.getByRole('combobox', { name: 'Этаж на листе' });
  fireEvent.change(floor, { target: { value: '3' } });
  expect(currentPlan().floors[0]?.floor.base_z_mm).toBe(9000);
  rerender(renderSheet('w2'));
  expect(displaySelect()).toHaveValue('assembly');
  expect(scene.setElement).toHaveBeenLastCalledWith('w2');

  rerender(renderSheet('beam'));
  expect(displaySelect()).toHaveValue('masks');
  expect(scene.setElement).toHaveBeenLastCalledWith('beam');
  fireEvent.change(displaySelect(), { target: { value: 'assembly' } });
  expect(screen.getByRole('combobox', { name: 'Этаж на листе' })).toHaveValue('3');
  expect(scene.create).toHaveBeenCalledTimes(1);
});

it('на узком экране изолирует балки сверху и возвращает контекст при выборе стены', () => {
  stubWidth(true);
  const state = beamState('beam');
  const { rerender } = render(<MaskSheet3d projectId="p" state={state} />);
  expect(screen.getByText(/Условная схема по маскам/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /^Вид 3D/ }));
  expect(screen.queryByRole('option', { name: 'Сборка этажа' })).toBeNull();
  fireEvent.change(displaySelect(), { target: { value: 'beams' } });
  expect(screen.getByRole('button', { name: /^Вид 3D/ })).toHaveAttribute('aria-expanded', 'false');
  const floor = currentPlan().floors[0]!;
  expect(floor.hideSlab).toBe(true);
  expect(floor.maskVerticals).toEqual([]);
  expect(floor.maskBeams).toHaveLength(4);
  expect(scene.setElement).toHaveBeenLastCalledWith('beam');
  rerender(<MaskSheet3d projectId="p" state={{ ...state, focusId: 'w2' }} />);
  expect(currentPlan().floors[0]?.hideSlab).toBe(false);
  expect(scene.setElement).toHaveBeenLastCalledWith('w2');
});

it('на листе только с балкой без вида выключение слоя убирает сцену, включение возвращает выбор', () => {
  stubWidth(false);
  const full = beamState('beam');
  const state = { ...full, masks: { ...full.masks!, elements: [{ ...beam, details: {} }] } };
  const { rerender } = render(<MaskSheet3d projectId="p" state={state} />);
  expect(screen.getByText('Балки · 1')).toBeVisible();
  expect(currentPlan().floors[0]?.maskBeams).toHaveLength(2);
  expect(scene.setElement).toHaveBeenLastCalledWith('beam');
  const hidden = { ...state, layers: { ...state.layers, beam: false } };
  rerender(<MaskSheet3d projectId="p" state={hidden} />);
  expect(screen.queryByRole('img', { name: 'Модель листа' })).toBeNull();
  expect(screen.getByText(/Включите слой «Балки»/)).toBeVisible();
  expect(scene.dispose).toHaveBeenCalledTimes(1);
  rerender(<MaskSheet3d projectId="p" state={state} />);
  expect(scene.create).toHaveBeenCalledTimes(2);
  expect(scene.setElement).toHaveBeenLastCalledWith('beam');
});

it('при отказе WebGL на плане видны и выбираются все части балки', () => {
  stubWidth(false);
  scene.create.mockImplementationOnce(() => {
    throw new Error('WebGL');
  });
  const state = beamState('beam');
  render(<MaskSheet3d projectId="p" state={state} />);
  expect(screen.getByText(/WebGL недоступен/)).toBeVisible();
  const parts = screen.getAllByRole('button', { name: 'Балка beam' });
  expect(parts).toHaveLength(2);
  for (const part of parts) expect(part).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getAllByRole('button', { name: 'Балка beam2' })[0]!);
  expect(state.onPickElement).toHaveBeenCalledWith('beam2');
});

it('при загрузке сборки оставляет видимую балку на схеме, при выключении слоя возвращает этаж', () => {
  stubWidth(false);
  const state = beamState('beam');
  const { rerender } = render(<MaskSheet3d projectId="p" state={state} />);
  expect(scene.setElement).toHaveBeenLastCalledWith('beam');
  const preview = {
    revision_id: 'rev',
    floors: [{ view: '1.2', floor: 3, top_mm: 9000, thickness_mm: 200, vertical_top_mm: null }],
    shapes_m: { '1.2': secondWall.polygons_pt },
    verticals_m: {},
  };
  building.mockReturnValue({ preview, sources: [{ revision_id: 'rev', job_id: 'old' }] });
  rerender(<MaskSheet3d projectId="p" state={state} />);
  expect(screen.queryByRole('option', { name: 'Сборка этажа' })).toBeNull();
  building.mockReturnValue({ preview, sources: [{ revision_id: 'rev', job_id: 'job' }] });
  rerender(<MaskSheet3d projectId="p" state={state} />);
  expect(displaySelect()).toHaveValue('masks');
  expect(scene.setElement).toHaveBeenLastCalledWith('beam');
  const hidden = { ...state, layers: { ...state.layers, beam: false } };
  rerender(<MaskSheet3d projectId="p" state={hidden} />);
  expect(screen.getByRole('combobox', { name: 'Этаж на листе' })).toHaveValue('3');
  expect(currentPlan().floors[0]?.maskBeams).toBeUndefined();
  expect(scene.setElement).toHaveBeenLastCalledWith(null);
  rerender(<MaskSheet3d projectId="p" state={state} />);
  expect(displaySelect()).toHaveValue('masks');
  expect(scene.setElement).toHaveBeenLastCalledWith('beam');
  expect(scene.create).toHaveBeenCalledTimes(1);
});

it('привязка по разрезу появляется после загрузки и не переносится между ревизиями', async () => {
  stubWidth(false);
  const state = beamState('beam');
  const bar = {
    ...beam,
    details: {
      section_source: 'own_label',
      label: '220×800(h)',
      b_mm: 220,
      h_mm: 800,
      slab_t_mm: [200],
    },
  };
  const source = {
    ...state.masks!,
    revision_id: 'rev',
    scale_confirmed: true,
    mm_per_pt: 22,
    elements: [bar, { ...secondWall, element_class: 'slab' }],
  };
  const drawingText = vi.fn(async () => [
    { x: 10, y: 15, t: '7(1)' },
    { x: 350, y: 30, t: '7-7' },
    { x: 370, y: 50, t: '220×800(h)' },
    { x: 330, y: 60, t: 'отм. верха плиты' },
    { x: 10, y: 1, t: 'Схема плиты этажа на отм. +8,200' },
  ]);
  const backend = {
    name: 'pdf',
    pageCount: 1,
    drawingText,
    render: vi.fn(),
    geometry: vi.fn(),
    destroy: vi.fn(),
  };
  const show = (revision_id: string, matching = true) => (
    <MaskSheet3d
      projectId="p"
      backend={backend}
      state={{
        ...state,
        sheet: { ...state.sheet, revision_id },
        masks: { ...source, revision_id: matching ? revision_id : 'rev' },
      }}
    />
  );
  const { rerender } = render(show('rev'));
  expect(
    await screen.findByText(/220×800 мм · верх \+8,200 · низ \+7,400 · разрез 7–7/),
  ).toBeVisible();
  expect(drawingText).toHaveBeenCalledWith(0);
  rerender(show('other', false));
  expect(screen.queryByText(/разрез 7–7/)).toBeNull();
  expect(screen.getByText(/отметки требуют сверки/)).toBeVisible();
  expect(drawingText).toHaveBeenCalledTimes(1);
});
