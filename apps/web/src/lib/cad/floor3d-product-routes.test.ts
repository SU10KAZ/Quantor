import type { CalcProduct } from '@quantor/api-client';
import * as THREE from 'three';
import { describe, expect, it } from 'vitest';

import { hitScene } from './floor3d-hit';
import type { IFloor3dMepElement } from './floor3d-mep-elements';
import { contentBodies, createBudget, productBodies } from './floor3d-product-bodies';
import {
  MAX_CLIPS,
  buildFloor3dRoutes,
  type IFloor3dRouteColors,
  type IFloor3dRoutePolyline,
} from './floor3d-routes';

const COLORS: IFloor3dRouteColors = {
  layers: { A: 'rgb(0, 0, 255)' },
  fallback: 'rgb(9, 9, 9)',
  insulation: 'rgb(220, 200, 120)',
  sleeve: 'rgb(120, 130, 140)',
  accent: 'rgb(255, 0, 255)',
  metal: 'rgb(140, 140, 140)',
  firebox: 'rgb(180, 160, 140)',
  background: 'rgb(255, 255, 255)',
};
const frame = { center: { x: 0, y: 0, z: 0 }, baseZMm: 0 };

const product = (form: CalcProduct['form'], patch: Partial<CalcProduct> = {}): CalcProduct => ({
  key: form,
  form,
  title: form,
  basis: 'assumption',
  source: 'тест',
  ...patch,
});

const tray = product('tray_perforated', { w_mm: 300, h_mm: 100, thickness_mm: 1.2 });
const cable = product('cable', { od_mm: 12 });
const pipe = product('pipe_corrugated', { od_mm: 50, id_mm: 40 });

const route = (patch: Partial<IFloor3dRoutePolyline>): IFloor3dRoutePolyline => ({
  layer: 'A',
  pts: [
    [0, 0, 1000],
    [3000, 0, 1000],
  ],
  ...patch,
});

const scene = (from: THREE.Vector3, to: THREE.Vector3): THREE.Vector3[] => [from, to];
const along = scene(new THREE.Vector3(0, 1, 0), new THREE.Vector3(3, 1, 0));

const boundsOf = (parts: readonly THREE.BufferGeometry[]): THREE.Vector3 => {
  const box = new THREE.Box3();
  for (const part of parts) {
    part.computeBoundingBox();
    box.union(part.boundingBox as THREE.Box3);
  }
  return box.getSize(new THREE.Vector3());
};

const sizeOf = (
  patch: Partial<IFloor3dRoutePolyline>,
  points: readonly THREE.Vector3[] = along,
): THREE.Vector3 =>
  boundsOf(productBodies(route(patch), points)!.parts.map((part) => part.geometry));

const ray = (origin: THREE.Vector3, direction: THREE.Vector3): THREE.Raycaster =>
  new THREE.Raycaster(origin, direction);
const down = (x: number, z: number): THREE.Raycaster =>
  ray(new THREE.Vector3(x, 10, z), new THREE.Vector3(0, -1, 0));

const meshesOf = (group: THREE.Object3D): THREE.Mesh[] => {
  const result: THREE.Mesh[] = [];
  group.traverse((node) => {
    if (node instanceof THREE.Mesh) result.push(node);
  });
  return result;
};

describe('тела изделий', () => {
  it('габариты лотка, лестницы, короба и трубы - паспортные', () => {
    for (const form of ['tray_perforated', 'tray_sheet', 'tray_ladder', 'tray_wire'] as const) {
      const size = sizeOf({ product: { ...tray, form } });
      expect(size.x).toBeCloseTo(3);
      expect(size.y).toBeCloseTo(0.1);
      expect(size.z).toBeCloseTo(0.3);
    }
    const box = sizeOf({ product: product('fire_box', { w_mm: 400, h_mm: 200 }) });
    expect([box.y, box.z].map((c) => c.toFixed(3))).toEqual(['0.200', '0.400']);
    const tube = sizeOf({ product: pipe });
    expect(tube.y).toBeCloseTo(0.05, 2);
    expect(tube.z).toBeCloseTo(0.05, 2);
  });

  it('перекладины лестничного лотка - по шагу изделия', () => {
    const ladder = { ...tray, form: 'tray_ladder' as const };
    const count = (pitch_mm: number): number =>
      productBodies(route({ product: { ...ladder, pitch_mm } }), along)!.parts.length - 2;
    expect(count(300)).toBe(10);
    expect(count(500)).toBe(6);
  });

  it('вертикальный лоток открыт по up', () => {
    const points = scene(new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 2, 0));
    const byPlanX = sizeOf({ product: tray, up: [1000, 0, 0] }, points);
    expect([byPlanX.x.toFixed(3), byPlanX.z.toFixed(3)]).toEqual(['0.100', '0.300']);
    const byPlanY = sizeOf({ product: tray, up: [0, 1000, 0] }, points);
    expect([byPlanY.x.toFixed(3), byPlanY.z.toFixed(3)]).toEqual(['0.300', '0.100']);
  });

  it('кабели не выходят за внутренний диаметр трубы, в том числе у вертикальной', () => {
    for (const end of [new THREE.Vector3(3, 1, 0), new THREE.Vector3(0, 4, 0)]) {
      const points = scene(new THREE.Vector3(0, 1, 0), end);
      const axis = new THREE.Line3(points[0], points[1]);
      const bodies = contentBodies(
        route({ product: pipe, contents: [{ product: cable, count: 5 }] }),
        points,
      );
      expect(bodies).toHaveLength(5);
      for (const body of bodies) {
        const position = body.getAttribute('position');
        for (let i = 0; i < position.count; i += 1) {
          const point = new THREE.Vector3().fromBufferAttribute(position, i);
          const near = axis.closestPointToPoint(point, false, new THREE.Vector3());
          expect(point.distanceTo(near)).toBeLessThanOrEqual(0.02 + 1e-6);
        }
      }
    }
  });

  it.each([
    ['вертикальный', [new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 2, 0)]],
    [
      'с выходом в горизонталь',
      [new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 2, 0), new THREE.Vector3(2, 2, 0)],
    ],
  ])('короб 60×200 %s: содержимое внутри оболочки по участкам', (_, points) => {
    const line = route({
      product: product('fire_box', { w_mm: 60, h_mm: 200 }),
      contents: [{ product: cable, count: 6 }],
    });
    for (let i = 1; i < points.length; i += 1) {
      const axis = new THREE.Line3(points[i - 1], points[i]);
      const dir = axis.delta(new THREE.Vector3()).normalize();
      const shell = new THREE.Box3();
      const inner: THREE.Vector3[] = [];
      // Вершины участка: у средней части и у оси возле концов.
      const near = (geometry: THREE.BufferGeometry): THREE.Vector3[] => {
        const position = geometry.getAttribute('position');
        const result: THREE.Vector3[] = [];
        for (let k = 0; k < position.count; k += 1) {
          const p = new THREE.Vector3().fromBufferAttribute(position, k);
          const along = p.clone().sub(axis.start).dot(dir);
          if (along > 0.2 && along < axis.distance() - 0.2) result.push(p);
          else if (p.distanceTo(axis.closestPointToPoint(p, true, new THREE.Vector3())) < 0.11)
            result.push(p);
        }
        return result;
      };
      for (const part of productBodies(line, points)!.parts) {
        for (const p of near(part.geometry)) shell.expandByPoint(p);
      }
      for (const body of contentBodies(line, points)) inner.push(...near(body));
      expect(inner.length).toBeGreaterThan(0);
      shell.expandByScalar(1e-6);
      for (const p of inner) expect(shell.containsPoint(p)).toBe(true);
    }
  });

  it('лестница: сверх предела перекладин - только борта', () => {
    const ladder = product('tray_ladder', { w_mm: 300, h_mm: 100, pitch_mm: 20 });
    const long = [new THREE.Vector3(0, 0, 0), new THREE.Vector3(50, 0, 0)];
    expect(productBodies(route({ product: ladder }), long)!.parts).toHaveLength(2);
    const denied = productBodies(route({ product: ladder }), along, undefined, () => false);
    expect(denied!.parts).toHaveLength(2);
  });

  it('общий предел перекладин: лишняя линия остаётся без них, меньшая ещё помещается', () => {
    const ladder = { ...tray, form: 'tray_ladder' as const };
    const allow = createBudget(25);
    const parts = (): number =>
      productBodies(route({ product: ladder }), along, undefined, allow)!.parts.length - 2;
    expect([parts(), parts(), parts()]).toEqual([10, 10, 0]);
    expect(allow(5)).toBe(true);
    expect(allow(1)).toBe(false);
  });

  it('форма без изделия-тела или без размеров - старый путь', () => {
    expect(productBodies(route({ product: product('strip') }), along)).toBeNull();
    expect(productBodies(route({ product: product('tray_sheet') }), along)).toBeNull();
    expect(productBodies(route({}), along)).toBeNull();
  });
});

describe('изделия в сцене', () => {
  const cover = product('cover', { thickness_mm: 1 });

  it('выбор по лотку и крышке даёт индекс полилинии', () => {
    const routes = buildFloor3dRoutes(
      [
        route({ product: tray }),
        route({
          product: tray,
          cover,
          pts: [
            [0, 2000, 1000],
            [3000, 2000, 1000],
          ],
        }),
      ],
      COLORS,
      frame,
    );
    expect(hitScene(down(1, 0), null, routes)).toMatchObject({
      kind: 'mep',
      pick: { kind: 'route', index: 0 },
    });
    expect(hitScene(down(1, -2), null, routes)).toMatchObject({
      kind: 'mep',
      pick: { kind: 'route', index: 1 },
    });
    expect(routes.pickables).toHaveLength(2);
    routes.dispose();
  });

  it('подвес: щелчок по шпильке и планке даёт индекс элемента', () => {
    const hanger: IFloor3dMepElement = {
      type: 'support',
      subtype: 'hanger',
      layer: 'A',
      pos: [0, 0, 2000],
      axis: [0, 1000, 0],
      w_mm: 1200,
      h_mm: 500,
    };
    const routes = buildFloor3dRoutes([], COLORS, frame, [{ ...hanger, subtype: 'bracket' }]);
    routes.dispose();
    const hung = buildFloor3dRoutes([], COLORS, frame, [hanger]);
    const hit = { kind: 'mep', pick: { kind: 'element', index: 0 } };
    // Средняя шпилька - по горизонтали на середине высоты; планка - сверху.
    expect(
      hitScene(ray(new THREE.Vector3(-1, 2.25, 0), new THREE.Vector3(1, 0, 0)), null, hung),
    ).toMatchObject(hit);
    expect(hitScene(down(0, -0.3), null, hung)).toMatchObject(hit);
    const counts = meshesOf(hung.group).map((mesh) => (mesh as THREE.InstancedMesh).count);
    expect(counts.sort()).toEqual([1, 3]);
    const before = hung.group.children.length;
    hung.setHighlight({ kind: 'element', index: 0 });
    expect(hung.group.children.length).toBe(before + 1);
    hung.dispose();
  });

  it('setShells: оболочки прозрачнеют, содержимое трубы появляется и прячется', () => {
    const routes = buildFloor3dRoutes(
      [route({ product: pipe, contents: [{ product: cable, count: 2 }] })],
      COLORS,
      frame,
    );
    const [shell] = meshesOf(routes.group);
    const material = shell!.material as THREE.MeshStandardMaterial;
    expect(material.transparent).toBe(false);
    expect(meshesOf(routes.group)).toHaveLength(1);
    routes.setShells('ghost');
    expect(material.transparent).toBe(true);
    expect(material.depthWrite).toBe(false);
    expect(meshesOf(routes.group)).toHaveLength(2);
    const inner = meshesOf(routes.group)[1]!;
    routes.setLayerVisible('A', false);
    expect(inner.visible).toBe(false);
    routes.setLayerVisible('A', true);
    routes.setShells('solid');
    expect(inner.parent!.visible).toBe(false);
    expect(material.opacity).toBe(1);
    expect(routes.pickables).toHaveLength(1);
    routes.dispose();
  });

  it('setShells тем же режимом возвращает прозрачность, снятую «рентгеном»', () => {
    const routes = buildFloor3dRoutes([route({ product: pipe })], COLORS, frame, [], {
      shells: 'ghost',
    });
    const material = meshesOf(routes.group)[0]!.material as THREE.MeshStandardMaterial;
    material.transparent = false;
    routes.setShells('ghost');
    expect(material.transparent).toBe(true);
    routes.dispose();
  });

  it('contents: false - содержимого нет, выделение его показывает', () => {
    const line = route({ product: pipe, contents: [{ product: cable, count: 2 }] });
    const routes = buildFloor3dRoutes([line], COLORS, frame, [], {
      shells: 'ghost',
      contents: false,
    });
    expect(meshesOf(routes.group)).toHaveLength(1);
    routes.setHighlight({ kind: 'route', index: 0 });
    expect(meshesOf(routes.group).length).toBeGreaterThan(2);
    routes.dispose();
  });

  it('выделение трубы показывает содержимое поверх оболочки', () => {
    const routes = buildFloor3dRoutes(
      [route({ product: pipe, contents: [{ product: cable, count: 2 }] })],
      COLORS,
      frame,
    );
    routes.setHighlight({ kind: 'route', index: 0 });
    const overlay = routes.group.children[routes.group.children.length - 1] as THREE.Group;
    const inner = overlay.children.find(
      (node) => node instanceof THREE.Mesh && !(node.material as THREE.MeshBasicMaterial).depthTest,
    );
    expect(inner).toBeDefined();
    routes.setHighlight(null);
    routes.dispose();
  });

  it('скобы - только по опции и не больше предела; в выбор не входят', () => {
    const clipped = route({ product: cable, clip: product('clip'), clip_step_mm: 500 });
    const off = buildFloor3dRoutes([clipped], COLORS, frame);
    expect(meshesOf(off.group)).toHaveLength(1);
    off.dispose();
    const on = buildFloor3dRoutes([clipped], COLORS, frame, [], { clips: true });
    const rings = meshesOf(on.group)[1] as THREE.InstancedMesh;
    expect(rings.count).toBe(6);
    expect(on.pickables).not.toContain(rings);
    expect(on.clipsOverflow).toBe(false);
    on.dispose();
    const many = buildFloor3dRoutes(
      [{ ...clipped, clip_step_mm: 2880 / (MAX_CLIPS + 10) }],
      COLORS,
      frame,
      [],
      { clips: true },
    );
    expect(many.clipsOverflow).toBe(true);
    expect(meshesOf(many.group)).toHaveLength(1);
    many.dispose();
  });

  it('dispose освобождает геометрии, материалы и текстуры', () => {
    const routes = buildFloor3dRoutes(
      [route({ product: tray }), route({ product: pipe })],
      COLORS,
      frame,
    );
    let textures = 0;
    let disposed = 0;
    for (const mesh of meshesOf(routes.group)) {
      const material = mesh.material as THREE.MeshStandardMaterial;
      for (const texture of [material.alphaMap, material.bumpMap]) {
        if (texture === null) continue;
        textures += 1;
        texture.addEventListener('dispose', () => (disposed += 1));
      }
      mesh.geometry.addEventListener('dispose', () => (disposed += 1));
      material.addEventListener('dispose', () => (disposed += 1));
    }
    routes.dispose();
    expect(textures).toBe(2);
    expect(disposed).toBe(6);
    expect(routes.group.children).toHaveLength(0);
  });
});
