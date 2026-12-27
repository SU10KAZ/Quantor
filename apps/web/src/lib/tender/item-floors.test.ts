import { describe, expect, it } from 'vitest';

import { element, layer, polyline } from './fixtures';
import { floorNumberOf, itemsOnFloor } from './item-floors';

describe('этажи линий расчёта', () => {
  it.each([
    ['К5 · 3 эт. (по листу «3–8 эт.»)', '3'],
    ['К5 · -1 эт.', '-1'],
    ['-1 эт.', '-1'],
    ['К5 · 2–8 эт.', null],
    ['Кровля', null],
  ])('номер этажа по подписи «%s»', (label, expected) => {
    expect(floorNumberOf(label)).toBe(expected);
  });

  const mixed = layer({
    polylines: [
      polyline(),
      polyline({ id: 'R@2', floors: ['2'] }),
      polyline({ id: 'R@4', floors: ['4', '6'] }),
    ],
    elements: [element({ id: 'E@4', floors: ['4'] })],
  });
  const ids = (floor: string | null) => {
    const shown = itemsOnFloor(mixed, floor);
    return [...shown.polylines, ...shown.elements].map((item) => item.id);
  };

  it('на этаже видны общие линии и свои', () => {
    expect(ids('2')).toEqual(['T1-a', 'R@2']);
    expect(ids('6')).toEqual(['T1-a', 'R@4']);
    expect(ids(null)).toEqual(['T1-a']);
  });

  it('слой без перечней этажей возвращается тем же объектом: сцена не перестраивается', () => {
    const plain = layer();
    expect(itemsOnFloor(plain, '2')).toBe(plain);
  });
});
