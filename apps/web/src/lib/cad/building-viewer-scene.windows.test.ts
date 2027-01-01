import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import * as THREE from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { readBuildingViewerColors } from './building-viewer-colors';
import { buildViewerPlan, type SceneFloor } from './building-viewer-geometry';
import { createBuildingViewer, type IBuildingViewer } from './building-viewer-scene';

// WebGL в jsdom нет: рендерер - заглушка, которая запоминает сцену, чтобы прочитать материалы мешей.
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

const FLOOR: CadBuilding3dFloorRead = {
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
  group_key: 'none',
  group_label: 'Корпус не указан',
  offset_mm: [0, 0],
  alignment: 'reference',
  alignment_axes: [],
  alignment_message: null,
  walls: [{ id: 'w1', kind: 'masonry', shell: rect(0, 0, 10000, 200) }],
  windows: [
    {
      opening_id: 'accepted',
      shell: rect(3000, 0, 4000, 200),
      sill_z_bottom_mm: 0,
      glass_z_bottom_mm: 900,
      glass_z_top_mm: 2400,
      lintel_z_top_mm: 2800,
      accepted: true,
      source: 'facade',
    },
    {
      opening_id: 'candidate',
      shell: rect(6000, 0, 7000, 200),
      sill_z_bottom_mm: 0,
      glass_z_bottom_mm: 900,
      glass_z_top_mm: 2400,
      lintel_z_top_mm: 2800,
      accepted: false,
      source: 'facade',
    },
  ],
};

/** Непрозрачность мешей этажей (у вспомогательных объектов сцены ключа этажа нет). */
const opacities = (): number[] => {
  const found: number[] = [];
  rendered.scene?.traverse((object) => {
    if (!(object instanceof THREE.Mesh) || typeof object.userData.floorKey !== 'string') return;
    found.push((object.material as THREE.MeshLambertMaterial).opacity);
  });
  return found.sort((x, y) => x - y);
};

describe('просмотрщик объекта: окна', () => {
  let host: HTMLDivElement;
  let viewer: IBuildingViewer;

  beforeEach(() => {
    host = document.createElement('div');
    document.body.appendChild(host);
    viewer = createBuildingViewer(host, {
      reducedMotion: true,
      onHover: () => undefined,
      onSelect: () => undefined,
      onOpenDetail: () => undefined,
    });
    const plan = buildViewerPlan([FLOOR]);
    if (plan === null) throw new Error('план не построен');
    viewer.setPlan(plan, readBuildingViewerColors());
    viewer.setStyle(null, null);
  });

  afterEach(() => {
    viewer.dispose();
    vi.restoreAllMocks();
    host.remove();
    rendered.scene = null;
  });

  it('32 типовых этажа: одна триангуляция, замена одного, освобождение по последней ссылке', async () => {
    await vi.waitFor(() => expect(rendered.scene).not.toBeNull());
    const shape = THREE.ShapeUtils;
    const triangulate = vi.spyOn(shape, 'triangulateShape');
    const colors = { ...readBuildingViewerColors(), accent: '#ff0000', slab: '#0000ff' };
    const shell = [
      [0, 0],
      [4, 0],
      [4, 4],
      [0, 4],
    ] as const;
    const hole = [
      [1, 1],
      [3, 1],
      [3, 3],
      [1, 3],
    ] as const;
    const floor = (i: number, solid = false): SceneFloor => ({
      key: String(i),
      floor: { base_z_mm: i * 3000 },
      shell,
      slabBottom: i * 3 - 0.2,
      slabTop: i * 3,
      wallTop: i * 3,
      volumeTop: i * 3,
      levels: [{ shell, holes: solid ? [] : [hole], top: i * 3 }],
      windows: [],
      walls: [],
    });
    const show = (floors: SceneFloor[]): void =>
      viewer.setPlan(
        {
          floors,
          size: { width: 4, depth: 4, height: 96 },
          labels: [],
          zCenterMm: 0,
        },
        colors,
      );
    const slab = (key: string): THREE.Mesh<THREE.BufferGeometry, THREE.MeshLambertMaterial> => {
      const mesh = rendered.scene
        ?.getObjectsByProperty('type', 'Mesh')
        .find((item) => item.userData.floorKey === key);
      if (!(mesh instanceof THREE.Mesh)) throw new Error('Нет плиты');
      return mesh;
    };
    const typical = () => Array.from({ length: 32 }, (_, i) => floor(i));
    show(typical());
    const first = slab('0');
    const second = slab('1');
    expect(triangulate).toHaveBeenCalledTimes(1);
    expect(second.geometry).toBe(first.geometry);
    expect(second.material).not.toBe(first.material);
    const dispose = vi.spyOn(first.geometry, 'dispose');
    const release = vi.spyOn(first.material, 'dispose');
    viewer.setStyle('1', null);
    viewer.setExploded(true);
    const calc = new THREE.Group();
    viewer.setCalcGroups(new Map([['0', calc]]));
    show(typical().reverse());
    expect(triangulate).toHaveBeenCalledTimes(1);
    expect(slab('1')).toBe(second);
    // Выбор только оттеняет материал: доля акцента мала, цвет плиты остаётся главным.
    expect(second.material.color.b).toBeGreaterThan(second.material.color.r);
    expect(second.material.color.r).toBeGreaterThan(0);
    expect(first.material.color.getHex()).toBe(0x0000ff);
    expect(second.getWorldPosition(new THREE.Vector3()).y).toBeCloseTo(7.5);
    const ray = new THREE.Raycaster(new THREE.Vector3(2, 100, -2), new THREE.Vector3(0, -1, 0));
    expect(ray.intersectObject(second)).toHaveLength(0);
    show([floor(0, true), ...typical().slice(1)]);
    expect(triangulate).toHaveBeenCalledTimes(2);
    expect(release).toHaveBeenCalledTimes(1);
    expect(dispose).not.toHaveBeenCalled();
    expect(slab('1')).toBe(second);
    expect(ray.intersectObject(slab('0')).length).toBeGreaterThan(0);
    expect(calc.parent).toBe(slab('0').parent);
    const solidDispose = vi.spyOn(slab('0').geometry, 'dispose');
    show([floor(1)]);
    expect(second.getWorldPosition(new THREE.Vector3()).y).toBeCloseTo(3);
    expect(calc.parent).toBeNull();
    expect(solidDispose).toHaveBeenCalledTimes(1);
    viewer.setPlan(null, colors);
    viewer.setPlan(null, colors);
    expect(dispose).toHaveBeenCalledTimes(1);
  });

  it('стекло принятой высоты полупрозрачно, стекло-кандидат бледнее', async () => {
    await vi.waitFor(() => expect(rendered.scene).not.toBeNull());
    // Плита, кладка и подоконная часть непрозрачны; стекло - 0.5, кандидат - 0.22.
    expect(opacities()).toEqual([0.22, 0.5, 1, 1, 1]);
  });

  it('выбранный этаж: стекло остаётся прозрачным, как и было', async () => {
    await vi.waitFor(() => expect(rendered.scene).not.toBeNull());
    viewer.setStyle('j1:0:0', null);
    await vi.waitFor(() => expect(opacities().length).toBe(5));
    expect(opacities().slice(0, 2)).toEqual([0.22, 0.5]);
  });
});
