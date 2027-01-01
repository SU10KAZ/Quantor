import * as THREE from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { arGeometries, withoutKinds, type ArKind, type IArFloor } from './building-kinds';
import {
  AR_CANDIDATE_OPACITY,
  LIFT_SHAFT_OPACITY,
  readBuildingViewerColors,
} from './building-viewer-colors';
import { buildViewerPlan, type IViewerPlan } from './building-viewer-geometry';
import { createBuildingViewer, type IBuildingViewer } from './building-viewer-scene';

// WebGL в jsdom нет: рендерер - заглушка, которая запоминает сцену.
const rendered: { scene: THREE.Scene | null } = { scene: null };
vi.mock('three', async (importOriginal) => {
  const actual = await importOriginal<typeof THREE>();
  class FakeRenderer {
    readonly domElement = document.createElement('canvas');
    setPixelRatio(): void {}
    setClearColor(): void {}
    setSize(): void {}
    render(scene: THREE.Scene): void {
      rendered.scene = scene;
    }
    dispose(): void {}
    forceContextLoss(): void {}
  }
  return { ...actual, WebGLRenderer: FakeRenderer };
});

const rect = (x0: number, y0: number, x1: number, y1: number): number[][] => [
  [x0, y0],
  [x1, y0],
  [x1, y1],
  [x0, y1],
];

const PLAIN: IArFloor = {
  job_id: 'j1',
  revision_id: 'r1',
  document_id: 'd1',
  page_index: 0,
  view: 0,
  label: '1 этаж',
  elevation_known: true,
  base_z_mm: 0,
  floor_z_mm: 0,
  floor_height_mm: 3000,
  floor_height_known: true,
  slab_thickness_mm: 200,
  slab_thickness_known: true,
  outline: rect(0, 0, 10000, 6000),
  outline_source: 'slab',
  bbox: [0, 0, 10000, 6000],
  corps: null,
  section: null,
  group_key: 'k1',
  group_label: 'К1',
  offset_mm: [0, 0],
  alignment: 'reference',
  alignment_axes: [],
  alignment_message: null,
  walls: [{ id: 'w1', kind: 'masonry', shell: rect(0, 0, 10000, 200) }],
};

const DOOR = {
  opening_id: 'd1',
  shell: rect(3000, 0, 4000, 200),
  opening_height_mm: 2100,
  width_mm: 1000,
  z_bottom_mm: 0,
  z_top_mm: 2100,
  resolution_source: 'auto_parsed',
};

const FLOOR: IArFloor = {
  ...PLAIN,
  doors: [
    DOOR,
    { ...DOOR, opening_id: 'd2', resolution_source: 'skill_assumption' },
    { ...DOOR, opening_id: 'd3', excluded_reason: 'no_gap' },
    { ...DOOR, opening_id: 'l1', kind: 'lift_door', resolution_source: 'rule_derived' },
  ],
  lintels: [
    {
      opening_id: 'd1',
      shell: DOOR.shell,
      z_bottom_mm: 2100,
      z_top_mm: 2800,
      resolution_source: 'rule_derived',
    },
  ],
  stairs: [
    {
      stair_id: 's1',
      from_storey_key: 'k1:z0',
      to_storey_key: 'k1:z3000',
      z_bottom_mm: 0,
      z_top_mm: 3000,
      resolution_source: 'skill_assumption',
      flights: [
        {
          flight_id: 'f1',
          role: 'single',
          start_xy_mm: [1000, 2000],
          end_xy_mm: [4000, 2000],
          width_mm: 1200,
          riser_count: 11,
          tread_count: 10,
          z_bottom_mm: 0,
          z_top_mm: 3000,
        },
      ],
      landings: [{ landing_id: 'p1', shell_mm: rect(4000, 1400, 5000, 2600), z_top_mm: 3000 }],
    },
  ],
  lift_shafts: [
    {
      shaft_id: 'x1',
      zone_shell: rect(7000, 3000, 9000, 5000),
      z_top_mm: 9000,
      storey_keys: ['k1:z0', 'k1:z3000'],
      resolution_source: 'rule_derived',
    },
  ],
};

const planOf = (floor: IArFloor): IViewerPlan => {
  const plan = buildViewerPlan([floor]);
  if (plan === null) throw new Error('план не построен');
  return plan;
};

const boxOf = (plan: IViewerPlan, kind: ArKind): THREE.Box3 => {
  const [spec] = plan.floors;
  const item = spec && arGeometries(spec).find((part) => part.kind === kind);
  if (!item) throw new Error(`нет геометрии ${kind}`);
  item.geometry.computeBoundingBox();
  return item.geometry.boundingBox ?? new THREE.Box3();
};

describe('геометрия АР', () => {
  // Центр здания: (5000; 3000) в плане и 1400 мм по высоте.
  it('дверь, лестница и доля шахты стоят на своих местах', () => {
    const plan = planOf(FLOOR);
    const door = boxOf(plan, 'doors');
    expect([door.min.x, door.max.x]).toEqual([expect.closeTo(-2), expect.closeTo(-1)]);
    expect([door.min.z, door.max.z]).toEqual([expect.closeTo(2.8), expect.closeTo(3)]);
    expect([door.min.y, door.max.y]).toEqual([expect.closeTo(-1.4), expect.closeTo(0.7)]);
    const stair = boxOf(plan, 'stairs');
    expect([stair.min.x, stair.max.x]).toEqual([expect.closeTo(-4), expect.closeTo(0)]);
    expect([stair.min.z, stair.max.z]).toEqual([expect.closeTo(0.4), expect.closeTo(1.6)]);
    expect([stair.min.y, stair.max.y]).toEqual([expect.closeTo(-1.4), expect.closeTo(1.6)]);
    // Шахта выше этажа: на этаже только его часть, приямок не достраивается.
    const shaft = boxOf(plan, 'shafts');
    expect([shaft.min.y, shaft.max.y]).toEqual([expect.closeTo(-1.4), expect.closeTo(1.6)]);
  });

  it('сдвиг здания на «Всём объекте» двигает и элементы АР', () => {
    const plan = planOf(FLOOR);
    const floors = plan.floors.map((spec) => ({
      ...spec,
      shell: spec.shell.map(([u, v]) => [u + 10, v] as const),
      slabTop: spec.slabTop + 2,
    }));
    const door = boxOf({ ...plan, floors }, 'doors');
    expect(door.min.x).toBeCloseTo(8);
    expect(door.min.y).toBeCloseTo(0.6);
  });

  it('полей АР нет, они пусты или непригодны - геометрии нет', () => {
    const count = (floor: IArFloor): number => planOf(floor).floors.flatMap(arGeometries).length;
    expect(count(PLAIN)).toBe(0);
    expect(count({ ...PLAIN, doors: [], lintels: [], stairs: [], lift_shafts: [] })).toBe(0);
    const stair = { stair_id: 's', from_storey_key: 'a', to_storey_key: 'b' };
    expect(
      count({
        ...PLAIN,
        doors: [{ ...DOOR, shell: [] }],
        stairs: [{ ...stair, z_bottom_mm: 0, z_top_mm: 0 }],
      }),
    ).toBe(0);
  });
});

describe('просмотрщик объекта: элементы АР', () => {
  let host: HTMLDivElement;
  let viewer: IBuildingViewer;

  type FloorMesh = THREE.Mesh<THREE.BufferGeometry, THREE.MeshLambertMaterial>;
  const meshes = (): FloorMesh[] => {
    const found: FloorMesh[] = [];
    rendered.scene?.traverse((object) => {
      if (object instanceof THREE.Mesh && typeof object.userData.floorKey === 'string')
        found.push(object as FloorMesh);
    });
    return found;
  };
  const opacities = (): number[] =>
    meshes()
      .map((mesh) => mesh.material.opacity)
      .sort((a, b) => a - b);
  const show = (floor: IArFloor): void => {
    viewer.setPlan(planOf(floor), readBuildingViewerColors());
  };

  beforeEach(async () => {
    host = document.createElement('div');
    document.body.appendChild(host);
    viewer = createBuildingViewer(host, {
      reducedMotion: true,
      onHover: () => undefined,
      onSelect: () => undefined,
      onOpenDetail: () => undefined,
    });
    show(FLOOR);
    await vi.waitFor(() => expect(rendered.scene).not.toBeNull());
  });

  afterEach(() => {
    viewer.dispose();
    vi.restoreAllMocks();
    host.remove();
    rendered.scene = null;
  });

  it('допущения бледнее подтверждённых, шахта полупрозрачна', () => {
    // Непрозрачны плита, кладка, дверь, дверь лифта и перемычка; по допущению - дверь и лестница.
    const candidate = AR_CANDIDATE_OPACITY;
    expect(opacities()).toEqual([candidate, candidate, LIFT_SHAFT_OPACITY, 1, 1, 1, 1, 1]);
  });

  it('при выборе другого этажа приглушаются, допущения остаются бледнее', () => {
    viewer.setStyle('другой этаж', null);
    const candidate = AR_CANDIDATE_OPACITY;
    expect(opacities()).toEqual([candidate, candidate, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3]);
  });

  it('скрытый вид уходит из сцены, этаж без АР остаётся прежним', () => {
    const [hidden] = withoutKinds([FLOOR], new Set(['doors', 'shafts'] as const));
    if (hidden) show(hidden);
    expect(opacities()).toEqual([AR_CANDIDATE_OPACITY, 1, 1, 1, 1]);
    show(PLAIN);
    expect(opacities()).toEqual([1, 1]);
  });

  it('геометрия и материалы освобождаются при смене модели и в dispose', () => {
    const spies = () =>
      meshes().flatMap((mesh) => [
        vi.spyOn(mesh.geometry, 'dispose'),
        vi.spyOn(mesh.material, 'dispose'),
      ]);
    const first = spies();
    expect(first).toHaveLength(16);
    viewer.setPlan(null, readBuildingViewerColors());
    for (const spy of first) expect(spy).toHaveBeenCalledTimes(1);
    show(FLOOR);
    const second = spies();
    expect(second).toHaveLength(16);
    viewer.dispose();
    for (const spy of second) expect(spy).toHaveBeenCalledTimes(1);
  });
});
