import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { useEffect } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { floor3dFixture } from '@/lib/cad/floor3d-fixtures';
import type { ICadViewParams } from '@/lib/cad/view-queries';

import { CadFloor3dOverlay } from './CadFloor3dOverlay';

const canvas = vi.hoisted(() => ({ mounted: vi.fn(), unmounted: vi.fn(), building: vi.fn() }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readCadFloor3D: vi.fn(),
  readCadConstructions: vi.fn(),
  readCadProjectLevels: vi.fn(),
  readCadMepRoutes3D: vi.fn(),
  listCadJobs: vi.fn(),
}));
vi.mock('@/lib/tender/layers', () => ({
  useMepEngineEnabled: () => true,
  useTenderExchangeEnabled: () => false,
  useTenderViewLayers: () => ({ data: undefined }),
}));
vi.mock('./CadFloor3dLazy', async () => ({
  CadFloor3dLazy: (await import('./CadFloor3dView')).CadFloor3dView,
}));
vi.mock('@/components/workspace/cad/building3d/CadBuilding3dLazy', () => ({
  CadBuilding3dLazy: () => {
    canvas.building();
    return <aside aria-label="Здание">этажи</aside>;
  },
}));
vi.mock('./CadFloor3dCanvas', () => ({
  CadFloor3dCanvas: ({
    onPick,
    measuring,
    viewRequest,
  }: {
    onPick: (pick: unknown, anchor: unknown) => void;
    measuring: boolean;
    viewRequest: { kind: string } | null;
  }) => {
    useEffect(() => {
      canvas.mounted();
      return () => canvas.unmounted();
    }, []);
    return (
      <button
        type="button"
        data-testid="canvas"
        data-measuring={String(measuring)}
        data-view={viewRequest?.kind ?? ''}
        onClick={() => onPick({ kind: 'hole', category: 'hole', id: 'h1' }, { x: 20, y: 20 })}
      >
        отверстие
      </button>
    );
  },
}));

const params: ICadViewParams = {
  projectId: 'p1',
  revisionId: 'r1',
  jobId: 'j1',
  attempt: 1,
  pageIndex: 2,
  view: 1,
};

/** Узкий экран: `matches` меняется, как при повороте планшета. */
const stubWidth = (initial: boolean) => {
  let matches = initial;
  const listeners = new Set<() => void>();
  vi.stubGlobal('matchMedia', () => ({
    get matches() {
      return matches;
    },
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }));
  return (next: boolean) =>
    act(() => {
      matches = next;
      for (const listener of listeners) listener();
    });
};

const mount = async () => {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <CadFloor3dOverlay projectId="p1" params={params} onExit={vi.fn()} />
    </QueryClientProvider>,
  );
  return screen.findByTestId('canvas');
};

const ok = <T,>(data: T) => Promise.resolve({ data });
const toggle = () => screen.getByRole('button', { name: /^Вид 3D/ });
const panel = () => screen.getByTestId('scene3d-panel');
const tool = (name: string) => within(panel()).getByRole('button', { name });

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(client.listCadJobs).mockImplementation(() => ok({ items: [] }) as never);
  vi.mocked(client.readCadMepRoutes3D).mockImplementation(
    () => Promise.reject({ detail: { code: 'CAD_ROUTES_NOT_FOUND' } }) as never,
  );
  vi.mocked(client.readCadConstructions).mockImplementation(
    () => ok({ constructions: [] }) as never,
  );
  vi.mocked(client.readCadProjectLevels).mockImplementation(
    () => ok({ slab_thickness_mm: null, slab_source_ref: null, updated_at: null }) as never,
  );
  vi.mocked(client.readCadFloor3D).mockImplementation(
    () =>
      ok(
        floor3dFixture({ warnings: [{ code: 'x', message: 'Высота двери — допущение.' }] }),
      ) as never,
  );
});
afterEach(() => vi.unstubAllGlobals());

describe('3D этажа на узком экране', () => {
  it('в покое - одна кнопка со счётчиком; в панели - всё управление, легенда и предупреждения', async () => {
    stubWidth(true);
    await mount();
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    // Предупреждение модели и «стены без высоты».
    expect(toggle()).toHaveAccessibleName(/предупреждений: 2/);
    expect(panel()).not.toBeVisible();
    expect(canvas.building).not.toHaveBeenCalled();

    fireEvent.click(toggle());
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    for (const name of ['Сверху', 'Изометрия', 'Вписать', 'Измерить', 'Плита сверху']) {
      expect(tool(name)).toBeVisible();
    }
    expect(tool('Скачать 3D DXF')).toBeVisible();
    const inside = within(panel());
    expect(inside.getByText('Высота двери — допущение.')).toBeVisible();
    expect(inside.getByText(/Стены без высоты не построены: 1/)).toBeVisible();
    expect(inside.getByRole('list', { name: 'Условные обозначения' })).toBeVisible();
    expect(inside.getByTestId('floor3d-heights')).toBeVisible();

    expect(inside.getByRole('link', { name: /Здание КР/ })).toHaveAttribute(
      'href',
      '/projects/p1/building3d',
    );
    expect(canvas.building).not.toHaveBeenCalled();
    fireEvent.click(toggle());
    expect(panel()).not.toBeVisible();
  });

  it('Esc закрывает панель, а не выбор под ней, и возвращает фокус кнопке', async () => {
    stubWidth(true);
    fireEvent.click(await mount());
    expect(screen.getByTestId('floor3d-popover')).toBeInTheDocument();
    // Плашка и панель друг друга не закрывают: открыта одна из них.
    fireEvent.click(toggle());
    expect(screen.queryByTestId('floor3d-popover')).toBeNull();
    const below = vi.fn();
    document.addEventListener('keydown', below);
    tool('Плита сверху').focus();
    fireEvent.keyDown(tool('Плита сверху'), { key: 'Escape' });
    document.removeEventListener('keydown', below);
    expect(below).not.toHaveBeenCalled();
    expect(panel()).not.toBeVisible();
    expect(toggle()).toHaveFocus();
    // Выделение пережило Esc: следующий щелчок по тому же отверстию его снимает, а не открывает плашку.
    fireEvent.click(screen.getByTestId('canvas'));
    expect(screen.queryByTestId('floor3d-popover')).toBeNull();
  });

  it('выбор элемента убирает панель: плашку она не закрывает', async () => {
    stubWidth(true);
    const model = await mount();
    fireEvent.click(toggle());
    fireEvent.click(model);
    expect(screen.getByTestId('floor3d-popover')).toBeVisible();
    expect(panel()).not.toBeVisible();
  });

  it('вид и измерение закрывают панель; из измерения выходят кнопкой', async () => {
    stubWidth(true);
    const model = await mount();
    fireEvent.click(toggle());
    fireEvent.click(tool('Сверху'));
    expect(model).toHaveAttribute('data-view', 'top');
    expect(panel()).not.toBeVisible();

    fireEvent.click(toggle());
    fireEvent.click(tool('Измерить'));
    expect(model).toHaveAttribute('data-measuring', 'true');
    expect(panel()).not.toBeVisible();
    expect(screen.getByRole('status')).toHaveTextContent('Укажите две точки');
    fireEvent.click(screen.getByRole('button', { name: 'Закончить' }));
    expect(model).toHaveAttribute('data-measuring', 'false');
  });

  it('раскрытие и поворот не пересоздают сцену и не сбрасывают начатую правку высот', async () => {
    const resize = stubWidth(true);
    const model = await mount();
    fireEvent.click(toggle());
    fireEvent.click(tool('Редактировать'));
    const field = () => screen.getByRole('textbox', { name: /Толщина плиты по разрезу/ });
    fireEvent.change(field(), { target: { value: '220' } });
    fireEvent.click(toggle());

    resize(false);
    expect(screen.queryByRole('button', { name: /^Вид 3D/ })).toBeNull();
    expect(screen.getByRole('button', { name: 'Сверху' })).toBeVisible();
    expect(screen.getByRole('link', { name: /Здание КР/ })).toHaveAttribute('target', '_blank');
    expect(canvas.building).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Высоты и отверстия плиты' }));
    expect(field()).toHaveValue('220');
    expect(screen.getByTestId('canvas')).toBe(model);
    expect(canvas.mounted).toHaveBeenCalledTimes(1);
    expect(canvas.unmounted).not.toHaveBeenCalled();
  });
});
