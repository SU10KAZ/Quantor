import type { CadBuilding3dFloorRead, CadBuilding3dLiftShaftRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { AR_KINDS, arKindsOf, withLiftShafts, withoutKinds } from './building-kinds';

const shell = [
  [0, 0],
  [1, 0],
  [1, 1],
];
const floors = [
  {
    walls: [
      { id: 'a', kind: 'monolith_wall', shell },
      { id: 'b', kind: 'masonry', shell },
    ],
    windows: [{ opening_id: 'o' }],
  },
] as unknown as readonly CadBuilding3dFloorRead[];

it('скрывает выбранные виды, остальные и исходные данные не трогает', () => {
  const [floor] = withoutKinds(floors, new Set(['masonry', 'windows']));
  expect(floor?.walls?.map(({ id }) => id)).toEqual(['a']);
  expect(floor?.windows).toEqual([]);
  expect(floors[0]?.walls).toHaveLength(2);
  expect(withoutKinds(floors, new Set())).toBe(floors);
});

const zone = [
  [2, 2],
  [3, 2],
  [3, 3],
  [2, 3],
];
const sheet = (x: number, patch: object = {}): CadBuilding3dFloorRead =>
  ({
    group_key: 'k1',
    base_z_mm: 0,
    elevation_known: true,
    outline: [
      [x, 0],
      [x + 5, 0],
      [x + 5, 5],
      [x, 5],
    ],
    ...patch,
  }) as unknown as CadBuilding3dFloorRead;
const shaft: CadBuilding3dLiftShaftRead = {
  shaft_id: 's',
  zone_shell: zone,
  z_top_mm: 6000,
  storey_keys: ['k1:z0', 'k1:z3000'],
};

it('виды АР скрываются по отдельности; этаж без АР новых полей не получает', () => {
  const ar = {
    ...sheet(0, {
      doors: [{ opening_id: 'd' }, { opening_id: 'l', kind: 'lift_door' }],
      lintels: [{ opening_id: 'd' }],
      stairs: [{ stair_id: 's' }],
    }),
    lift_shafts: [shaft],
  };
  const [hidden] = withoutKinds([ar], new Set(['lift_doors', 'stairs', 'shafts'] as const));
  expect(hidden?.doors?.map((door) => door.opening_id)).toEqual(['d']);
  expect(hidden?.lintels).toHaveLength(1);
  expect(hidden?.stairs).toEqual([]);
  expect(hidden?.lift_shafts).toEqual([]);
  const [plain] = withoutKinds(floors, new Set(AR_KINDS));
  for (const key of ['doors', 'lintels', 'stairs', 'lift_shafts'])
    expect(plain).not.toHaveProperty(key);
});

it('шахта достаётся листу, на котором стоит, на каждом своём уровне', () => {
  const above = [3000, 6000].map((base_z_mm) => sheet(0, { base_z_mm }));
  const sheets = [sheet(10), sheet(0), ...above];
  const placed = withLiftShafts(sheets, [shaft]);
  expect(placed.map((floor) => floor.lift_shafts?.length ?? 0)).toEqual([0, 1, 1, 0]);
  expect(withLiftShafts(sheets, undefined)).toBe(sheets);
  expect(withLiftShafts(sheets, [])).toBe(sheets);
});

it('виды на модели: без исключённых дверей и этажей без отметки', () => {
  const doors = [{ opening_id: 'd', excluded_reason: 'no_gap' }];
  expect(arKindsOf([sheet(0, { doors })])).toEqual([]);
  const lintels = [{ opening_id: 'd' }];
  expect(arKindsOf([sheet(0, { lintels })])).toEqual(['lintels']);
  expect(arKindsOf([sheet(0, { lintels, elevation_known: false })])).toEqual([]);
});
