import type { CadDraftHeightsRead, CadMaskSiteRead, CadSiteLevelRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { sharedSlab, siteKey, sitePlan, unconfirmedIntervals, withDraftHeights } from './mask-site';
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

it('показывает спорный интервал отдельно от плоских следов, только в общей сетке', () => {
  const lower = { ...row, zone: 'tower' as const, vertical_zone: null, vertical_top_mm: null };
  const upper = { ...lower, top_mm: 3000, thickness_mm: 200 };
  const data = { ...site, levels: [lower, upper] };
  const gaps = unconfirmedIntervals(data);
  expect([...gaps]).toEqual([[siteKey(lower), 2800]]);
  const plan = sitePlan(data, 'all', 'both', null, false, false, null, gaps)!;
  const floor = plan.floors[0]!;
  expect(floor.wallTop).toBe(floor.slabTop);
  expect(floor.intervalTop).toBeCloseTo(plan.floors[1]!.slabBottom);
  const meshes = buildFloor(floor, 0)!.meshes;
  expect(meshes.has('interval')).toBe(true);
  expect(meshes.has('monolith')).toBe(true);
  expect(
    sitePlan(data, 'all', 'both', siteKey(lower), false, false, null, gaps)?.floors[0]?.intervalTop,
  ).toBeUndefined();
  expect(unconfirmedIntervals({ ...site, levels: [lower, { ...upper, grid: '2' }] }).size).toBe(0);
});

it('разводит ручную и пробную высоту повторного плана, не меняет невыбранные следы', () => {
  const lower = { ...row, zone: 'tower' as const, vertical_zone: null, vertical_top_mm: null };
  const upper = { ...lower, top_mm: 3000, thickness_mm: 200 };
  const view = site.views['6.1']!;
  const original = {
    ...site,
    levels: [lower, upper],
    views: {
      ...site.views,
      '6.1': { ...view, verticals_m: [...view.verticals_m, ...view.verticals_m] },
    },
  };
  const heights: CadDraftHeightsRead = {
    version: 1,
    inputs_sha256: 'a'.repeat(64),
    levels: {
      [siteKey(lower)]: {
        thickness_mm: 250,
        height_mm: null,
        parts_mm: { '1': 1500 },
        manual: false,
        next_label: 'Этаж 2',
        next_top_mm: 3000,
        next_thickness_mm: 200,
        suggested_mm: 2950,
        can_undo: true,
        source: '',
      },
    },
  };
  const data = withDraftHeights(original, heights);
  const plan = sitePlan(data, 'all', 'both', null, true, false, null, undefined, heights, true)!;
  const [a, b] = plan.floors;
  expect(a!.maskVerticals?.map((x) => [x.probe, x.depth])).toEqual([
    ['estimate', 2.95],
    ['edited', 1.5],
  ]);
  expect(b!.maskVerticals?.every((x) => !x.depth && !x.probe)).toBe(true);
  expect(a!.slabTop - a!.slabBottom).toBeCloseTo(0.25);
  expect(original.levels[0]!.thickness_mm).toBeNull();
  const geometry = buildFloor(a!, 0)!.meshes.get('edited')!.geometry;
  geometry.computeBoundingBox();
  expect(geometry.boundingBox!.max.y - geometry.boundingBox!.min.y).toBeCloseTo(1.5);
  const solo = sitePlan(
    data,
    'all',
    'both',
    siteKey(lower),
    true,
    false,
    null,
    undefined,
    heights,
    false,
  )!;
  expect(solo.floors[0]!.maskVerticals?.map((x) => x.depth)).toEqual([undefined, 1.5]);
});

it('замыкает пробные стены под условной плитой и возвращает поверхности без пробы', () => {
  const lower = { ...row, zone: 'tower' as const, vertical_zone: null, vertical_top_mm: null };
  const upper = { ...lower, top_mm: lower.top_mm + 3360 };
  const data = { ...site, levels: [lower, upper] };
  const heights: CadDraftHeightsRead = {
    version: 0,
    inputs_sha256: 'a'.repeat(64),
    levels: Object.fromEntries(
      data.levels.map((r) => [
        siteKey(r),
        {
          thickness_mm: null,
          suggested_thickness_mm: 200,
          height_mm: null,
          parts_mm: {},
          manual: false,
          next_label: null,
          next_top_mm: r.top_mm + 3360,
          next_thickness_mm: null,
          suggested_mm: 3160,
          can_undo: false,
          source: '',
        },
      ]),
    ),
  };
  const preview = sitePlan(
    data,
    'all',
    'both',
    null,
    false,
    false,
    null,
    undefined,
    heights,
    true,
  )!;
  const [a, b] = preview.floors;
  expect(a!.maskVerticals?.[0]?.top).toBeCloseTo(b!.slabBottom);
  expect(b!.slabTop - b!.slabBottom).toBeCloseTo(0.2);
  expect(b!.surfaceOnly).toBe(false);
  expect(buildFloor(b!, 0)!.meshes.has('assumed')).toBe(true);
  expect(buildFloor(a!, 0)!.meshes.has('estimate')).toBe(true);
  const gaps = unconfirmedIntervals(data);
  const source = sitePlan(data, 'all', 'both', null, false, false, null, gaps, heights, false)!;
  expect(source.floors[1]!.surfaceOnly).toBe(true);
  expect(source.floors[0]!.maskVerticals?.[0]?.depth).toBeUndefined();
  expect(buildFloor(source.floors[0]!, 0)!.meshes.has('interval')).toBe(true);
});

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

it('показывает связанные плиты на своих отметках без соседнего дополнительного вида', () => {
  const lower = { ...row, slab_view: '4.1', top_mm: -1800 };
  const parts = site.views['5.1']!.slabs_m;
  const fill = { source: 'fill' as const, parts_m: parts, top_mm: -1800, thickness_mm: 300 };
  const data: CadMaskSiteRead = {
    ...site,
    levels: [lower, ...site.levels],
    views: { ...site.views, '4.1': site.views['5.1']! },
    trial: {
      accepted: false,
      sha256: 'e'.repeat(64),
      views: {
        '4.1': { patches: [fill], pages: [5] },
        '5.1': { patches: [fill, { ...fill, top_mm: -150 }] },
      },
    },
  };
  expect(sharedSlab(data, lower)).toBe(row);
  expect(sharedSlab(data, row)).toBe(lower);
  const plan = sitePlan(data, 'underground', 'slabs', [siteKey(lower), siteKey(row)], true);
  expect(plan?.floors.map((f) => f.floor.base_z_mm)).toEqual([-1800, -150]);
  expect(plan?.size.height).toBeCloseTo(1.95);
  expect(plan?.explodedLabels).toBeUndefined();
  data.trial!.views['4.1']!.pages = [];
  expect(sharedSlab(data, row)).toBeUndefined();
});

it('сохраняет цвета перепадов при изоляции и отличает допущения от утолщений', () => {
  const podium = { ...row, zone: 'podium' as const };
  const parts = site.views['5.1']!.slabs_m;
  const data: CadMaskSiteRead = {
    ...site,
    levels: [podium],
    trial: {
      accepted: false,
      sha256: 'c'.repeat(64),
      views: {
        '5.1': {
          patches: [
            { source: 'fill', parts_m: parts, top_mm: 1000, thickness_mm: 200 },
            { source: 'fill', parts_m: parts, top_mm: 2000, thickness_mm: 250 },
            { source: 'frame', parts_m: parts, top_mm: 2000, thickness_mm: 450 },
            { source: 'remainder_assumed', parts_m: parts, top_mm: 2000, thickness_mm: 250 },
          ],
        },
      },
    },
  };
  const tones = (top: number | null) =>
    sitePlan(data, 'podium', 'slabs', siteKey(podium), true, false, top)?.floors[0]?.levels.map(
      (level) => level.tone,
    );
  expect(tones(null)).toEqual(['lower', 'upper', 'thickening', 'assumed']);
  expect(tones(2000)).toEqual(['upper', 'thickening', 'assumed']);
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
  expect([...entry.meshes.keys()].sort()).toEqual([
    'addition',
    'monolith',
    'surface',
    'underground',
  ]);
  expect(cut?.levels[0]?.tone).toBe(spec.levels[0]?.tone);
  const basement = sitePlan(data, 'underground', 'both', null, true)!;
  expect(basement.explodedLabels?.[0]?.floorKey).toBe(siteKey(row));
  expect(basement.explodedLabels?.[0]?.text).toContain('Покрытие');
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
