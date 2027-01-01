import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import * as THREE from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { buildViewerPlan } from './building-viewer-geometry';
import { readBuildingViewerColors } from './building-viewer-colors';
import {
  createBuildingViewer,
  type IBuildingViewer,
  type IBuildingViewerOptions,
} from './building-viewer-scene';
import { MEP_PICK_KEY } from './floor3d-mep-pick';

// WebGL в jsdom нет: renderer подменяется заглушкой и отдаёт камеру, по которой ставится цель.
const seen = vi.hoisted(() => ({ camera: null as unknown }));
vi.mock('three', async (importOriginal) => {
  const actual = await importOriginal<typeof THREE>();
  class FakeRenderer {
    readonly domElement = document.createElement('canvas');
    setPixelRatio(): void {}
    setClearColor(): void {}
    setSize(): void {}
    render(_: unknown, camera: unknown): void {
      seen.camera = camera;
    }
    dispose(): void {}
    forceContextLoss(): void {}
  }
  return { ...actual, WebGLRenderer: FakeRenderer };
});

const pointer = (type: string, x: number, y: number, buttons = 0): Event =>
  Object.assign(
    new MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button: 0, buttons }),
    { pointerId: 1, pointerType: 'mouse', isPrimary: true },
  );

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
  walls: [{ id: 'w1', kind: 'masonry', shell: rect(0, 0, 10000, 6000) }],
};

describe('просмотрщик объекта: щелчок по объекту расчёта', () => {
  let host: HTMLDivElement;
  let viewer: IBuildingViewer;
  let canvas: HTMLCanvasElement;
  let targets: THREE.Object3D[] = [];
  let chosen = false;
  const onSelect = vi.fn<IBuildingViewerOptions['onSelect']>();
  const onPick = vi.fn<(hit: THREE.Intersection | null) => void>();

  const click = (x = 400, y = 300): void => {
    canvas.dispatchEvent(pointer('pointerdown', x, y, 1));
    canvas.dispatchEvent(pointer('pointerup', x, y));
  };

  /** Шарик-«труба» на луче в центр экрана: `distance` от камеры, `radius` - в метрах. */
  const target = (distance: number, radius = 0.3, shiftPx = 0): void => {
    const camera = seen.camera as THREE.PerspectiveCamera;
    camera.updateMatrixWorld();
    const ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2((shiftPx / 800) * 2, 0), camera);
    const mesh = new THREE.Mesh(new THREE.SphereGeometry(radius), new THREE.MeshBasicMaterial());
    mesh.userData[MEP_PICK_KEY] = { kind: 'route', starts: [0], indices: [0], total: 1e6 };
    mesh.position.copy(ray.ray.at(distance, new THREE.Vector3()));
    mesh.updateMatrixWorld();
    targets = [mesh];
  };
  /** Расстояние от камеры до здания в центре экрана. */
  const distanceToBuilding = (): number => {
    const camera = seen.camera as THREE.PerspectiveCamera;
    return camera.position.length();
  };

  beforeEach(async () => {
    onSelect.mockReset();
    onPick.mockReset();
    targets = [];
    chosen = false;
    host = document.createElement('div');
    document.body.appendChild(host);
    viewer = createBuildingViewer(host, {
      reducedMotion: true,
      onHover: () => undefined,
      onSelect,
      onOpenDetail: () => undefined,
      calc: { targets: () => targets, hasSelection: () => chosen, onPick },
    });
    canvas = host.querySelector('canvas') as HTMLCanvasElement;
    canvas.getBoundingClientRect = () => new DOMRect(0, 0, 800, 600);
    canvas.setPointerCapture = () => undefined;
    canvas.releasePointerCapture = () => undefined;
    canvas.hasPointerCapture = () => false;
    const plan = buildViewerPlan([FLOOR]);
    if (plan === null) throw new Error('план не построен');
    viewer.setPlan(plan, readBuildingViewerColors());
    viewer.setStyle(null, null);
    await vi.waitFor(() => expect(seen.camera).not.toBeNull());
  });

  afterEach(() => {
    viewer.dispose();
    host.remove();
  });

  it('расчёт перед стеной выбирается вместо этажа', () => {
    target(distanceToBuilding() * 0.3);
    click();
    expect(onPick).toHaveBeenCalledOnce();
    expect(onPick.mock.calls[0]?.[0]?.object).toBe(targets[0]);
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('за стеной - выбирается этаж; при скрытых стенах - объект', () => {
    target(distanceToBuilding() * 1.5);
    click();
    expect(onPick).not.toHaveBeenCalled();
    expect(onSelect).toHaveBeenCalledWith('j1:0:0');
    viewer.setWallsHidden(true);
    click();
    expect(onPick).toHaveBeenCalledOnce();
  });

  it('тонкая труба в нескольких пикселях от щелчка находится по кольцу', () => {
    target(distanceToBuilding() * 0.3, 0.01, 5);
    click();
    expect(onPick).toHaveBeenCalledOnce();
  });

  it('щелчок в пустоту сначала снимает объект, этаж остаётся', () => {
    viewer.setStyle('j1:0:0', null);
    chosen = true;
    click(2, 2);
    expect(onPick).toHaveBeenCalledExactlyOnceWith(null);
    expect(onSelect).not.toHaveBeenCalled();
    chosen = false;
    click(2, 2);
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(null);
  });

  it('скрытый расчёт не выбирается', () => {
    target(distanceToBuilding() * 0.3);
    const [mesh] = targets;
    if (mesh) mesh.visible = false;
    click();
    expect(onPick).not.toHaveBeenCalled();
  });
});
