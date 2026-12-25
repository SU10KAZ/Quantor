/**
 * Выбор элемента в просмотрщике объекта (маски КР листа): id под лучом и подсветка без пересборки
 * модели. Id лежат диапазонами треугольников в `geometry.userData.ranges`.
 */

import * as THREE from 'three';

import type { IFloorEntry } from './building-viewer-floor';
import { wallIdAtFace, type IWallRange } from './building-viewer-geometry';

/** Грани на таком расстоянии вдоль луча считаются совпавшими (след вертикали на плите), м. */
const COPLANAR_M = 0.005;

const rangesOf = (geometry: THREE.BufferGeometry): readonly IWallRange[] =>
  (geometry.userData.ranges as readonly IWallRange[] | undefined) ?? [];

/** Элемент под лучом (пересечения от ближнего); пустота или геометрия без id - `null`. */
export const elementAtHits = (hits: readonly THREE.Intersection[]): string | null => {
  const nearest = hits[0]?.distance ?? 0;
  for (const hit of hits) {
    if (hit.distance - nearest > COPLANAR_M) break;
    const id = wallIdAtFace(rangesOf((hit.object as THREE.Mesh).geometry), hit.faceIndex);
    if (id) return id;
  }
  return null;
};

/**
 * Заливка и рёбра выбора поверх своих граней. Цвет выбора отличен от акцента: выбранный этаж
 * целиком красится акцентом.
 */
export const createElementHighlight = () => {
  const marks: (THREE.Mesh | THREE.LineSegments)[] = [];
  const clear = (): void => {
    for (const mark of marks.splice(0)) {
      mark.removeFromParent();
      mark.geometry.dispose();
      (mark.material as THREE.Material).dispose();
    }
  };
  const draw = (entries: readonly IFloorEntry[], id: string | null, color: string): void => {
    clear();
    if (id === null) return;
    for (const mesh of entries.flatMap((entry) => [...entry.meshes.values()])) {
      const ranges = rangesOf(mesh.geometry).filter((range) => range.id === id);
      if (!ranges.length) continue;
      const source = mesh.geometry.getAttribute('position').array;
      const positions = new Float32Array(
        ranges.reduce((sum, { start, end }) => sum + (end - start) * 9, 0),
      );
      let offset = 0;
      for (const { start, end } of ranges) {
        positions.set(source.subarray(start * 9, end * 9), offset);
        offset += (end - start) * 9;
      }
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
      const fill = new THREE.Mesh(
        geometry,
        new THREE.MeshBasicMaterial({
          color,
          transparent: true,
          opacity: 0.85,
          side: mesh.material.side,
          depthWrite: false,
          polygonOffset: true,
          polygonOffsetFactor: -2,
          polygonOffsetUnits: -2,
        }),
      );
      const edges = new THREE.LineSegments(
        new THREE.EdgesGeometry(geometry, 30),
        new THREE.LineBasicMaterial({ color, depthTest: false }),
      );
      edges.renderOrder = 10;
      // Дочерние мешу: высота этажа и разнесение достаются им сами.
      mesh.add(fill, edges);
      marks.push(fill, edges);
    }
  };
  return { draw, clear };
};
