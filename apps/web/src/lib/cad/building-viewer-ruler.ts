import * as THREE from 'three';

import { measureLabel, snapToNearestVertex, type SceneVec3 } from './floor3d-measure';

/**
 * Замер на модели здания: два щелчка - расстояние между точками, третий начинает новый замер. Точка
 * встаёт в угол конструкции, если он рядом. Замер справочный: в объёмы не идёт.
 */

const CHIP_CLASS =
  'pointer-events-none absolute top-0 left-0 z-10 rounded-[var(--radius-sm)] border border-border bg-surface px-[var(--s-3)] py-[var(--s-2)] text-center text-sm font-medium whitespace-nowrap text-text tabular shadow-[var(--shadow-1)]';
const ORIGIN = { x: 0, y: 0, z: 0 };
const POINT_PX = 9;

export interface IViewerRuler {
  /** Щелчок по модели; `null` - мимо: точки не будет. */
  tap: (hit: THREE.Intersection | null, clientX: number, clientY: number) => void;
  clear: () => void;
  setColor: (color: string) => void;
  /** Ставит подпись по камере - при каждой отрисовке. */
  update: (width: number, height: number) => void;
  dispose: () => void;
}

const triangleOf = (hit: THREE.Intersection): readonly SceneVec3[] => {
  if (!(hit.object instanceof THREE.Mesh) || !hit.face) return [];
  const { geometry, matrixWorld } = hit.object as THREE.Mesh<THREE.BufferGeometry>;
  const position = geometry.getAttribute('position');
  return [hit.face.a, hit.face.b, hit.face.c].map((index) => {
    const vertex = new THREE.Vector3().fromBufferAttribute(position, index);
    return vertex.applyMatrix4(matrixWorld).toArray();
  });
};

export const createViewerRuler = (
  host: HTMLElement,
  dom: HTMLElement,
  scene: THREE.Scene,
  camera: THREE.Camera,
): IViewerRuler => {
  let points: readonly SceneVec3[] = [];
  const geometry = new THREE.BufferGeometry();
  // Линию видно и сквозь стены: иначе замер по фасаду пропадал бы при повороте.
  const material = { depthTest: false, transparent: true };
  const line = new THREE.Line(geometry, new THREE.LineBasicMaterial(material));
  const dots = new THREE.Points(
    geometry,
    new THREE.PointsMaterial({ ...material, size: POINT_PX, sizeAttenuation: false }),
  );
  const chip = document.createElement('div');
  chip.className = CHIP_CLASS;
  chip.hidden = true;
  chip.setAttribute('role', 'status');
  host.appendChild(chip);
  for (const item of [line, dots]) {
    item.renderOrder = 10;
    item.frustumCulled = false;
    item.visible = false;
    scene.add(item);
  }

  const draw = (): void => {
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(points.flat(), 3));
    dots.visible = points.length > 0;
    line.visible = points.length === 2;
    const [a, b] = points;
    chip.hidden = a === undefined || b === undefined;
    if (a === undefined || b === undefined) return;
    const { distance, deltas } = measureLabel(a, b, ORIGIN);
    const details = document.createElement('span');
    details.className = 'block text-xs font-normal text-muted';
    details.textContent = deltas;
    chip.replaceChildren(distance, details);
  };

  const project = (point: SceneVec3, width: number, height: number) => {
    const at = new THREE.Vector3(...point).project(camera);
    return at.z > 1 ? null : { x: (at.x * 0.5 + 0.5) * width, y: (-at.y * 0.5 + 0.5) * height };
  };

  return {
    tap: (hit, clientX, clientY) => {
      if (hit === null) return;
      const rect = dom.getBoundingClientRect();
      const { point } = snapToNearestVertex(
        hit.point.toArray(),
        triangleOf(hit),
        { x: clientX - rect.left, y: clientY - rect.top },
        (vertex) => project(vertex, rect.width, rect.height),
      );
      points = points.length === 1 ? [...points, point] : [point];
      draw();
    },
    clear: () => {
      points = [];
      draw();
    },
    setColor: (color) => {
      line.material.color.set(color);
      dots.material.color.set(color);
    },
    update: (width, height) => {
      const [a, b] = points;
      if (a === undefined || b === undefined) return;
      const at = project([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2], width, height);
      chip.style.visibility = at === null ? 'hidden' : 'visible';
      if (at !== null)
        chip.style.transform = `translate(${at.x.toFixed(1)}px, ${at.y.toFixed(1)}px) translate(-50%, calc(-100% - 8px))`;
    },
    dispose: () => {
      scene.remove(line, dots);
      geometry.dispose();
      line.material.dispose();
      dots.material.dispose();
      chip.remove();
    },
  };
};
