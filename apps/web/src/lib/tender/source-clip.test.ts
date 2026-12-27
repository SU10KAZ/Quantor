import { describe, expect, it, vi } from 'vitest';

import type { SheetPlacement } from '@/lib/viewer/coordinates';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

import { clipToAreas, insideAreas, planAreas } from './source-clip';

const PAGE = { width: 1000, height: 500 };
const placement: SheetPlacement = { x: 10, y: 20, width: 2000, height: 1000, rotation: 0 };

describe('обрезка по планам', () => {
  it('планы с полем 20 pt в пределах страницы; без планов - вся страница', () => {
    const areas = planAreas([{ places: [{ area_pt: [100, 10, 300, 200] }] }, { places: [] }], PAGE);
    expect(areas).toEqual([[0.08, 0, 0.32, 0.44]]);
    expect(planAreas([{ places: [] }], PAGE)).toEqual([[0, 0, 1, 1]]);
    expect(insideAreas(areas, { x: 0.2, y: 0.2 })).toBe(true);
    expect(insideAreas(areas, { x: 0.5, y: 0.2 })).toBe(false);
  });

  it('сначала очистка полос, потом обрезка по планам, потом рисование', () => {
    const calls: string[] = [];
    const context = {
      canvas: { width: 800, height: 600 },
      setTransform: () => undefined,
      save: () => calls.push('save'),
      restore: () => calls.push('restore'),
      scale: () => undefined,
      beginPath: () => calls.push('beginPath'),
      clearRect: () => calls.push('clearRect'),
      rect: (...args: number[]) => calls.push(`rect:${args.join(',')}`),
      clip: () => calls.push('clip'),
    } as unknown as CanvasRenderingContext2D;
    const inner: LayerPainter = {
      paint: () => {
        calls.push('inner');
      },
      touches: vi.fn(() => true),
    };
    clipToAreas(inner, [[0.25, 0, 0.5, 0.5]]).paint(context, placement, 1, [
      { x: 0, y: 0, width: 50, height: 600 },
    ]);
    expect(calls).toEqual([
      'save',
      'beginPath',
      'clearRect',
      'rect:0,0,50,600',
      'clip',
      'beginPath',
      'rect:510,20,500,500',
      'clip',
      'inner',
      'restore',
    ]);
  });
});
