import type { CadMonolithSheetMasksRead, CadSlabPreviewRead } from '@quantor/api-client';
import { expect, it } from 'vitest';

import { buildFloor } from './building-viewer-floor';
import { schematicPlan, sheetViews } from './mask-sheet-plan';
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
