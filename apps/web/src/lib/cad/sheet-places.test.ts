import { describe, expect, it } from 'vitest';

import { testFloor, testFloors, testGroup, testSheet } from '@/lib/overview/test-floors';

import { floorState, placeOf, sheetPlaces, sheetRefOfPage } from './sheet-places';

const typical = testSheet(4, 'review', { title: 'План типового этажа' });
const kr = testSheet(11, 'failed', { revision_id: 'kr', section: 'kr' });
const places = sheetPlaces(
  testFloors(
    [
      testGroup([
        testFloor(2, [typical, kr]),
        testFloor(3, [typical]),
        testFloor(4, [typical]),
        testFloor(null, [testSheet(9, 'done')], 'кровля'),
      ]),
      testGroup([testFloor(4, [typical])], { key: 'k2' }),
    ],
    { unknown_floor: [testSheet(20, 'idle', { title: null })] },
  ),
);

describe('листы проекта по адресу', () => {
  it('лист АР находится по странице с 0, лист КР - по номеру с 1', () => {
    expect(placeOf(places, { revision_id: 'r1', page_index: 4 })).toEqual({
      state: 'review',
      title: 'План типового этажа',
      floors: '2–4 этажи',
    });
    // Ключ вида КР «12.1» - лист 12, в ответе по этажам это страница 11.
    expect(placeOf(places, sheetRefOfPage('kr', 12))?.state).toBe('failed');
    expect(placeOf(places, sheetRefOfPage('kr', 11))).toBeNull();
  });

  it('у листа без этажа этаж не выдумывается', () => {
    expect(placeOf(places, { revision_id: 'r1', page_index: 20 })).toEqual({
      state: 'idle',
      title: null,
      floors: null,
    });
    expect(placeOf(places, { revision_id: 'r1', page_index: 9 })?.floors).toBe('Кровля');
  });

  it('состояние этажа: ошибка важнее проверки; лист не нашёлся - значка нет', () => {
    const ar = { revision_id: 'r1', page_index: 4 };
    expect(floorState(places, [ar])).toBe('review');
    expect(floorState(places, [ar, sheetRefOfPage('kr', 12)])).toBe('failed');
    expect(floorState(places, [ar, sheetRefOfPage('kr', 99)])).toBeNull();
    expect(floorState(places, [])).toBeNull();
    expect(floorState(sheetPlaces(undefined), [ar])).toBeNull();
  });
});
