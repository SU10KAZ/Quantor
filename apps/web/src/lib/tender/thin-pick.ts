import * as THREE from 'three';

/**
 * Попадание по тонким линиям: кабель тоньше пикселя, точным лучом в него не попасть. Расстояние
 * считается на экране - от курсора до проекции отрезков. Чистая геометрия без сцены и React.
 */

export interface IThinSegments {
  /** По шесть чисел на отрезок, в системе своей группы, м. */
  readonly positions: Float32Array;
  /** Номер линии каждого отрезка. */
  readonly owners: Int32Array;
}

export interface IScreenAim {
  readonly camera: THREE.PerspectiveCamera;
  /** Размер холста и точка щелчка в нём, CSS-пиксели. */
  readonly width: number;
  readonly height: number;
  readonly x: number;
  readonly y: number;
}

export interface IScreenNear {
  readonly owner: number;
  /** Расстояние до курсора, пикселей. */
  readonly px: number;
  /** Расстояние вдоль взгляда, м. */
  readonly depth: number;
  /** Ближайшая к курсору точка линии в мире. */
  readonly point: THREE.Vector3;
}

/** Линии группы не дальше `tolerance` пикселей от курсора: по одной лучшей записи на линию. */
export const nearOnScreen = (
  { positions, owners }: IThinSegments,
  matrixWorld: THREE.Matrix4,
  { camera, width, height, x, y }: IScreenAim,
  tolerance: number,
): IScreenNear[] => {
  const view = new THREE.Matrix4().multiplyMatrices(camera.matrixWorldInverse, matrixWorld);
  const e = camera.projectionMatrix.elements;
  const [sx, sy, ox, oy] = [e[0] ?? 0, e[5] ?? 0, e[8] ?? 0, e[9] ?? 0];
  const near = camera.near;
  const a = new THREE.Vector3();
  const b = new THREE.Vector3();
  const best = new Map<number, IScreenNear>();
  for (let i = 0; i < owners.length; i += 1) {
    a.fromArray(positions, i * 6).applyMatrix4(view);
    b.fromArray(positions, i * 6 + 3).applyMatrix4(view);
    // Часть за камерой отсекается по ближней плоскости.
    if (a.z > -near && b.z > -near) continue;
    if (a.z > -near) a.lerp(b, (a.z + near) / (a.z - b.z));
    if (b.z > -near) b.lerp(a, (b.z + near) / (b.z - a.z));
    const ax = ((sx * a.x + ox * a.z) / -a.z + 1) * 0.5 * width;
    const ay = (1 - (sy * a.y + oy * a.z) / -a.z) * 0.5 * height;
    const dx = ((sx * b.x + ox * b.z) / -b.z + 1) * 0.5 * width - ax;
    const dy = (1 - (sy * b.y + oy * b.z) / -b.z) * 0.5 * height - ay;
    const length = dx * dx + dy * dy;
    const t = length === 0 ? 0 : Math.min(1, Math.max(0, ((x - ax) * dx + (y - ay) * dy) / length));
    const px = Math.hypot(ax + dx * t - x, ay + dy * t - y);
    if (!(px <= tolerance)) continue;
    const owner = owners[i] ?? 0;
    const known = best.get(owner);
    if (known !== undefined && known.px <= px) continue;
    // Доля на экране - не доля в пространстве: поправка на перспективу.
    const s = (t * -a.z) / ((1 - t) * -b.z + t * -a.z);
    const local = a.clone().lerp(b, s);
    const depth = -local.z;
    best.set(owner, { owner, px, depth, point: local.applyMatrix4(camera.matrixWorld) });
  }
  return [...best.values()];
};
