import type { CadMaskSiteRead, CadSiteLevelRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { siteKey, sitePlan } from './mask-site';

const row: CadSiteLevelRead = {
  label: 'Покрытие',
  zone: 'underground',
  vertical_zone: 'podium',
  grid: null,
  top_mm: -150,
  thickness_mm: null,
  vertical_top_mm: 4000,
  slab_view: '5.1',
  vertical_view: '6.1',
  note: '',
};
const site: CadMaskSiteRead = {
  accepted: false,
  job_id: 'job',
  revision_id: 'rev',
  masks_sha256: 'a'.repeat(64),
  reference: '5.1',
  levels: [row, { ...row, top_mm: -900, separate: true }],
  views: {
    '5.1': {
      slabs_m: [
        [
          [
            [0, 0],
            [4, 0],
            [0, 4],
            [0, 0],
          ],
        ],
      ],
      verticals_m: [],
      residual_mm: 0,
    },
    '6.1': {
      slabs_m: [],
      verticals_m: [
        [
          [
            [1, 1],
            [2, 1],
            [1, 2],
            [1, 1],
          ],
        ],
      ],
      residual_mm: 1,
    },
  },
};

it('показывает перекрытие один раз и отделяет надземные стены от подземного уровня', () => {
  const all = sitePlan(site, 'all', 'both', null);
  expect(all?.floors).toHaveLength(1);
  expect(all?.floors[0]?.maskVerticals).toHaveLength(1);
  expect(all?.size.height).toBeCloseTo(4.15);
  const basement = sitePlan(site, 'underground', 'both', null);
  expect(basement?.floors[0]?.maskVerticals).toHaveLength(0);
  expect(basement?.floors[0]?.surfaceOnly).toBe(true);
  expect(sitePlan(site, 'podium', 'both', null)?.floors[0]?.hideSlab).toBe(true);
  expect(sitePlan(site, 'underground', 'verticals', null)).toBeNull();
  const extra = sitePlan(site, 'all', 'both', siteKey({ ...row, top_mm: -900 }));
  expect(extra?.floors[0]?.floor.base_z_mm).toBe(-900);
});
