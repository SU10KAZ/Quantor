import { describe, expect, it } from 'vitest';

import { placeRegion } from './remark-place';

const page = { width: 2000, height: 1000 };
const box = { width: 720, height: 540 };

describe('фрагмент листа вокруг замечания', () => {
  it('участок по центру, пропорции места, масштаб вписывает фрагмент', () => {
    const { region, scale } = placeRegion([900, 450, 1100, 550], page, box);
    expect(region).toEqual({ x: 700, y: 275, width: 600, height: 450 });
    expect(scale).toBeCloseTo(1.2);
  });

  it('маленькая отметка у края: не уже наименьшей ширины и внутри листа', () => {
    const { region } = placeRegion([0, 990, 10, 1000], page, box);
    expect(region).toEqual({ x: 0, y: 640, width: 480, height: 360 });
  });

  it('участок больше листа - берётся весь лист', () => {
    const { region, scale } = placeRegion([0, 0, 2000, 1000], page, box);
    expect(region).toEqual({ x: 0, y: 0, width: 2000, height: 1000 });
    expect(scale).toBeCloseTo(0.36);
  });
});
