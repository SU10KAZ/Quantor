import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import { describe, expect, it } from 'vitest';

import { viewKeyParams } from './building3d-view-key';

const floor = (patch: Partial<CadBuilding3dFloorRead> = {}): CadBuilding3dFloorRead =>
  ({
    revision_id: 'AA',
    job_id: 'j1',
    page_index: 2,
    view: 1,
    group_key: 'k1',
    base_z_mm: 3000,
    typical_of: null,
    ...patch,
  }) as CadBuilding3dFloorRead;

describe('viewKeyParams', () => {
  it('этаж найден: корпус, этаж и детальный вид вместо view_key', () => {
    const params = viewKeyParams('view_key=aa%3A2%3A1', [floor()], 'aa:2:1');
    expect(params.toString()).toBe('group=k1&floor=j1%3A2%3A1&detail=1');
  });

  it('лист предпочитается копии на другом этаже; без копии берётся она', () => {
    const copy = floor({ typical_of: 'x', base_z_mm: 6000 });
    expect(viewKeyParams('', [copy, floor()], 'AA:2:1').get('floor')).toBe('j1:2:1');
    expect(viewKeyParams('', [copy], 'AA:2:1').get('floor')).toBe('j1:2:1@6000');
  });

  it('этажа нет: остаются только прочие параметры', () => {
    expect(viewKeyParams('view_key=aa%3A9%3A1', [floor()], 'aa:9:1').toString()).toBe('');
  });
});
