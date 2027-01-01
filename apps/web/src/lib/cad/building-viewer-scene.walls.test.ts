import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import * as THREE from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { readBuildingViewerColors } from './building-viewer-colors';
import { buildViewerPlan, type ScenePlan } from './building-viewer-geometry';
import {
  createBuildingViewer,
  type IBuildingViewer,
  type IBuildingViewerOptions,
} from './building-viewer-scene';

// WebGL в jsdom нет: рендерер - заглушка, которая запоминает сцену и камеру.
const rendered: { scene: THREE.Scene | null; camera: THREE.Camera | null } = {
  scene: null,
  camera: null,
};
vi.mock('three', async (importOriginal) => {
  const actual = await importOriginal<typeof THREE>();
  class FakeRenderer {
    readonly domElement = document.createElement('canvas');
    setPixelRatio(): void {}
    setClearColor(): void {}
    setSize(): void {}
    render(scene: THREE.Scene, camera: THREE.Camera): void {
      // Настоящий рендерер обновляет матрицы камеры сам: без этого проекция и луч разойдутся.
      camera.updateMatrixWorld();
      rendered.scene = scene;
      rendered.camera = camera;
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
  ],
};

const KEY = 'j1:0:0';

const planOf = (floors: CadBuilding3dFloorRead[]): ScenePlan => {
  const plan = buildViewerPlan(floors);
  if (plan === null) throw new Error('план не построен');
  return plan;
};

type FloorMesh = THREE.Mesh<THREE.BufferGeometry, THREE.MeshLambertMaterial>;

const floorMeshes = (key: string = KEY): FloorMesh[] =>
  (rendered.scene?.getObjectsByProperty('type', 'Mesh') ?? []).filter(
    (item): item is FloorMesh => item instanceof THREE.Mesh && item.userData.floorKey === key,
  );

/** Плита лежит ниже отметки этажа, всё остальное - выше. */
const isSlab = (mesh: FloorMesh): boolean => {
  mesh.geometry.computeBoundingBox();
  return (mesh.geometry.boundingBox?.max.y ?? Infinity) <= 1e-6;
};

const slabOf = (key: string = KEY): FloorMesh => {
  const slab = floorMeshes(key).find(isSlab);
  if (slab === undefined) throw new Error('нет плиты');
  return slab;
};

const visibility = (key: string = KEY): { slab: boolean[]; rest: boolean[] } => ({
  slab: floorMeshes(key)
    .filter(isSlab)
    .map((mesh) => mesh.visible),
  rest: floorMeshes(key)
    .filter((mesh) => !isSlab(mesh))
    .map((mesh) => mesh.visible),
});

const calcGroup = () => {
  const solid = new THREE.MeshStandardMaterial();
  const insulation = new THREE.MeshStandardMaterial({ transparent: true, depthWrite: false });
  const line = new THREE.LineBasicMaterial();
  const geometry = new THREE.BufferGeometry();
  const group = new THREE.Group();
  const nested = new THREE.Group();
  const meshes = [new THREE.Mesh(geometry, solid), new THREE.Mesh(geometry, solid)];
  const shell = new THREE.Mesh(geometry, insulation);
  shell.renderOrder = 6;
  nested.add(new THREE.Line(geometry, line), new THREE.Mesh(geometry, [solid, insulation]));
  group.add(...meshes, shell, nested);
  return { group, nested, meshes, shell, solid, insulation, line };
};

describe('просмотрщик объекта: скрытые стены', () => {
  let host: HTMLDivElement;
  let viewer: IBuildingViewer;

  beforeEach(async () => {
    host = document.createElement('div');
    document.body.appendChild(host);
    viewer = createBuildingViewer(host, {
      reducedMotion: true,
      onHover: () => undefined,
      onSelect: () => undefined,
      onOpenDetail: () => undefined,
    });
    viewer.setPlan(planOf([FLOOR]), readBuildingViewerColors());
    viewer.setStyle(null, null);
    await vi.waitFor(() => expect(rendered.scene).not.toBeNull());
  });

  afterEach(() => {
    viewer.dispose();
    host.remove();
    rendered.scene = null;
    rendered.camera = null;
  });

  it('остаются только плиты; выключение возвращает все части', () => {
    viewer.setWallsHidden(true);
    expect(visibility()).toEqual({ slab: [true], rest: [false, false, false] });
    viewer.setWallsHidden(false);
    expect(visibility()).toEqual({ slab: [true], rest: [true, true, true] });
  });

  it('плита полупрозрачна: обычная, наведённая, выбранная; затем всё прежнее', () => {
    const state = () => {
      const { opacity, transparent, depthWrite } = slabOf().material;
      return { opacity, transparent, depthWrite };
    };
    const solid = { opacity: 1, transparent: false, depthWrite: true };
    const xray = (opacity: number) => ({ opacity, transparent: true, depthWrite: false });
    expect(state()).toEqual(solid);
    viewer.setWallsHidden(true);
    expect(state()).toEqual(xray(0.12));
    viewer.setStyle(null, KEY);
    expect(state()).toEqual(xray(0.25));
    viewer.setStyle(KEY, KEY);
    expect(state()).toEqual(xray(0.35));
    viewer.setColors(readBuildingViewerColors());
    expect(state()).toEqual(xray(0.35));
    viewer.setStyle(null, null);
    viewer.setWallsHidden(false);
    expect(state()).toEqual(solid);
  });

  it('расчёты: непрозрачный материал становится прозрачным и возвращается, прозрачный не меняется', () => {
    const calc = calcGroup();
    viewer.setCalcGroups(new Map([[KEY, calc.group]]));
    const insulationVersion = calc.insulation.version;
    viewer.setWallsHidden(true);
    expect([calc.solid.transparent, calc.line.transparent]).toEqual([true, true]);
    expect([calc.group, calc.nested, ...calc.meshes].map((item) => item.renderOrder)).toEqual([
      1, 1, 1, 1,
    ]);
    expect(calc.shell.renderOrder).toBe(6);
    viewer.setWallsHidden(false);
    expect([calc.solid.transparent, calc.line.transparent]).toEqual([false, false]);
    expect([calc.group, calc.nested, ...calc.meshes].map((item) => item.renderOrder)).toEqual([
      0, 0, 0, 0,
    ]);
    expect(calc.shell.renderOrder).toBe(6);
    expect(calc.insulation.transparent).toBe(true);
    expect(calc.insulation.version).toBe(insulationVersion);
  });

  it('группа расчётов, добавленная при скрытых стенах, тоже видна насквозь; снятая - прежняя', () => {
    viewer.setWallsHidden(true);
    const first = calcGroup();
    viewer.setCalcGroups(new Map([[KEY, first.group]]));
    expect(first.solid.transparent).toBe(true);
    const second = calcGroup();
    viewer.setCalcGroups(new Map([[KEY, second.group]]));
    expect(first.solid.transparent).toBe(false);
    expect(first.group.renderOrder).toBe(0);
    expect(second.solid.transparent).toBe(true);
    viewer.setCalcGroups(null);
    expect(second.solid.transparent).toBe(false);
  });

  it('оставшаяся группа при смене расчётов не трогается, новая в ней видна насквозь', () => {
    viewer.setWallsHidden(true);
    const kept = calcGroup();
    viewer.setCalcGroups(new Map([[KEY, kept.group]]));
    const { version } = kept.solid;
    const parent = kept.group.parent;
    const added = calcGroup();
    kept.group.add(added.group);
    viewer.setCalcGroups(new Map([[KEY, kept.group]]));
    expect(kept.group.parent).toBe(parent);
    expect(kept.solid.version).toBe(version);
    expect(added.solid.transparent).toBe(true);
    viewer.setWallsHidden(false);
    expect([kept.solid.transparent, added.solid.transparent]).toEqual([false, false]);
    expect([kept.group.renderOrder, added.group.renderOrder]).toEqual([0, 0]);
  });

  it('режим переживает новые данные и разнесение; камера не двигается', () => {
    const before = rendered.camera?.position.clone();
    viewer.setWallsHidden(true);
    expect(rendered.camera?.position).toEqual(before);
    viewer.setExploded(true);
    viewer.setPlan(
      // Отметки окон абсолютные: у копии этажа выше они оказались бы под её плитой.
      planOf([FLOOR, { ...FLOOR, job_id: 'j2', base_z_mm: 3000, windows: [] }]),
      readBuildingViewerColors(),
    );
    expect(visibility(KEY)).toEqual({ slab: [true], rest: [false, false, false] });
    expect(visibility('j2:0:0')).toEqual({ slab: [true], rest: [false] });
    for (const key of [KEY, 'j2:0:0']) expect(slabOf(key).material.opacity).toBe(0.12);
  });
});

describe('просмотрщик объекта: щелчок при скрытых стенах', () => {
  let host: HTMLDivElement;
  let viewer: IBuildingViewer;
  let canvas: HTMLCanvasElement;
  const onSelect = vi.fn<IBuildingViewerOptions['onSelect']>();

  // Щелчок по точке сцены: она проецируется настоящей камерой просмотрщика.
  const clickAt = (x: number, y: number, z: number): void => {
    if (rendered.camera === null) throw new Error('нет камеры');
    const point = new THREE.Vector3(x, y, z).project(rendered.camera);
    const init = { clientX: (point.x + 1) * 400, clientY: (1 - point.y) * 300, button: 0 };
    for (const type of ['pointerdown', 'pointerup']) {
      canvas.dispatchEvent(
        Object.assign(new MouseEvent(type, init), { pointerId: 1, pointerType: 'mouse' }),
      );
    }
  };

  beforeEach(async () => {
    onSelect.mockReset();
    host = document.createElement('div');
    document.body.appendChild(host);
    viewer = createBuildingViewer(host, {
      reducedMotion: true,
      onHover: () => undefined,
      onSelect,
      onOpenDetail: () => undefined,
    });
    canvas = host.querySelector('canvas') as HTMLCanvasElement;
    canvas.getBoundingClientRect = () => new DOMRect(0, 0, 800, 600);
    canvas.setPointerCapture = () => undefined;
    canvas.releasePointerCapture = () => undefined;
    canvas.hasPointerCapture = () => false;
    // Стена в стороне от плиты: под лучом в неё плиты нет.
    const plan = planOf([{ ...FLOOR, windows: [] }]);
    viewer.setPlan(
      {
        ...plan,
        floors: plan.floors.map((spec) => ({
          ...spec,
          walls: spec.walls.map((wall) => ({
            ...wall,
            shell: [
              [14, 0],
              [18, 0],
              [18, 4],
              [14, 4],
            ] as const,
          })),
        })),
      },
      readBuildingViewerColors(),
    );
    viewer.setStyle(null, null);
    await vi.waitFor(() => expect(rendered.camera).not.toBeNull());
  });

  afterEach(() => {
    viewer.dispose();
    host.remove();
    rendered.scene = null;
    rendered.camera = null;
  });

  it('скрытая стена луч не ловит', () => {
    const top = slabOf().position.y + 3;
    clickAt(16, top, -2);
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(KEY);
    onSelect.mockReset();
    viewer.setWallsHidden(true);
    clickAt(16, top, -2);
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('щелчок по плите выбирает этаж', () => {
    viewer.setWallsHidden(true);
    const slab = slabOf();
    slab.geometry.computeBoundingBox();
    const center = slab.geometry.boundingBox?.getCenter(new THREE.Vector3());
    if (center === undefined) throw new Error('нет габарита плиты');
    clickAt(center.x, slab.position.y, center.z);
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(KEY);
  });
});
