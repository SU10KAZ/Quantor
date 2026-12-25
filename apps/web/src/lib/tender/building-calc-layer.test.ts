import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import * as THREE from 'three';
import { describe, expect, it } from 'vitest';

import { buildBuildingPlan, floorKey } from '@/lib/cad/building3d-geometry';

import {
  createBuildingCalcCache,
  floorViewKey,
  floorsOfLayer,
  sceneShiftOf,
} from './building-calc-layer';
import { layer, polyline } from './fixtures';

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
    const plan = buildBuildingPlan([floor(), floor({ page_index: 1, base_z_mm: 6000 })]);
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
    const upper = floor({ page_index: 1, base_z_mm: 6000 });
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
