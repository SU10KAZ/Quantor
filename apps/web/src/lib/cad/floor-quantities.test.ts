import type { CadConstructionGroupRead, CadConstructionsSummaryRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { sheetQuantities, volumeQuantities } from './floor-quantities';
import type { ISheetVolume } from './sheet-building';

const group = (patch: Partial<CadConstructionGroupRead>): CadConstructionGroupRead => ({
  kind: 'masonry',
  material: 'ceramic_block',
  thickness_mm: 250,
  count: 3,
  length_m: 10,
  wall_area_m2: 30,
  volume_m3: 7.5,
  ...patch,
});
const summary: CadConstructionsSummaryRead = {
  door_openings_without_host: 0,
  height_missing_count: 0,
  thickness_check_count: 0,
  total_count: 3,
  unaccounted_gap_openings: 0,
};
const lines = (totals: CadConstructionGroupRead[], doors?: number) =>
  sheetQuantities({ totals, summary: { ...summary, door_count: doors } }).map(
    ({ label, value, unit }) => `${label} - ${value} ${unit}`,
  );

it('каждая группа сервера - своей строкой, перегородка - площадью', () => {
  expect(
    lines(
      [
        group({ kind: 'floor_slab', thickness_mm: 200, volume_m3: 106.8 }),
        group({}),
        group({ element: 'lintel', volume_m3: 0.4 }),
        group({ kind: 'frame_partition', thickness_mm: 100, volume_m3: null }),
      ],
      32,
    ),
  ).toEqual([
    'Плита 200 мм - 106.8 м³',
    'Кладка 250 мм - 7.5 м³',
    'Перемычки, кладка 250 мм - 0.4 м³',
    'Перегородки 100 мм - 30 м²',
    'Двери - 32 шт.',
  ]);
});

it('объёма нет - значения нет, а не 0; дверей не посчитано - строки нет', () => {
  expect(lines([group({ kind: 'monolith_wall', volume_m3: null })])).toEqual([
    'Стены монолитные 250 мм - null м³',
  ]);
});

it('два материала одной толщины различаются словом', () => {
  expect(lines([group({}), group({ material: 'silicate_block' })])).toEqual([
    'Кладка 250 мм, Керамический блок - 7.5 м³',
    'Кладка 250 мм, Силикатный блок - 7.5 м³',
  ]);
});

const volume = { slabsM3: 100, verticalsM3: 0, split: null } as unknown as ISheetVolume;

it('том КР: принятое и на проверке - раздельно; не построенное не показано нулём', () => {
  const split = {
    accepted: { slabsM3: 40, verticalsM3: 0 },
    review: { slabsM3: 60, verticalsM3: 12 },
  };
  const parts = (item: ISheetVolume) =>
    volumeQuantities(item).map(({ state, rows }) => [state, rows.map(({ value }) => value)]);
  expect(parts({ ...volume, split })).toEqual([
    ['done', [40]],
    ['review', [60, 12]],
  ]);
  // Не определено - не ноль: строка остаётся.
  const unknown = { ...split, review: { slabsM3: null, verticalsM3: 0 } };
  expect(parts({ ...volume, split: unknown })).toEqual([
    ['done', [40]],
    ['review', [null]],
  ]);
  expect(parts(volume)).toEqual([[null, [100]]]);
  expect(parts({ ...volume, slabsM3: 0 })).toEqual([]);
});
