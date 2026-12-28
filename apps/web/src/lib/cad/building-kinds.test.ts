import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { withoutKinds } from './building-kinds';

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
