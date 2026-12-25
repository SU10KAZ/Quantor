import { render } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import type { IWorkspaceCadMask3d } from '../types';
import { MaskSheet3d } from './MaskSheet3d';

const scene = vi.hoisted(() => ({
  create: vi.fn(),
  setPlan: vi.fn(),
  setElement: vi.fn(),
  setColors: vi.fn(),
  dispose: vi.fn(),
}));
vi.mock('@/lib/cad/building-viewer-scene', () => ({
  createBuildingViewer: (...args: unknown[]) => {
    scene.create(...args);
    return scene;
  },
}));
vi.mock('@/lib/cad/useBuildingMasks', () => ({ useBuildingMasks: () => ({ data: undefined }) }));
vi.mock('@/lib/theme', () => ({ useTheme: () => 'light' }));

it('выбор из сцены уходит в свежее состояние, смена выбора модель не пересобирает', () => {
  window.matchMedia = vi.fn().mockReturnValue({ matches: true });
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
  const layers = { wall: true };
  const first = vi.fn();
  const second = vi.fn();
  const state = (patch: object) =>
    ({
      masks,
      layers,
      sheet: { page_index: 1 },
      focusId: '',
      onPickElement: first,
      ...patch,
    }) as unknown as IWorkspaceCadMask3d;
  const { rerender, unmount } = render(<MaskSheet3d projectId="p" state={state({})} />);
  rerender(<MaskSheet3d projectId="p" state={state({ focusId: 'w', onPickElement: second })} />);
  expect(scene.setPlan).toHaveBeenCalledTimes(1);
  expect(scene.setElement).toHaveBeenLastCalledWith('w');
  scene.create.mock.calls[0]![1].onSelectElement('w');
  expect(second).toHaveBeenCalledWith('w');
  expect(first).not.toHaveBeenCalled();
  unmount();
  expect(scene.dispose).toHaveBeenCalled();
});
