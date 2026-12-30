import type { CadSlabPreviewRead } from '@quantor/api-client';
import * as THREE from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { readBuildingViewerColors } from './building-viewer-colors';
import { extrudeLevels, wallIdAtFace, type ScenePlan } from './building-viewer-geometry';
import { createBuildingViewer, type IBuildingViewer } from './building-viewer-scene';
import { schematicPlan } from './mask-sheet-plan';
import { DEFAULT_MONOLITH_VISIBLE_LAYERS, MONOLITH_LAYERS } from './monolith-painter';
import { slabPlan } from './slab-preview';

// WebGL в jsdom нет: подменяется только renderer, он же отдаёт нарисованную сцену.
const drawn = vi.hoisted(() => ({ scene: null as unknown }));
vi.mock('three', async (importOriginal) => {
  const actual = await importOriginal<typeof THREE>();
  class FakeRenderer {
    readonly domElement = document.createElement('canvas');
    setPixelRatio(): void {}
    setClearColor(): void {}
    setSize(): void {}
    render(scene: unknown): void {
      drawn.scene = scene;
    }
    dispose(): void {}
    forceContextLoss(): void {}
  }
  return { ...actual, WebGLRenderer: FakeRenderer };
});

type Point = [number, number];
const rect = (x0: number, y0: number, x1: number, y1: number): Point[] => [
  [x0, y0],
  [x1, y0],
  [x1, y1],
  [x0, y1],
];
const level = (id: string | undefined, shell: Point[], top = 0) => ({
  id,
  shell,
  holes: [],
  top,
});

const PLAN: ScenePlan = {
  zCenterMm: 0,
  labels: [],
  size: { width: 20, depth: 20, height: 3 },
  floors: [
    {
      key: '1',
      floor: { base_z_mm: 0 },
      slabTop: 0,
      slabBottom: -0.2,
      wallTop: 3,
      volumeTop: 3,
      hideSlab: true,
      shell: [],
      levels: [],
      walls: [],
      windows: [],
      // Крупный элемент в центре кадра и второй в стороне.
      maskVerticals: [level('a', rect(-6, -6, 6, 6), 3), level('b', rect(8, 8, 10, 10), 3)],
    },
  ],
};

describe('диапазоны элементов в слитой геометрии', () => {
  it('треугольники диапазона лежат в контуре своего элемента', () => {
    const shells = [rect(0, 0, 1, 1), rect(5, 5, 7, 8), rect(20, 0, 21, 1)];
    const geometry = extrudeLevels(
      [level('a', shells[0]!), level(undefined, shells[1]!), level('c', shells[2]!)],
      1,
    )!;
    const ranges = geometry.userData.ranges as { id: string; start: number; end: number }[];
    const position = geometry.getAttribute('position');
    expect(ranges.at(-1)!.end).toBe(position.count / 3);
    ranges.forEach(({ id, start, end }, at) => {
      const xs: number[] = [];
      const vs: number[] = [];
      for (let i = start * 3; i < end * 3; i += 1) {
        xs.push(position.getX(i));
        vs.push(-position.getZ(i));
      }
      const us = shells[at]!.map(([u]) => u);
      const ys = shells[at]!.map(([, v]) => v);
      expect(Math.min(...xs)).toBeCloseTo(Math.min(...us));
      expect(Math.max(...xs)).toBeCloseTo(Math.max(...us));
      expect(Math.min(...vs)).toBeCloseTo(Math.min(...ys));
      expect(Math.max(...vs)).toBeCloseTo(Math.max(...ys));
      expect(wallIdAtFace(ranges, start)).toBe(id);
      expect(wallIdAtFace(ranges, end - 1)).toBe(id);
    });
    geometry.dispose();
  });

  it('без id диапазоны не пишутся: «Здание» не меняется', () => {
    const geometry = extrudeLevels([level(undefined, rect(0, 0, 1, 1))], 1)!;
    expect(geometry.userData.ranges).toBeUndefined();
    geometry.dispose();
  });
});

describe('сцена: выбор элемента', () => {
  let host: HTMLDivElement;
  let viewer: IBuildingViewer;
  let canvas: HTMLCanvasElement;
  const onSelect = vi.fn();
  const onSelectElement = vi.fn();
  const frames: FrameRequestCallback[] = [];

  const pointer = (type: string, x: number, y: number): Event =>
    Object.assign(new MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button: 0 }), {
      pointerId: 1,
      pointerType: 'mouse',
      isPrimary: true,
    });
  const click = (x: number, y: number): void => {
    canvas.dispatchEvent(pointer('pointerdown', x, y));
    canvas.dispatchEvent(pointer('pointerup', x, y));
  };
  /** Меши сцены после кадра: сами конструкции и дочерние им меши подсветки. */
  const meshes = () => {
    for (const frame of frames.splice(0)) frame(0);
    const base: THREE.Mesh[] = [];
    const marks: THREE.Object3D[] = [];
    (drawn.scene as THREE.Scene).traverse((node) => {
      if (!(node instanceof THREE.Mesh) || node.parent instanceof THREE.Mesh) return;
      base.push(node);
      marks.push(...node.children);
    });
    return { base, marks };
  };

  beforeEach(() => {
    onSelect.mockReset();
    onSelectElement.mockReset();
    vi.stubGlobal('requestAnimationFrame', (frame: FrameRequestCallback) => frames.push(frame));
    vi.stubGlobal('cancelAnimationFrame', () => undefined);
    host = document.createElement('div');
    document.body.appendChild(host);
    viewer = createBuildingViewer(host, {
      reducedMotion: true,
      onHover: () => undefined,
      onSelect,
      onOpenDetail: () => undefined,
      onSelectElement,
    });
    canvas = host.querySelector('canvas')!;
    canvas.getBoundingClientRect = () => new DOMRect(0, 0, 800, 600);
    canvas.setPointerCapture = () => undefined;
    canvas.releasePointerCapture = () => undefined;
    canvas.hasPointerCapture = () => false;
    viewer.setPlan(PLAN, readBuildingViewerColors());
  });

  afterEach(() => {
    viewer.dispose();
    host.remove();
    frames.splice(0);
    vi.unstubAllGlobals();
  });

  it('выбор рисуется своим цветом, а не акцентом; смена темы перекрашивает его', () => {
    const colors = readBuildingViewerColors();
    viewer.setPlan(PLAN, { ...colors, accent: '#0000ff', picked: '#ff0000' });
    viewer.setElement('a');
    const painted = () =>
      meshes().marks.map((mark) =>
        (mark as THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>).material.color.getHex(),
      );
    expect(painted()).toEqual([0xff0000, 0xff0000]);
    viewer.setColors({ ...colors, accent: '#0000ff', picked: '#00ff00' });
    viewer.setElement(null);
    viewer.setElement('a');
    expect(painted()).toEqual([0x00ff00, 0x00ff00]);
  });

  it('щелчок отдаёт id элемента, в пустоту - null; этаж не выбирается', () => {
    click(400, 300);
    expect(onSelectElement).toHaveBeenLastCalledWith('a');
    click(2, 2);
    expect(onSelectElement).toHaveBeenLastCalledWith(null);
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('выбор сквозь плиту попадает в балку, рядом в плиту, скрытие удаляет меш и подсветку', () => {
    const masks = {
      revision_id: 'r',
      page_index: 1,
      sheet_kind: 'horizontal',
      mask_status: 'needs_review',
      rotation: 0,
      page_size_pt: [20, 20],
      window_pt: null,
      elements: [
        {
          id: 's',
          element_class: 'slab',
          details: { view: '1.1' },
          polygons_pt: [[rect(0, 0, 20, 20)]],
        },
        {
          id: 'b',
          element_class: 'beam',
          details: { view: '1.1' },
          polygons_pt: [[rect(8, 2, 12, 18)]],
        },
      ],
    };
    const planFor = (beam: boolean): ScenePlan => ({
      ...schematicPlan(masks, '1.1', { ...DEFAULT_MONOLITH_VISIBLE_LAYERS, beam })!,
      startDirection: [0, 1, 0.001],
    });
    const colors = { ...readBuildingViewerColors(), picked: '#ff00ff' };
    viewer.setPlan(planFor(true), colors);
    const floorMeshes = () =>
      meshes().base.filter(
        (mesh): mesh is THREE.Mesh<THREE.BufferGeometry, THREE.MeshLambertMaterial> =>
          mesh.userData.floorKey === '1.1' && mesh.material instanceof THREE.MeshLambertMaterial,
      );
    const base = floorMeshes();
    expect(base).toHaveLength(2);
    const swatch = MONOLITH_LAYERS.find((item) => item.key === 'beam')!.swatch;
    const beam = base.find((mesh) => mesh.material.color.equals(new THREE.Color(swatch)));
    const slab = base.find((mesh) => mesh !== beam);
    expect(beam).toBeDefined();
    expect(slab?.material.opacity).toBeLessThan(1);
    expect(slab?.material.depthWrite).toBe(false);
    click(400, 300);
    expect(onSelectElement).toHaveBeenLastCalledWith('b');
    click(250, 300);
    expect(onSelectElement).toHaveBeenLastCalledWith('s');
    viewer.setElement('s');
    const fill = meshes().marks.find((mark) => mark instanceof THREE.Mesh);
    expect(fill?.parent).toBe(slab);
    expect(fill?.material.opacity).toBeLessThan(0.5);
    click(400, 300);
    expect(onSelectElement).toHaveBeenLastCalledWith('b');
    viewer.setElement('b');
    const { marks } = meshes();
    expect(marks).toHaveLength(2);
    expect(marks.every((mark) => mark.parent === beam)).toBe(true);
    for (const mark of marks) {
      const material = (mark as THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>).material;
      expect(material.color.getHex()).toBe(0xff00ff);
      expect(material.depthTest).toBe(false);
    }
    viewer.setPlan(planFor(false), colors);
    expect(meshes().marks).toHaveLength(0);
    expect(floorMeshes()).toHaveLength(1);
    expect(floorMeshes()[0]?.material.opacity).toBe(1);
    click(400, 300);
    expect(onSelectElement).toHaveBeenLastCalledWith('s');
  });

  it('подсветка не пересобирает модель, снимается и освобождает ресурсы', () => {
    const before = meshes().base.map((mesh) => mesh.geometry);
    viewer.setElement('b');
    const { base, marks } = meshes();
    expect(base.map((mesh) => mesh.geometry)).toEqual(before);
    expect(marks).toHaveLength(2);
    const dispose = vi.spyOn((marks[0] as THREE.Mesh).geometry, 'dispose');
    viewer.setElement('нет в модели');
    expect(meshes().marks).toHaveLength(0);
    expect(dispose).toHaveBeenCalled();
    // После новой сборки плана выбранный элемент подсвечен снова.
    viewer.setElement('a');
    viewer.setPlan({ ...PLAN }, readBuildingViewerColors());
    expect(meshes().marks).toHaveLength(2);
  });
});

// Боевая ветка листа: проба плит, id приходят только у вертикалей.
const PREVIEW = {
  shapes_m: { '1.1': [[rect(0, 0, 20, 20).concat([[0, 0]])]] },
  verticals_m: {
    '1.1': [{ id: 'v', kind: 'wall', polygons_m: [[rect(6, 6, 14, 14).concat([[6, 6]])]] }],
  },
} as unknown as CadSlabPreviewRead;
const ROW = {
  view: '1.1',
  floor: 1,
  grid: 'А',
  top_mm: 0,
  thickness_mm: 200,
  vertical_top_mm: 3000,
  contact_hold: null,
} as unknown as CadSlabPreviewRead['floors'][number];

describe('проба плит: id вертикалей', () => {
  it('без флага ключа id нет: копии этажей «Здания» остаются общими', () => {
    const [plain] = slabPlan(PREVIEW, [ROW]).floors;
    const [marked] = slabPlan(PREVIEW, [ROW], 'both', true).floors;
    expect(plain!.maskVerticals![0]).not.toHaveProperty('id');
    expect(marked!.maskVerticals![0]!.id).toBe('v');
  });

  it('щелчок по вертикали отдаёт id, по плите без id - null', () => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const picked = vi.fn();
    const viewer = createBuildingViewer(host, {
      reducedMotion: true,
      onHover: () => undefined,
      onSelect: () => undefined,
      onOpenDetail: () => undefined,
      onSelectElement: picked,
    });
    const canvas = host.querySelector('canvas')!;
    canvas.getBoundingClientRect = () => new DOMRect(0, 0, 800, 600);
    canvas.setPointerCapture = () => undefined;
    canvas.releasePointerCapture = () => undefined;
    canvas.hasPointerCapture = () => false;
    const click = (x: number, y: number) => {
      for (const type of ['pointerdown', 'pointerup'])
        canvas.dispatchEvent(
          Object.assign(new MouseEvent(type, { clientX: x, clientY: y, button: 0 }), {
            pointerId: 1,
            pointerType: 'mouse',
            isPrimary: true,
          }),
        );
    };
    const plan = slabPlan(PREVIEW, [ROW], 'both', true);
    viewer.setPlan({ ...plan, startDirection: [0, 1, 0.001] }, readBuildingViewerColors());
    click(400, 300);
    expect(picked).toHaveBeenLastCalledWith('v');
    // Левее стены по центру кадра - только плита.
    click(250, 300);
    expect(picked).toHaveBeenLastCalledWith(null);
    viewer.dispose();
    host.remove();
  });
});
