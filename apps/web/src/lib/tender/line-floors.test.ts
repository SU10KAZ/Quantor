import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { floorKey } from '@/lib/cad/building3d-geometry';

import { nextFloors, storeyOf } from './line-floors';

const floor = (n: number, patch: Partial<CadBuilding3dFloorRead> = {}): CadBuilding3dFloorRead =>
  ({
    job_id: `j${n}`,
    revision_id: 'r',
    page_index: n,
    view: 0,
    elevation_known: true,
    alignment: 'axes',
    base_z_mm: 3000 * n,
    floor_z_mm: 3000 * n + 100,
    slab_thickness_mm: 200,
    offset_mm: [0, 0],
    ...patch,
  }) as CadBuilding3dFloorRead;

describe('этажи для линии расчёта', () => {
  it('без отметки или совмещения этаж ни с чем не стыкуется', () => {
    expect(storeyOf(floor(1, { elevation_known: false }))).toBeUndefined();
    expect(storeyOf(floor(1, { alignment: 'none' }))).toBeUndefined();
    expect(storeyOf(floor(1))).toMatchObject({ floorZMm: 3100, slabBottomMm: 2800 });
  });

  it('берутся только соседние уровни достигнутых этажей', () => {
    const floors = [1, 2, 3, 4, 5, 6].map((n) => floor(n));
    const keys = floors.map((item) => floorKey(item));
    const reached = new Set([keys[2] ?? '']);
    const next = nextFloors(floors, reached, reached);
    expect(next.map((item) => item.page_index)).toEqual([2, 4]);
  });
});
