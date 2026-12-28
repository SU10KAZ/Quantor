import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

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
