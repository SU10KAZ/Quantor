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

const elementOf = (hit: THREE.Intersection) =>
  wallIdAtFace(rangesOf((hit.object as THREE.Mesh).geometry), hit.faceIndex);

/** Элемент под лучом (пересечения от ближнего); пустота или геометрия без id - `null`. */
export const elementAtHits = (
  hits: readonly THREE.Intersection[],
  entries: readonly IFloorEntry[] = [],
): string | null => {
  const first = hits[0];
  if (!first) return null;
  // Сквозь прозрачную плиту выбирается балка того же вида. В стороне от балки доступна плита.
  const floor = entries.find((entry) => entry.meshes.get('slab') === first.object);
  const beam = floor?.meshes.get('beam');
  const throughSlab = beam && hits.find((hit) => hit.object === beam);
  if (throughSlab) return elementOf(throughSlab);
  const nearest = first.distance;
  for (const hit of hits) {
    if (hit.distance - nearest > COPLANAR_M) break;
    const id = elementOf(hit);
    if (id) return id;
  }
  return null;
};

/**
 * Заливка и рёбра выбора поверх своих граней. Цвет выбора отличен от акцента: акцентом оттеняется
 * выбранный этаж.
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
  const drawFloor = (entry: IFloorEntry, id: string, color: string): void => {
    for (const [part, mesh] of entry.meshes) {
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
          // Заливка выбранной плиты тоже должна пропускать балки.
          opacity: part === 'slab' && entry.meshes.has('beam') ? 0.3 : 0.85,
          side: mesh.material.side,
          depthWrite: false,
          depthTest: part !== 'beam',
          polygonOffset: true,
          polygonOffsetFactor: -2,
          polygonOffsetUnits: -2,
        }),
      );
      // Балка видна при выборе на PDF даже за стеной и полупрозрачной плитой.
      if (part === 'beam') fill.renderOrder = 9;
      const edges = new THREE.LineSegments(
        new THREE.EdgesGeometry(geometry, 30),
        new THREE.LineBasicMaterial({ color, depthTest: false, transparent: part === 'beam' }),
      );
      edges.renderOrder = 10;
      // Дочерние мешу: высота этажа и разнесение достаются им сами.
      mesh.add(fill, edges);
      marks.push(fill, edges);
    }
  };
  const draw = (entries: readonly IFloorEntry[], id: string | null, color: string): void => {
    clear();
    if (id === null) return;
    for (const entry of entries) drawFloor(entry, id, color);
  };
  return { draw, clear };
};
