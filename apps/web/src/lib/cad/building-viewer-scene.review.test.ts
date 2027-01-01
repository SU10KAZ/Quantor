import * as THREE from 'three';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  HOVER_TINT,
  MASK_BEAM_COLOR,
  readBuildingViewerColors,
  REVIEW_TINT_SHARE,
  SELECTED_TINT,
} from './building-viewer-colors';
import type { SceneFloor, ScenePlan } from './building-viewer-geometry';
import { createBuildingViewer, type IBuildingViewer } from './building-viewer-scene';

// WebGL в jsdom нет: подменяется только renderer, он же отдаёт нарисованную сцену.
const drawn = vi.hoisted(() => ({ scene: null as unknown }));
vi.mock('three', async (importOriginal) => {
  const actual = await importOriginal<typeof THREE>();
  class FakeRenderer {
    readonly domElement = document.createElement('canvas');
    setPixelRatio(): void {}
    setClearColor(): void {}
    setSize(): void {}
    getContext() {
      return { isContextLost: () => false };
    }
    render(scene: unknown): void {
      drawn.scene = scene;
    }
    dispose(): void {}
    forceContextLoss(): void {}
  }
  return { ...actual, WebGLRenderer: FakeRenderer };
});

/** Цвета тел в момент снимка: холста 2D в jsdom нет. */
const captured = vi.hoisted(() => ({ take: (() => undefined) as () => void }));
vi.mock('./building-viewer-snapshot', () => ({
  snapshotCamera: () => null,
  captureScene: () => {
    captured.take();
    return Promise.resolve(null);
  },
}));

const AMBER = '#f2a730';
const COLORS = {
  ...readBuildingViewerColors(),
  slab: '#bacbda',
  monolith: '#446688',
  thickening: AMBER,
  accent: '#3459dd',
};

const shell: [number, number][] = [
  [0, 0],
  [10, 0],
  [10, 10],
  [0, 10],
];
/** Плита, вертикаль и балка: все виды тел черновика по листам. */
const floor = (key: string, top: number): SceneFloor => ({
  key,
  floor: { base_z_mm: top * 1000 },
  slabTop: top,
  slabBottom: top - 0.2,
  wallTop: top + 3,
  volumeTop: top + 3,
  shell: [],
  levels: [{ shell, holes: [], top, depth: 0.2 }],
  maskVerticals: [{ shell, holes: [], top: top + 3, depth: 3 }],
  maskBeams: [{ id: 'b', shell, holes: [], top: top - 0.2, depth: 0.4 }],
  walls: [],
  windows: [],
});
const plan = (reviewKeys?: ReadonlySet<string>): ScenePlan => ({
  zCenterMm: 0,
  siteModel: true,
  labels: [],
  size: { width: 10, depth: 10, height: 6 },
  // Одинаковая форма: сцена делит геометрию этажей, но не материалы.
  floors: [floor('принят', 0), floor('проверка', 3)],
  reviewKeys,
});

let host: HTMLDivElement;
let viewer: IBuildingViewer;
const frames: FrameRequestCallback[] = [];

const materials = (key: string): THREE.MeshLambertMaterial[] => {
  for (const frame of frames.splice(0)) frame(0);
  const found: THREE.MeshLambertMaterial[] = [];
  (drawn.scene as THREE.Scene).traverse((node) => {
    if (
      node instanceof THREE.Mesh &&
      node.userData.floorKey === key &&
      node.material instanceof THREE.MeshLambertMaterial
    )
      found.push(node.material);
  });
  return found;
};
const hexes = (key: string) => materials(key).map(({ color }) => `#${color.getHexString()}`);
const tinted = (share: number) =>
  `#${new THREE.Color(AMBER).lerp(new THREE.Color(COLORS.accent), share).getHexString()}`;

const PLAIN = [COLORS.slab, MASK_BEAM_COLOR, COLORS.monolith].sort();

beforeEach(() => {
  vi.stubGlobal('requestAnimationFrame', (frame: FrameRequestCallback) => frames.push(frame));
  vi.stubGlobal('cancelAnimationFrame', () => undefined);
  host = document.createElement('div');
  document.body.appendChild(host);
  viewer = createBuildingViewer(host, {
    reducedMotion: true,
    onHover: () => undefined,
    onSelect: () => undefined,
    onOpenDetail: () => undefined,
  });
  viewer.setPlan(plan(new Set(['проверка'])), COLORS);
});

afterEach(() => {
  viewer.dispose();
  host.remove();
  frames.splice(0);
  vi.unstubAllGlobals();
});

it('плита, вертикаль и балка непринятого листа янтарные, принятого - в обычных цветах', () => {
  expect(hexes('проверка')).toEqual([AMBER, AMBER, AMBER]);
  expect(hexes('принят').sort()).toEqual(PLAIN);
});

it('без пометки цвета обычные; приняли лист - янтарный снят без смены набора этажей', () => {
  viewer.setPlan(plan(new Set()), COLORS);
  expect(hexes('проверка').sort()).toEqual(PLAIN);
  viewer.setPlan(plan(), COLORS);
  expect(hexes('проверка').sort()).toEqual(PLAIN);
});

it('наведение и выбор видны на янтарном, остальные этажи приглушены', () => {
  viewer.setStyle(null, 'проверка');
  const hovered = tinted(HOVER_TINT * REVIEW_TINT_SHARE);
  expect(hovered).not.toBe(AMBER);
  expect(hexes('проверка')).toEqual([hovered, hovered, hovered]);

  viewer.setStyle('проверка', null);
  const selected = tinted(SELECTED_TINT * REVIEW_TINT_SHARE);
  expect(hexes('проверка')).toEqual([selected, selected, selected]);
  expect(materials('проверка').every(({ opacity }) => opacity === 1)).toBe(true);
  expect(materials('принят').every(({ opacity }) => opacity < 1)).toBe(true);

  viewer.setStyle('принят', null);
  expect(hexes('проверка')).toEqual([AMBER, AMBER, AMBER]);
  expect(materials('проверка').every(({ opacity }) => opacity < 1)).toBe(true);
});

it('смена темы перекрашивает и непринятые тела', () => {
  viewer.setColors({ ...COLORS, thickening: '#ffcc00' });
  expect(hexes('проверка')).toEqual(['#ffcc00', '#ffcc00', '#ffcc00']);
});

it('снимок для главной - в обычных цветах, экран после него снова янтарный', async () => {
  let colors: string[] = [];
  materials('проверка');
  captured.take = () => {
    colors = hexes('проверка');
  };
  await viewer.snapshot();
  expect(colors.sort()).toEqual(PLAIN);
  expect(hexes('проверка')).toEqual([AMBER, AMBER, AMBER]);
});
