import type { CadMaskSiteRead, CadSiteLevelRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { siteKey, sitePlan } from './mask-site';
import { extrudeLevels } from './building-viewer-geometry';
import { buildFloor } from './building-viewer-floor';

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

it('заменяет плоскую плиту зонами, сохраняя высоты и изоляцию спорных опор', () => {
  const parts = site.views['5.1']!.slabs_m;
  const support = { id: 'a', parts_m: parts, peer: '2.1', overlap: 1, below: 1, above: 1 };
  const data: CadMaskSiteRead = {
    ...site,
    levels: [row],
    trial: {
      accepted: false,
      sha256: 'b'.repeat(64),
      views: {
        '5.1': {
          patches: [
            { source: 'fill', parts_m: parts, top_mm: -500, thickness_mm: 300 },
            {
              source: 'surface',
              parts_m: site.views['6.1']!.verticals_m,
              top_mm: -150,
              thickness_mm: null,
            },
          ],
        },
        '6.1': {
          supports: [
            { ...support, kind: 'column' },
            { ...support, id: 'b', kind: 'unresolved' },
          ],
          spans_mm: [null, [-500, 3000], null],
        },
      },
    },
  };
  const plan = sitePlan(data, 'all', 'both', null, true)!;
  const spec = plan.floors[0]!;
  expect(spec.levels).toHaveLength(2);
  const cut = sitePlan(data, 'all', 'both', siteKey(row), true, true, -500)?.floors[0];
  expect(cut?.levels).toHaveLength(1);
  expect(cut?.maskVerticals).toHaveLength(0);
  expect(sitePlan(data, 'all', 'both', siteKey(row), true, true, -150)).toBeNull();
  expect(spec.maskVerticals).toHaveLength(2);
  expect(spec.maskVerticals?.[1]?.depth).toBe(3.5);
  const entry = buildFloor(spec, 0)!;
  expect([...entry.meshes.keys()].sort()).toEqual(['addition', 'monolith', 'slab']);
  for (const item of entry.meshes.values()) {
    item.geometry.dispose();
    item.material.dispose();
  }
  const mesh = extrudeLevels(spec.levels, null)!;
  mesh.computeBoundingBox();
  expect(mesh.boundingBox!.min.y + plan.zCenterMm / 1000).toBeCloseTo(-0.8);
  expect(mesh.boundingBox!.max.y + plan.zCenterMm / 1000).toBeCloseTo(-0.15);
  mesh.dispose();
  expect(
    sitePlan(data, 'all', 'verticals', null, true, true)?.floors[0]?.maskVerticals,
  ).toHaveLength(3);
  expect(sitePlan(data, 'all', 'both', null)?.floors[0]?.maskVerticals).toHaveLength(1);
});
