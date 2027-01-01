import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import * as THREE from 'three';
import { describe, expect, it } from 'vitest';

import { buildBuildingPlan, floorKey } from '@/lib/cad/building3d-geometry';

import {
  calcRefOf,
  createBuildingCalcCache,
  floorViewKey,
  floorsOfLayer,
  sameCalcObject,
  sceneShiftOf,
} from './building-calc-layer';
import { element, layer, polyline, product } from './fixtures';

const rect = (x0: number, y0: number, x1: number, y1: number): number[][] => [
  [x0, y0],
  [x1, y0],
  [x1, y1],
  [x0, y1],
];

const floor = (patch: Partial<CadBuilding3dFloorRead> = {}): CadBuilding3dFloorRead => ({
  job_id: 'j1',
  revision_id: 'r1',
  document_id: 'd1',
  page_index: 0,
  view: 0,
  label: '15 этаж',
  elevation_known: true,
  base_z_mm: 3000,
  floor_z_mm: 3000,
  floor_height_mm: 3000,
  floor_height_known: true,
  slab_thickness_mm: 200,
  slab_thickness_known: true,
  // Контур этажа уже в системе здания: вид сдвинут на offset_mm.
  outline: rect(5000, 7000, 15000, 13000),
  outline_source: 'slab',
  bbox: [5000, 7000, 15000, 13000],
  corps: null,
  section: null,
  group_key: 'g',
  group_label: 'Корпус',
  offset_mm: [5000, 7000],
  alignment: 'axes',
  alignment_axes: [],
  alignment_message: null,
  ...patch,
});

describe('слой «Расчёты» в 3D здания', () => {
  it('этажи расчёта - те, ключ вида которых есть у версии', () => {
    const floors = [floor(), floor({ page_index: 1 }), floor({ revision_id: 'r2' })];
    const picked = floorsOfLayer({ view_keys: ['r1:1:0', 'r2:0:0'] }, floors);
    expect(picked.map(floorViewKey)).toEqual(['r1:1:0', 'r2:0:0']);
  });

  it('сдвиг сцены берётся из плана: контур в мм и в метрах плана', () => {
    const plan = buildBuildingPlan([floor()]);
    const spec = plan?.floors[0];
    if (!plan || !spec) throw new Error('нет плана');
    // Центр здания (10000, 10000), отметка центра по высоте: (3000 - 200 + 6000) / 2 = 4400.
    const shift = sceneShiftOf(spec);
    expect(shift?.u).toBeCloseTo(-10);
    expect(shift?.v).toBeCloseTo(-10);
    expect(shift?.h).toBeCloseTo(-4.4);
  });

  it('геометрия встаёт на этаж: +offset_mm по плану, z + base_z_mm по высоте', () => {
    const plan = buildBuildingPlan([floor()]);
    if (!plan) throw new Error('нет плана');
    const line = polyline({
      shape: null,
      dn_mm: null,
      pts: [
        [1000, 2000, 300],
        [3000, 2000, 300],
      ],
    });
    const cache = createBuildingCalcCache();
    const groups = cache.sync(
      plan,
      [{ floorKey: floorKey(floor()), layer: layer({ polylines: [line], elements: [] }) }],
      'dark',
    );
    const group = groups.get(floorKey(floor()));
    if (!group) throw new Error('нет группы этажа');
    const box = new THREE.Box3().setFromObject(group);
    // Вид (1000..3000, 2000) + (5000, 7000) = (6000..8000, 9000) мм здания; центр (10000, 10000).
    expect(box.min.x).toBeCloseTo(-4);
    expect(box.max.x).toBeCloseTo(-2);
    // Z сцены = -(y - cy) / 1000 = 1.
    expect(box.min.z).toBeCloseTo(1);
    // Высота: (3000 + 300 - 4400) / 1000 = -1.1 - чистый пол плюс 300 мм над ним в сцене.
    expect(box.min.y).toBeCloseTo(-1.1);
    cache.dispose();
    expect(group.children).toHaveLength(0);
  });

  it('повёрнутый этаж: геометрия встаёт как R(rotation_deg) · вид + offset_mm', () => {
    const turned = floor({ rotation_deg: 90 });
    const plan = buildBuildingPlan([turned]);
    if (!plan) throw new Error('нет плана');
    const line = polyline({
      shape: null,
      dn_mm: null,
      pts: [
        [1000, 2000, 300],
        [3000, 2000, 300],
      ],
    });
    const cache = createBuildingCalcCache();
    const groups = cache.sync(
      plan,
      [{ floorKey: floorKey(turned), layer: layer({ polylines: [line], elements: [] }) }],
      'dark',
    );
    const group = groups.get(floorKey(turned));
    if (!group) throw new Error('нет группы этажа');
    const box = new THREE.Box3().setFromObject(group);
    // Вид (1000..3000, 2000) -> R(90): (-2000, 1000..3000) + (5000, 7000) = (3000, 8000..10000) мм
    // здания; центр (10000, 10000): X сцены = -7, Z сцены = -(y - cy) / 1000 = 2..0.
    expect(box.min.x).toBeCloseTo(-7);
    expect(box.max.x).toBeCloseTo(-7);
    expect(box.min.z).toBeCloseTo(0);
    expect(box.max.z).toBeCloseTo(2);
    cache.dispose();
  });

  it('этаж без расчёта группы не получает', () => {
    const plan = buildBuildingPlan([
      floor(),
      floor({ page_index: 1, base_z_mm: 6000, floor_z_mm: 6000 }),
    ]);
    if (!plan) throw new Error('нет плана');
    const cache = createBuildingCalcCache();
    const groups = cache.sync(
      plan,
      [{ floorKey: floorKey(floor({ page_index: 1 })), layer: layer() }],
      'dark',
    );
    expect([...groups.keys()]).toEqual([floorKey(floor({ page_index: 1 }))]);
    cache.dispose();
  });

  describe('перестраивается только изменённое', () => {
    const upper = floor({ page_index: 1, base_z_mm: 6000, floor_z_mm: 6000 });
    const [low, high] = [floorKey(floor()), floorKey(upper)];
    const planOf = (floors: CadBuilding3dFloorRead[]) => {
      const plan = buildBuildingPlan(floors);
      if (!plan) throw new Error('нет плана');
      return plan;
    };
    const plan = planOf([floor(), upper]);
    const one = layer();
    const two = layer({ calc_id: 'c2', version_id: 'v2' });
    const children = (groups: ReadonlyMap<string, THREE.Group>, key: string) => [
      ...(groups.get(key)?.children ?? []),
    ];
    const spyDispose = (root: THREE.Object3D | undefined) => {
      let count = 0;
      root?.traverse((object) => {
        if (object instanceof THREE.Mesh) {
          (object as THREE.Mesh).geometry.addEventListener('dispose', () => (count += 1));
        }
      });
      return () => count;
    };

    it('новая порция: прежние группы и геометрия те же, даже если подпись расчёта новая', () => {
      const cache = createBuildingCalcCache();
      const first = cache.sync(plan, [{ floorKey: low, layer: one }], 'dark');
      const [kept] = children(first, low);
      const disposed = spyDispose(kept);
      const second = cache.sync(
        plan,
        [
          { floorKey: low, layer: { ...one, title: 'Другое имя' } },
          { floorKey: low, layer: two },
          { floorKey: high, layer: one },
        ],
        'dark',
      );
      expect(second.get(low)).toBe(first.get(low));
      expect(children(second, low)[0]).toBe(kept);
      expect(children(second, low)).toHaveLength(2);
      expect(children(second, high)).toHaveLength(1);
      expect(disposed()).toBe(0);
      cache.dispose();
      expect(disposed()).toBeGreaterThan(0);
    });

    it('снятый расчёт освобождается, соседний остаётся; пустой этаж уходит', () => {
      const cache = createBuildingCalcCache();
      const first = cache.sync(
        plan,
        [
          { floorKey: low, layer: one },
          { floorKey: low, layer: two },
          { floorKey: high, layer: two },
        ],
        'dark',
      );
      const [a, b] = children(first, low);
      const [freeA, freeB] = [spyDispose(a), spyDispose(b)];
      const second = cache.sync(plan, [{ floorKey: low, layer: one }], 'dark');
      expect(children(second, low)).toEqual([a]);
      expect(second.has(high)).toBe(false);
      expect(freeA()).toBe(0);
      expect(freeB()).toBeGreaterThan(0);
      cache.dispose();
    });

    it('новые данные, тема или место этажа - геометрия строится заново', () => {
      const cache = createBuildingCalcCache();
      const item = [{ floorKey: low, layer: one }];
      const fresh = [{ floorKey: low, layer: { ...one, polylines: [polyline()] } }];
      const built = [
        () => cache.sync(plan, item, 'dark'),
        () => cache.sync(plan, item, 'light'),
        () => cache.sync(plan, fresh, 'light'),
        () => cache.sync(planOf([floor({ rotation_deg: 90 }), upper]), fresh, 'light'),
      ].flatMap((step) => children(step(), low));
      // На каждом шаге на этаже ровно одна сборка, и каждый раз новая.
      expect(built).toHaveLength(4);
      expect(new Set(built).size).toBe(4);
      cache.dispose();
    });
  });
});

describe('выбор, оболочки и крепления расчёта в 3D здания', () => {
  const tray = product({ form: 'tray_sheet' });
  const tee = product({ key: 'tee', form: 'tee', title: 'Тройник' });
  const clipped = polyline({
    id: 'L1',
    kind: 'tray',
    shape: 'rect',
    dn_mm: null,
    w_mm: 300,
    h_mm: 100,
    product: 'tray',
    joints: [{ at: 0, product: 'tee' }],
    clip: 'tray',
    clip_step_mm: 500,
    pts: [
      [1000, 2000, 300],
      [5000, 2000, 300],
    ],
  });
  const data = layer({ polylines: [clipped], elements: [], products: [tray, tee] });
  const floors = [
    floor(),
    floor({ job_id: 'j2', label: '16 этаж', base_z_mm: 6000, floor_z_mm: 6000 }),
  ];
  const keys = floors.map((item) => floorKey(item));
  const items = keys.map((key) => ({ floorKey: key, layer: data }));
  const built = () => {
    const plan = buildBuildingPlan(floors);
    if (!plan) throw new Error('нет плана');
    const cache = createBuildingCalcCache();
    const groups = cache.sync(plan, items, 'dark');
    return { plan, cache, groups };
  };
  const hitAt = (object: THREE.Object3D, x: number) =>
    ({ object, faceIndex: 0, point: new THREE.Vector3(x, 0, 0) }) as THREE.Intersection;

  it('попадание даёт этаж, расчёт и id; фасонная деталь - только рядом с вершиной', () => {
    const { cache, groups } = built();
    const [first] = cache.pickables();
    if (!first) throw new Error('нет тел');
    const found = cache.find(hitAt(first, 100));
    expect(found).toMatchObject({ calcId: 'c1', kind: 'polyline', id: 'L1', joint: null });
    expect(groups.has(found?.floorKey ?? '')).toBe(true);
    const box = new THREE.Box3().setFromObject(first);
    const near = {
      object: first,
      faceIndex: 0,
      point: new THREE.Vector3(box.min.x, box.min.y, (box.min.z + box.max.z) / 2),
    } as THREE.Intersection;
    expect(cache.find(near)?.joint).toBe(0);
    expect(found && calcRefOf(items, found)?.products?.product).toBe(tray);
    expect(cache.find(hitAt(new THREE.Mesh(), 0))).toBeNull();
  });

  it('подсветка переживает перестройку; снятие и пропавший объект - без ошибок', () => {
    const { plan, cache, groups } = built();
    const count = () => groups.get(keys[0] ?? '')?.children[0]?.children.length ?? 0;
    const before = count();
    cache.highlight({
      floorKey: keys[0] ?? '',
      calcId: 'c1',
      kind: 'polyline',
      id: 'L1',
      joint: null,
    });
    // Подсветка построителя и широкая осевая поверх всего.
    expect(count()).toBe(before + 2);
    const next = cache.sync(plan, items, 'light');
    expect(next.get(keys[0] ?? '')?.children[0]?.children.length).toBe(before + 2);
    cache.highlight(null);
    expect(next.get(keys[0] ?? '')?.children[0]?.children.length).toBe(before);
    cache.highlight({
      floorKey: keys[0] ?? '',
      calcId: 'c1',
      kind: 'polyline',
      id: 'нет',
      joint: null,
    });
    cache.sync(plan, [], 'light');
    expect(cache.pickables()).toEqual([]);
  });

  it('оболочки переключаются без пересборки', () => {
    const covered = layer({
      polylines: [{ ...clipped, cover: 'cover' }],
      elements: [],
      products: [tray, product({ key: 'cover', form: 'cover' })],
    });
    const cache = createBuildingCalcCache();
    const groups = cache.sync(
      buildBuildingPlan(floors),
      [{ floorKey: keys[0] ?? '', layer: covered }],
      'dark',
    );
    const group = groups.get(keys[0] ?? '')?.children[0];
    const transparent = () =>
      cache
        .pickables()
        .some((mesh) => ((mesh as THREE.Mesh).material as THREE.Material).transparent);
    expect(transparent()).toBe(false);
    cache.setShells('ghost');
    expect(transparent()).toBe(true);
    expect(groups.get(keys[0] ?? '')?.children[0]).toBe(group);
  });

  it('крепления - только у выбранного этажа; смена выбора перестраивает только его пары', () => {
    const { plan, cache } = built();
    const roots = (map: ReadonlyMap<string, THREE.Group>) =>
      keys.map((key) => map.get(key)?.children[0]);
    const clips = (root: THREE.Object3D | undefined) =>
      root?.children.filter(
        (child) => child instanceof THREE.InstancedMesh && child.userData.mepPick === undefined,
      ).length ?? 0;
    const none = roots(cache.sync(plan, items, 'dark', null));
    expect(none.map(clips)).toEqual([0, 0]);
    const first = roots(cache.sync(plan, items, 'dark', keys[0]));
    expect(first.map((root) => clips(root) > 0)).toEqual([true, false]);
    expect(first[1]).toBe(none[1]);
    const second = roots(cache.sync(plan, items, 'dark', keys[1]));
    expect(second.map((root) => clips(root) > 0)).toEqual([false, true]);
  });
});

describe('содержимое, место щелчка и переполнение', () => {
  const pipe = product({ key: 'pipe', form: 'pipe_smooth', od_mm: 50, w_mm: null, h_mm: null });
  const cable = product({ key: 'cable', form: 'cable', od_mm: 12, w_mm: null, h_mm: null });
  const data = layer({
    polylines: [
      polyline({
        kind: 'pipe',
        product: 'pipe',
        contents: [{ product: 'cable', count: 2 }],
        clip: 'pipe',
        clip_step_mm: 500,
        floors: null,
      }),
    ],
    elements: [],
    products: [pipe, cable],
  });
  const floorsOf = (count: number) =>
    Array.from({ length: count }, (_, i) =>
      floor({ job_id: `j${i}`, label: `${i + 1} этаж`, base_z_mm: 3000 * i, floor_z_mm: 3000 * i }),
    );
  const run = (count: number) => {
    const floors = floorsOf(count);
    const plan = buildBuildingPlan(floors);
    if (!plan) throw new Error('нет плана');
    const keys = floors.map((item) => floorKey(item));
    const items = keys.map((key) => ({ floorKey: key, layer: data }));
    const cache = createBuildingCalcCache();
    cache.setShells('ghost');
    const sync = (selected: string | null, all = false) => {
      const groups = cache.sync(plan, items, 'dark', selected, all);
      return keys.map((key) => groups.get(key)?.children[0]);
    };
    return { cache, keys, sync };
  };
  /** Оболочка - один меш, содержимое - вложенная группа. */
  const filled = (root: THREE.Object3D | undefined) =>
    root?.children.some((child) => child.type === 'Group' && child.children[0]?.type === 'Mesh') ??
    false;

  it('до трёх этажей содержимое на всех, больше - только на выбранном', () => {
    expect(run(3).sync(null).map(filled)).toEqual([true, true, true]);
    const { sync, keys } = run(4);
    const none = sync(null);
    expect(none.map(filled)).toEqual([false, false, false, false]);
    const first = sync(keys[0] ?? null);
    expect(first.map(filled)).toEqual([true, false, false, false]);
    expect(first.slice(1)).toEqual(none.slice(1));
    const second = sync(keys[1] ?? null);
    expect(second.map(filled)).toEqual([false, true, false, false]);
    expect(second[2]).toBe(first[2]);
    expect(sync(null, true).map(filled)).toEqual([true, true, true, true]);
  });

  it('то же место - тот же объект и та же фасонная деталь', () => {
    const base = { floorKey: 'f', calcId: 'c1', kind: 'polyline', id: 'L1' } as const;
    expect(sameCalcObject({ ...base, joint: 1 }, { ...base, joint: 1 })).toBe(true);
    expect(sameCalcObject({ ...base, joint: 1 }, { ...base, joint: 2 })).toBe(false);
    expect(sameCalcObject({ ...base, joint: 1 }, { ...base, joint: null })).toBe(false);
  });
});

describe('выбор всей линии', () => {
  const piece = (id: string, y: number) =>
    polyline({
      id,
      kind: 'cable',
      floors: null,
      pts: [
        [1000, y, 300],
        [5000, y, 300],
      ],
    });
  /** Стояк от пола до пола следующего этажа: им этажи и связаны. */
  const riser = polyline({
    id: 'A~3',
    kind: 'cable',
    floors: null,
    pts: [
      [1000, 1000, 0],
      [1000, 1000, 3000],
    ],
  });
  const flat = [piece('A', 1000), piece('A~2', 2000), piece('Б', 3000)];
  const data = layer({ polylines: [...flat, riser], elements: [] });
  const floors = [
    floor(),
    floor({ job_id: 'j2', label: '16 этаж', base_z_mm: 6000, floor_z_mm: 6000 }),
  ];
  const keys = floors.map((item) => floorKey(item));
  const itemsOf = (shown = data) =>
    floors.map((item) => ({
      floorKey: floorKey(item),
      floor: item.label.split(' ')[0] ?? null,
      storey: {
        floorZMm: item.floor_z_mm,
        slabBottomMm: item.base_z_mm - item.slab_thickness_mm,
        placement: { offsetMm: [0, 0] as const, rotationDeg: 0 },
      },
      layer: shown,
    }));
  const items = itemsOf();
  const selection = {
    floorKey: keys[0] ?? '',
    calcId: 'c1',
    kind: 'polyline',
    id: 'A',
    joint: null,
  } as const;

  /** Треугольников в заливках подсветки этажа (прозрачные меши оверлеев). */
  const lit = (group: THREE.Group | undefined): number => {
    let count = 0;
    group?.traverse((object) => {
      if (!(object instanceof THREE.Mesh)) return;
      const mesh = object as THREE.Mesh<THREE.BufferGeometry, THREE.Material>;
      if (mesh.material.opacity !== 0.45) return;
      const { index, attributes } = mesh.geometry;
      count += (index?.count ?? attributes.position?.count ?? 0) / 3;
    });
    return count;
  };

  it('куски подсвечены на всех этажах, чужая линия - нет; габарит - щёлкнутого куска', () => {
    const cache = createBuildingCalcCache();
    const plan = buildBuildingPlan(floors);
    const groups = cache.sync(plan, items, 'dark');
    cache.highlight(selection);
    const own = lit(groups.get(keys[0] ?? ''));
    expect(own).toBeGreaterThan(0);
    // Три куска из четырёх: столько же и на соседнем этаже.
    expect(lit(groups.get(keys[1] ?? ''))).toBe(own);
    const mesh = cache.pickables()[0] as THREE.Mesh;
    expect(own).toBeLessThan((mesh.geometry.index?.count ?? 0) / 3);
    const box = cache.highlightBox();
    expect((box?.max.z ?? 0) - (box?.min.z ?? 0)).toBeLessThan(0.5);
    const next = cache.sync(plan, items, 'light');
    expect(lit(next.get(keys[1] ?? ''))).toBe(own);
    cache.highlight(null);
    expect(keys.map((key) => lit(next.get(key)))).toEqual([0, 0]);
    cache.dispose();
  });

  it('без стыка между этажами подсвечен только этаж щелчка', () => {
    const cache = createBuildingCalcCache();
    const apart = itemsOf(layer({ polylines: flat, elements: [] }));
    const groups = cache.sync(buildBuildingPlan(floors), apart, 'dark');
    cache.highlight(selection);
    expect(lit(groups.get(keys[0] ?? ''))).toBeGreaterThan(0);
    expect(lit(groups.get(keys[1] ?? ''))).toBe(0);
    expect(calcRefOf(apart, selection)?.line).toMatchObject({ totalM: 8, floors: '15' });
    cache.dispose();
  });

  it('связь через непоказанный этаж берётся из переданных расчётов', () => {
    const three = [
      ...floors,
      floor({ job_id: 'j3', label: '17 этаж', base_z_mm: 9000, floor_z_mm: 9000 }),
    ];
    const [low, mid, top] = three.map((item) => ({
      floorKey: floorKey(item),
      floor: item.label.split(' ')[0] ?? null,
      storey: {
        floorZMm: item.floor_z_mm,
        slabBottomMm: item.base_z_mm - item.slab_thickness_mm,
        placement: { offsetMm: [0, 0] as const, rotationDeg: 0 },
      },
      layer: data,
    }));
    if (!low || !mid || !top) throw new Error('нет этажей');
    const cache = createBuildingCalcCache();
    const groups = cache.sync(buildBuildingPlan(three), [low, top], 'dark');
    cache.highlight(selection);
    expect(lit(groups.get(top.floorKey))).toBe(0);
    cache.highlight(selection, [low, top, mid]);
    expect(lit(groups.get(top.floorKey))).toBe(lit(groups.get(low.floorKey)));
    cache.dispose();
  });

  it('карточка получает линию по связанным этажам', () => {
    expect(calcRefOf(items, selection)?.line).toMatchObject({ totalM: 22, floorM: 11 });
  });
});

describe('чистый пол этажа', () => {
  // Пирог пола 100 мм: верх плиты 3000 и 6000, чистый пол 3100 и 6100.
  const floors = [
    floor({ floor_z_mm: 3100 }),
    floor({ job_id: 'j2', label: '16 этаж', base_z_mm: 6000, floor_z_mm: 6100 }),
  ];
  const pipe = polyline({
    shape: null,
    dn_mm: null,
    floors: null,
    pts: [
      [1000, 2000, 0],
      [1000, 2000, 3000],
    ],
  });
  const data = layer({ polylines: [pipe], elements: [] });

  it('труба с z=0 стоит на чистом полу; стояки соседних этажей сходятся без разрыва', () => {
    const plan = buildBuildingPlan(floors);
    if (!plan) throw new Error('нет плана');
    const cache = createBuildingCalcCache();
    const keys = floors.map((item) => floorKey(item));
    const groups = cache.sync(
      plan,
      keys.map((key) => ({ floorKey: key, layer: data })),
      'dark',
    );
    const [low, high] = keys.map((key) => {
      const group = groups.get(key);
      if (!group) throw new Error('нет группы этажа');
      return new THREE.Box3().setFromObject(group);
    });
    if (!low || !high) throw new Error('нет габаритов');
    expect(low.min.y).toBeCloseTo((3100 - plan.center.z) / 1000);
    expect(high.min.y).toBeCloseTo(low.max.y);
    // Плита АР по-прежнему на `base_z_mm`: на пирог ниже трассы.
    const slab = plan.floors.find((spec) => spec.key === keys[0])?.slabTop ?? 0;
    expect(low.min.y - slab).toBeCloseTo(0.1);
    cache.dispose();
  });
});

describe('щелчок по тонкой линии', () => {
  const cable = (id: string, y: number) =>
    polyline({
      id,
      kind: 'cable',
      floors: null,
      pts: [
        [1000, y, 300],
        [5000, y, 300],
      ],
    });
  const tray = polyline({ ...cable('Л1', 2000), id: 'Л1', kind: 'tray' });
  const data = layer({ polylines: [cable('A', 2000), cable('B', 2010), tray], elements: [] });
  const key = floorKey(floor());
  const items = [{ floorKey: key, layer: data }];

  /** Камера смотрит сверху на середину кабелей; `shift` - смещение щелчка в пикселях. */
  const aim = (group: THREE.Group, shift = 0, hidden = false) => {
    const centre = new THREE.Box3().setFromObject(group).getCenter(new THREE.Vector3());
    const camera = new THREE.PerspectiveCamera(40, 800 / 600, 0.1, 1000);
    camera.position.copy(centre).setY(centre.y + 30);
    camera.lookAt(centre);
    camera.updateMatrixWorld();
    const at = { camera, width: 800, height: 600, x: 400, y: 300 + shift };
    return { ...at, hidden: () => hidden, exact: () => null };
  };

  it('в пределах 6 пикселей выбирается ближайшая, соседняя - в пучке; лоток не в счёте', () => {
    const cache = createBuildingCalcCache();
    const group = cache.sync(buildBuildingPlan([floor()]), items, 'dark').get(key);
    if (!group) throw new Error('нет группы');
    const found = cache.pickThin(aim(group, 5));
    expect(found?.selection.calcId).toBe('c1');
    expect(found?.selection.bundle?.map((item) => item.id).sort()).toEqual(['A', 'B']);
    expect(cache.pickThin(aim(group, 30))).toBeNull();
    expect(cache.pickThin(aim(group, 0, true))).toBeNull();
    cache.dispose();
  });
});

describe('что стоит перед тонкой линией', () => {
  const low = floor();
  const high = floor({ job_id: 'j2', label: '16 этаж', base_z_mm: 6000, floor_z_mm: 6000 });
  const run = (id: string, kind: 'cable' | 'duct' | 'pipe' | 'tray', z: number, extra = {}) =>
    polyline({
      id,
      kind,
      floors: null,
      pts: [
        [1000, 2000, z],
        [5000, 2000, z],
      ],
      ...extra,
    });

  /** Камера сверху над точкой группы; луч щелчка - настоящий. */
  const aimAt = (groups: ReadonlyMap<string, THREE.Group>, at: THREE.Vector3) => {
    const root = new THREE.Group();
    for (const group of groups.values()) root.add(group);
    root.updateMatrixWorld(true);
    const camera = new THREE.PerspectiveCamera(40, 800 / 600, 0.1, 1000);
    camera.position.copy(at).setY(at.y + 30);
    camera.lookAt(at);
    camera.updateMatrixWorld();
    const exact = (targets: readonly THREE.Object3D[], far: number) => {
      const ray = new THREE.Raycaster();
      ray.setFromCamera(new THREE.Vector2(0, 0), camera);
      ray.far = far;
      return ray.intersectObjects([...targets], false)[0] ?? null;
    };
    return { camera, width: 800, height: 600, x: 400, y: 300, hidden: () => false, exact };
  };
  const pickOver = (items: Parameters<ReturnType<typeof createBuildingCalcCache>['sync']>[1]) => {
    const cache = createBuildingCalcCache();
    const groups = cache.sync(buildBuildingPlan([low, high]), items, 'dark');
    const group = groups.get(floorKey(low));
    if (!group) throw new Error('нет группы');
    const centre = new THREE.Box3().setFromObject(group).getCenter(new THREE.Vector3());
    const found = cache.pickThin(aimAt(groups, centre));
    cache.dispose();
    return found?.selection.id ?? null;
  };

  it('прибор верхнего этажа перед кабелем нижнего выигрывает', () => {
    const cable = layer({ polylines: [run('К-1', 'cable', 300)], elements: [] });
    const device = layer({
      polylines: [],
      elements: [
        element({ id: 'Прибор', subtype: null, pos: [3000, 2000, 2000], axis: [0, 0, 1000] }),
      ],
    });
    const items = [{ floorKey: floorKey(low), layer: cable }];
    expect(pickOver(items)).toBe('К-1');
    expect(pickOver([...items, { floorKey: floorKey(high), layer: device }])).toBeNull();
  });

  it('воздуховод перед кабелем не уступает; лоток уступает только в пределах 300 мм', () => {
    const over = (kind: 'duct' | 'tray', z: number) =>
      pickOver([
        {
          floorKey: floorKey(low),
          layer: layer({
            polylines: [
              run('Перед', kind, z, { shape: 'rect', dn_mm: null, w_mm: 800, h_mm: 100 }),
              run('К-9', 'cable', 100),
            ],
            elements: [],
          }),
        },
      ]);
    expect(over('duct', 2700)).toBeNull();
    expect(over('duct', 250)).toBeNull();
    expect(over('tray', 250)).toBe('К-9');
    expect(over('tray', 2700)).toBeNull();
  });

  it('у трубы щелчок по отводу отдаёт фасонную деталь', () => {
    const elbow = product({ key: 'elbow', form: 'tee' });
    const data = layer({
      products: [elbow],
      elements: [],
      polylines: [
        polyline({
          id: 'В1',
          kind: 'pipe',
          floors: null,
          dn_mm: 110,
          joints: [{ at: 1, product: 'elbow' }],
          pts: [
            [1000, 2000, 300],
            [3000, 2000, 300],
            [3000, 4000, 300],
          ],
        }),
      ],
    });
    const cache = createBuildingCalcCache();
    const groups = cache.sync(
      buildBuildingPlan([low]),
      [{ floorKey: floorKey(low), layer: data }],
      'dark',
    );
    const group = groups.get(floorKey(low));
    if (!group) throw new Error('нет группы');
    const box = new THREE.Box3().setFromObject(group);
    const corner = new THREE.Vector3(box.max.x - 0.055, box.max.y, box.max.z - 0.055);
    const found = cache.pickThin(aimAt(groups, corner));
    expect(found?.selection).toMatchObject({ id: 'В1', joint: 1 });
    cache.dispose();
  });
});
