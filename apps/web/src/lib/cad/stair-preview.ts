import type { CadStairRead } from '@quantor/api-client';
import * as THREE from 'three';

import type { Point2 } from './building3d-geometry';
import type { IViewerLevel } from './building-viewer-geometry';

export interface IViewerStep extends IViewerLevel {
  /** Первая сторона проступи — верх подступенка. На последнем подъёме только ребро. */
  readonly riserBottom?: number;
  readonly inferred?: boolean;
}

/** Смотрим со стороны нижнего марша, иначе верхний закрывает разрыв. */
export const stairDirection = (stair: CadStairRead): [number, number, number] | undefined => {
  const first = stair.lower_m[0]?.[0];
  const turn = stair.lower_m.at(-1)?.[0];
  const other = stair.upper_m.at(-1)?.[0];
  if (!first || !turn || !other) return;
  const vector = (point: Point2) =>
    new THREE.Vector3(first[0] - point[0], 0, point[1] - first[1]).normalize();
  return vector(other).addScaledVector(vector(turn), 0.28).setY(1.12).normalize().toArray();
};

export const steps = (
  stair: CadStairRead,
  base: number,
  top: number,
  center: (p: Point2) => Point2,
): IViewerStep[] => {
  const rise = (top - base) / (stair.lower_m.length + stair.upper_m.length);
  const result: IViewerStep[] = [];
  let index = 0;
  for (const row of [stair.lower_m, stair.upper_m]) {
    row.forEach(([a, b], i) => {
      const next = row[i + 1];
      result.push({
        shell: (next ? [a, b, next[1], next[0]] : [a, b]).map(center),
        holes: [],
        riserBottom: base + rise * index,
        top: base + rise * (index + 1),
        inferred: row === stair.lower_m && stair.inferred.includes(i),
      });
      index++;
    });
    if (row === stair.lower_m)
      result.push({ shell: stair.landing_m.map(center), holes: [], top: base + rise * index });
  }
  return result;
};

/** Открытая ступенчатая поверхность без фиктивной толщины под маршем. */
export const stairSurface = (rows: readonly IViewerStep[]): THREE.BufferGeometry | null => {
  const positions: number[] = [];
  const colors: number[] = [];
  let tread = 0;
  for (const { shell, top, riserBottom } of rows) {
    const [a, b] = shell;
    if (!a || !b) continue;
    if (riserBottom !== undefined) {
      for (const [point, height] of [
        [a, riserBottom],
        [b, riserBottom],
        [b, top],
        [b, top],
        [a, top],
        [a, riserBottom],
      ] as const)
        positions.push(point[0], height, -point[1]);
    }
    while (colors.length < positions.length) colors.push(0.82);
    if (shell.length < 3) continue;
    const contour = shell.map(([x, y]) => new THREE.Vector2(x, y));
    for (const face of THREE.ShapeUtils.triangulateShape(contour, [])) {
      for (const i of face) positions.push(contour[i]!.x, top, -contour[i]!.y);
    }
    // У дальнего марша подступенки скрыты. Чередование светлоты разделяет проступи.
    const tint = riserBottom === undefined || tread++ % 2 === 0 ? 1 : 0.8;
    while (colors.length < positions.length) colors.push(tint);
  }
  if (!positions.length) return null;
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3));
  geometry.computeVertexNormals();
  return geometry;
};
