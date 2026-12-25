import type { CadMonolithSheetMasksRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { buildMaskPickIndex, maskElementBounds } from './mask-pick';
import { DEFAULT_MONOLITH_VISIBLE_LAYERS as LAYERS } from './monolith-painter';

const box = (x0: number, y0: number, x1: number, y1: number): number[][] => [
  [x0, y0],
  [x1, y0],
  [x1, y1],
  [x0, y1],
  [x0, y0],
];
const element = (id: string, element_class: string, ...rings: number[][][]) => ({
  id,
  element_class,
  polygons_pt: [rings],
});

// Лист 1000 x 1000 pt: точка листа = pt / 1000.
const MASKS: CadMonolithSheetMasksRead = {
  revision_id: 'r',
  page_index: 1,
  page_size_pt: [1000, 1000],
  rotation: 0,
  mask_status: 'ready',
  sheet_kind: 'plan',
  window_pt: null,
  elements: [
    element('slab', 'slab', box(0, 0, 900, 900), box(600, 600, 700, 700)),
    element('wall', 'wall', box(100, 100, 500, 120)),
    element('big', 'column', box(200, 200, 400, 400)),
    element('small', 'column', box(250, 250, 300, 300)),
    element('zone', 'zone', box(750, 750, 800, 800)),
  ],
};
const hit = (x: number, y: number, keepId = '') =>
  buildMaskPickIndex(MASKS, LAYERS, keepId).hit({ x: x / 1000, y: y / 1000 }, 0.006);

describe('выбор масок на плане', () => {
  it('внутри, рядом с краем, вложенные, отверстие и мимо', () => {
    expect(hit(300, 110)).toBe('wall');
    // Тонкая стена рядом с точкой важнее плиты под ней; дальше допуска - плита.
    expect(hit(300, 124)).toBe('wall');
    expect(hit(300, 140)).toBe('slab');
    expect(hit(350, 350)).toBe('big');
    expect(hit(270, 270)).toBe('small');
    expect(hit(650, 650)).toBeNull();
    expect(hit(950, 950)).toBeNull();
  });

  it('скрытый слой не выбирается, кроме уже выбранного', () => {
    expect(hit(775, 775)).toBe('slab');
    expect(hit(775, 775, 'zone')).toBe('zone');
  });

  it('учитывает поворот листа и отдаёт место элемента', () => {
    const turned = { ...MASKS, rotation: 90 };
    expect(maskElementBounds(turned, 'wall')).toEqual({
      minX: 0.88,
      minY: 0.1,
      maxX: 0.9,
      maxY: 0.5,
    });
    expect(maskElementBounds(MASKS, 'нет')).toBeNull();
  });
});
