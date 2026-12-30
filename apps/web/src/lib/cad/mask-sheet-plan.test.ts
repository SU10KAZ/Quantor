import type { CadMonolithSheetMasksRead, CadSlabPreviewRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { buildFloor } from './building-viewer-floor';
import { viewerBounds } from './building-viewer-geometry';
import { schematicPlan, sheetViews, SHEET_WITH_BEAMS, UNASSIGNED_BEAMS } from './mask-sheet-plan';
import { DEFAULT_MONOLITH_VISIBLE_LAYERS as layers } from './monolith-painter';
import { slabPlan } from './slab-preview';

const rect = (w: number, h: number): [number, number][] => [
  [0, 0],
  [w, 0],
  [w, h],
  [0, h],
  [0, 0],
];
const opening: [number, number][] = [
  [1, 1],
  [2, 1],
  [2, 2],
  [1, 2],
  [1, 1],
];

it('показывает отдельный вид повёрнутого листа без плиты и не заполняет шахту', () => {
  const masks: CadMonolithSheetMasksRead = {
    revision_id: 'r',
    page_index: 2,
    sheet_kind: 'combined',
    mask_status: 'needs_review',
    rotation: 90,
    page_size_pt: [100, 50],
    window_pt: null,
    elements: [
      { id: 'a', element_class: 'slab', details: { view: '2.1' }, polygons_pt: [[rect(30, 50)]] },
      {
        id: 'b',
        element_class: 'core_candidate',
        details: { view: '2.2' },
        polygons_pt: [[rect(4, 8), opening]],
      },
      { id: 'c', element_class: 'review', details: { view: '2.3' }, polygons_pt: [[rect(1, 1)]] },
    ],
  };
  expect(sheetViews(masks)).toEqual(['2.1', '2.2']);
  const plan = schematicPlan(masks, '2.2', layers)!;
  expect(plan.size.width / plan.size.depth).toBeCloseTo(2);
  const floor = plan.floors[0]!;
  expect(floor.maskVerticals?.[0]?.holes).toHaveLength(1);
  expect([...buildFloor(floor, 0)!.meshes.keys()]).toEqual(['monolith']);
  expect(schematicPlan(masks, '2.2', { ...layers, wall: false })).toBeNull();
});

it('отдельный этаж сохраняет высоту из сборки, у разрыва остаётся плоский след', () => {
  const row = {
    grid: '1',
    view: '2.1',
    floor: 3,
    top_mm: 9000,
    thickness_mm: 200,
    vertical_top_mm: 11750,
    area_m2: 100,
    volume_m3: 20,
    section_page: 5,
    holes: 0,
  };
  const data: CadSlabPreviewRead = {
    document_id: 'd',
    filename: 'a.pdf',
    revision_id: 'r',
    source_sha256: 's',
    snapshot_sha256: 'a',
    inputs_sha256: 'b',
    mode: 'assumed_masks_only',
    accepted: false,
    excluded: {},
    floors: [row],
    by_grid_m3: { '1': 20 },
    total_m3: 20,
    shapes_m: { '2.1': [[rect(10, 10)]] },
    verticals_m: { '2.1': [{ id: 'w', kind: 'wall', polygons_m: [[rect(3, 5), opening]] }] },
  };
  for (const height of [2.75, 0]) {
    const plan = slabPlan(data, [{ ...row, vertical_top_mm: height ? 11750 : null }], 'verticals');
    const meshes = buildFloor(plan.floors[0]!, 0)!.meshes;
    expect([...meshes.keys()]).toEqual(['monolith']);
    const geometry = meshes.get('monolith')!.geometry;
    geometry.computeBoundingBox();
    const box = geometry.boundingBox!;
    expect(box.max.y - box.min.y).toBeCloseTo(height);
    expect(box.min.x).toBeCloseTo(-5);
    expect(box.max.x).toBeCloseTo(-2);
  }
  data.stairs = [
    {
      grid: row.grid,
      floor: row.floor,
      view: row.view,
      top_mm: 11950,
      lower_m: Array.from({ length: 10 }, (_, i) => [
        [2, i * 0.3],
        [3, i * 0.3],
      ]),
      upper_m: Array.from({ length: 10 }, (_, i) => [
        [3.2, (9 - i) * 0.3],
        [4.2, (9 - i) * 0.3],
      ]),
      landing_m: [
        [2, 2.7],
        [4.2, 2.7],
        [4.2, 4],
        [2, 4],
      ],
      inferred: [3, 4],
    },
  ];
  const solo = slabPlan(data, [row], 'stairs');
  const flight = solo.floors[0]!;
  const meshes = buildFloor(flight, 0)!.meshes;
  expect([...meshes.keys()]).toEqual(['step', 'stairGap']);
  expect(flight.stairs?.[10]?.top).toBeCloseTo(flight.slabTop + 1.475);
  expect(flight.stairs?.at(-1)?.top).toBeCloseTo(flight.wallTop + 0.2);
  expect(meshes.get('stairGap')?.geometry.getAttribute('position').count).toBe(24);
  expect(solo.size.width).toBeCloseTo(2.2);
  expect(slabPlan(data, [{ ...row, contact_hold: 'Нет опоры' }]).floors[0]?.stairs).toHaveLength(0);
  expect(slabPlan(data, [{ ...row, floor: 4 }]).floors[0]?.stairs).toHaveLength(0);
});

it('не берёт в 3D листа вертикаль вне сетки осей', () => {
  const column = (id: string, x: number, details: Record<string, unknown> = {}) => ({
    id,
    element_class: 'column',
    details: { view: '1.1', ...details },
    polygons_pt: [[rect(4, 4).map(([a, b]): [number, number] => [a + x, b])]],
  });
  const masks: CadMonolithSheetMasksRead = {
    revision_id: 'r',
    page_index: 1,
    sheet_kind: 'vertical',
    mask_status: 'needs_review',
    rotation: 0,
    page_size_pt: [100, 50],
    window_pt: null,
    elements: [column('a', 0), column('b', 40, { outside_grid: true })],
  };
  const floor = schematicPlan(masks, '1.1', layers)!.floors[0]!;
  expect(floor.maskVerticals).toHaveLength(1);
  const onlyOutside = { ...masks, elements: [column('b', 40, { outside_grid: true })] };
  expect(schematicPlan(onlyOutside, '1.1', layers)).toBeNull();
});

const beamSheet: CadMonolithSheetMasksRead = {
  revision_id: 'r',
  page_index: 2,
  sheet_kind: 'horizontal',
  mask_status: 'needs_review',
  rotation: 90,
  page_size_pt: [100, 50],
  window_pt: null,
  elements: [
    {
      id: 'beam',
      element_class: 'beam',
      details: { view: '2.1', reason: 'no_own_label', volume_below_slab_m3: null },
      polygons_pt: [[rect(4, 20), opening], [rect(4, 5).map(([x, y]) => [x + 5, y])]],
    },
  ],
};

it('лист только с балкой без высоты сохраняет поворот, обе части, вырез и общий id', () => {
  expect(sheetViews(beamSheet)).toEqual(['2.1']);
  const plan = schematicPlan(beamSheet, '2.1', layers)!;
  const floor = plan.floors[0]!;
  expect(floor.hideSlab).toBe(true);
  expect(floor.maskVerticals).toEqual([]);
  expect(floor.maskBeams?.map((b) => b.id)).toEqual(['beam', 'beam']);
  expect(floor.maskBeams?.[0]?.holes).toHaveLength(1);
  expect(plan.size.width / plan.size.depth).toBeCloseTo(20 / 9);
  const meshes = buildFloor(floor, 0)!.meshes;
  expect([...meshes.keys()]).toEqual(['beam']);
  const geometry = meshes.get('beam')!.geometry;
  geometry.computeBoundingBox();
  expect(geometry.boundingBox!.min.y).toBeCloseTo(-plan.size.height);
  expect(geometry.boundingBox!.max.y).toBeCloseTo(0);
  expect(geometry.userData.ranges).toMatchObject([{ id: 'beam' }, { id: 'beam' }]);
  expect(schematicPlan(beamSheet, '2.1', { ...layers, beam: false })).toBeNull();
  expect(schematicPlan(beamSheet, '2.2', layers)).toBeNull();
});

it('условная балка лежит под плитой и не получает высоту из объёма или толщины плиты', () => {
  const beam = beamSheet.elements[0]!;
  const slab = { ...beam, element_class: 'slab', id: 's', polygons_pt: [[rect(20, 40)]] };
  const make = (details: Record<string, unknown>) =>
    schematicPlan(
      { ...beamSheet, elements: [slab, { ...beam, details: { ...beam.details, ...details } }] },
      '2.1',
      layers,
    )!;
  const plan = make({});
  expect(make({ volume_below_slab_m3: 10, plate_mm: 300, reason: 'labels_conflict' })).toEqual(
    plan,
  );
  const floor = plan.floors[0]!;
  const built = buildFloor(floor, 0)!;
  const shape = built.meshes.get('beam')!.geometry;
  shape.computeBoundingBox();
  expect(shape.boundingBox!.max.y).toBeCloseTo(floor.slabBottom);
  expect(shape.boundingBox!.min.y).toBeLessThan(floor.slabBottom);
  expect(shape.boundingBox!.min.y).toBeCloseTo(-plan.size.height);
  expect(viewerBounds(plan, false).center[1]).toBeCloseTo(-plan.size.height / 2);
  expect(floor.levels.map(({ id }) => id)).toEqual(['s']);
});

it('отдельно показывает балки без вида, не смешивает с другими видами и листами', () => {
  const beam = beamSheet.elements[0]!;
  const masks = {
    ...beamSheet,
    elements: [
      beam,
      { ...beam, id: 'foreign', details: { view: '3.1' } },
      { ...beam, id: 'loose', details: {} },
      {
        ...beam,
        id: 'bad',
        polygons_pt: [
          [
            [
              [0, 0],
              [1, 1],
              [2, 2],
            ],
          ],
        ],
      },
      { ...beam, id: 'open', polygons_pt: [[rect(3, 5).slice(0, -1)]] },
      { ...beam, id: 'other', details: { view: '2.2' } },
    ],
  };
  expect(sheetViews(masks)).toEqual(['2.1', UNASSIGNED_BEAMS, '2.2']);
  const ids = (view: string) =>
    schematicPlan(masks, view, layers)?.floors[0]?.maskBeams?.map(({ id }) => id);
  expect(ids('2.1')).toEqual(['beam', 'beam', 'open']);
  expect(ids(UNASSIGNED_BEAMS)).toEqual(['loose', 'loose']);
  expect(ids('2.2')).toEqual(['other', 'other']);
  expect(ids('3.1')).toBeUndefined();
});

it('показывает балки без вида вместе с единственной плитой PDF, сам вид остаётся без этих балок', () => {
  const beam = beamSheet.elements[0]!;
  const masks = {
    ...beamSheet,
    elements: [
      { ...beam, id: 'slab', element_class: 'slab' },
      { ...beam, details: {} },
    ],
  };
  expect(sheetViews(masks)[0]).toBe(SHEET_WITH_BEAMS);
  const floor = schematicPlan(masks, SHEET_WITH_BEAMS, layers)?.floors[0];
  expect(floor?.maskBeams).toHaveLength(2);
  expect(floor?.levels.length).toBeGreaterThan(0);
  expect(schematicPlan(masks, '2.1', layers)?.floors[0]?.maskBeams?.length ?? 0).toBe(0);
});
