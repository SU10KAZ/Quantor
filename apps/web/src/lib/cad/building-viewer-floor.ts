import * as THREE from 'three';

import type { SlabTone } from './building-viewer-colors';
import {
  extrudeLevels,
  mergeShells,
  mergeWalls,
  type SceneFloor,
  type ScenePlan,
} from './building-viewer-geometry';
import { stairSurface } from './stair-preview';

/** Меши одного этажа просмотрщика объекта: плита, слитые стены по материалам, окна, объём. */

/** `sill` - подоконная часть и перемычки окон; `glass` и `glassCandidate` - стекло по принятой высоте и кандидат. */
export type Part =
  | SlabTone
  | 'stairGap'
  | 'monolith'
  | 'beam'
  | 'masonry'
  | 'sill'
  | 'glass'
  | 'glassCandidate'
  | 'volume'
  | 'interval'
  | 'estimate'
  | 'edited'
  | 'addition'
  | 'disputed';

export interface IFloorEntry {
  readonly key: string;
  readonly group: THREE.Group;
  /** Смещение по высоте при полном разнесении, м. */
  readonly offset: number;
  /** Этаж здания, не поставленного на объект: рисуется полупрозрачным. */
  readonly ghost: boolean;
  readonly meshes: ReadonlyMap<Part, THREE.Mesh<THREE.BufferGeometry, THREE.MeshLambertMaterial>>;
}

type FloorMesh = THREE.Mesh<THREE.BufferGeometry, THREE.MeshLambertMaterial>;

/** Скрывает выключенные части этажа, геометрия остаётся; возвращает видимые меши. */
export const visibleMeshes = (entry: IFloorEntry, hidden: ScenePlan['hidden']): FloorMesh[] => {
  const part = hidden?.get(entry.key);
  for (const [name, mesh] of entry.meshes)
    mesh.visible =
      part === undefined ||
      (part !== 'all' &&
        (name === 'beam' || part !== (name === 'monolith' ? 'verticals' : 'slabs')));
  return [...entry.meshes.values()].filter((mesh) => mesh.visible);
};

const makeMesh = (geometry: THREE.BufferGeometry, key: string): FloorMesh => {
  const mesh = new THREE.Mesh(geometry, new THREE.MeshLambertMaterial({ transparent: true }));
  mesh.userData.floorKey = key;
  return mesh;
};

/**
 * Окна этажа: подоконная часть (от верха плиты до низа стекла) и перемычка (от верха окна до верха
 * стены) - один меш цветом кладки; стекло принятых высот и кандидатов - два меша (разная прозрачность).
 * Каждый слит в один буфер, как стены.
 */
const addWindows = (meshes: Map<Part, FloorMesh>, spec: SceneFloor): void => {
  const solid = spec.windows.flatMap((window) => [
    { id: window.id, shell: window.shell, bottom: window.sillBottom, top: window.glassBottom },
    { id: window.id, shell: window.shell, bottom: window.glassTop, top: window.lintelTop },
  ]);
  const sill = mergeWalls(solid, spec.slabTop, spec.wallTop);
  if (sill !== null) meshes.set('sill', makeMesh(sill.geometry, spec.key));
  for (const [part, accepted] of [
    ['glass', true],
    ['glassCandidate', false],
  ] as const) {
    const glass = mergeWalls(
      spec.windows
        .filter((window) => window.accepted === accepted)
        .map((window) => ({
          id: window.id,
          shell: window.shell,
          bottom: window.glassBottom,
          top: window.glassTop,
        })),
      spec.slabTop,
      spec.wallTop,
    );
    if (glass !== null) meshes.set(part, makeMesh(glass.geometry, spec.key));
  }
};

/** Меши этажа: плита, стены двух материалов (слиянием), а без стен - прозрачный объём этажа. */
export const buildFloor = (spec: SceneFloor, offset: number): IFloorEntry | null => {
  const meshes = new Map<Part, FloorMesh>();
  // Участки уровней (кровля, ступенчатый этаж) - плита по ним, иначе одна плита по контуру.
  if (!spec.hideSlab) {
    const depth = spec.surfaceOnly ? null : spec.slabTop - spec.slabBottom;
    const groups = new Map<SlabTone, SceneFloor['levels'][number][]>();
    for (const level of spec.levels) {
      const tone =
        level.probe === 'thickening' ? 'thickening' : (level.tone ?? spec.tone ?? 'slab');
      const group = groups.get(tone);
      if (group) group.push(level);
      else groups.set(tone, [level]);
    }
    if (!groups.size) groups.set(spec.tone ?? 'slab', []);
    for (const [tone, levels] of groups) {
      const slab = levels.length
        ? extrudeLevels(levels, depth)
        : mergeShells([spec.shell, ...(spec.extraShells ?? [])], spec.slabBottom, spec.slabTop);
      if (!slab) continue;
      const mesh = makeMesh(slab, spec.key);
      if (spec.surfaceOnly) mesh.material.side = THREE.DoubleSide;
      meshes.set(tone, mesh);
    }
  }
  if (spec.maskBeams?.length) {
    const geometry = extrudeLevels(spec.maskBeams, null);
    if (geometry) {
      const beam = makeMesh(geometry, spec.key);
      // Верх балки может совпадать с гранью плиты. Не сдвигаем геометрию по Z.
      beam.material.polygonOffset = true;
      beam.material.polygonOffsetFactor = -1;
      beam.material.polygonOffsetUnits = -1;
      meshes.set('beam', beam);
    }
  }
  if (spec.stairs?.length) {
    for (const inferred of [false, true]) {
      const geometry = stairSurface(spec.stairs.filter((s) => !!s.inferred === inferred));
      if (!geometry) continue;
      const mesh = makeMesh(geometry, spec.key);
      mesh.material.vertexColors = true;
      mesh.material.side = THREE.DoubleSide;
      meshes.set(inferred ? 'stairGap' : 'step', mesh);
    }
  }
  if (spec.intervalTop !== undefined && spec.intervalTop > spec.slabTop) {
    const top = spec.intervalTop;
    const geometry = extrudeLevels(
      spec.levels.map(({ shell, holes }) => ({ shell, holes, top })),
      top - spec.slabTop,
    );
    if (geometry) meshes.set('interval', makeMesh(geometry, spec.key));
  }
  if (spec.maskVerticals?.length) {
    const height = spec.wallTop - spec.slabTop;
    for (const kind of ['monolith', 'addition', 'disputed', 'estimate', 'edited'] as const) {
      const levels = spec.maskVerticals.filter((level) => (level.probe ?? 'monolith') === kind);
      if (!levels.length) continue;
      const geometry = extrudeLevels(levels, height > 0 ? height : null);
      if (!geometry) continue;
      const mesh = makeMesh(geometry, spec.key);
      if (height === 0) {
        // След лежит точно на плите: разводим буфер глубины, не меняя отметку.
        mesh.material.polygonOffset = true;
        mesh.material.polygonOffsetFactor = -1;
        mesh.material.polygonOffsetUnits = -1;
        mesh.material.side = THREE.DoubleSide;
      }
      meshes.set(kind, mesh);
    }
  }
  for (const material of ['monolith', 'masonry'] as const) {
    const merged = mergeWalls(
      spec.walls.filter((wall) => wall.material === material),
      spec.slabTop,
      spec.wallTop,
    );
    if (merged === null) continue;
    meshes.set(material, makeMesh(merged.geometry, spec.key));
  }
  addWindows(meshes, spec);
  if (
    !spec.maskVerticals &&
    !meshes.has('beam') &&
    !meshes.has('monolith') &&
    !meshes.has('masonry')
  ) {
    const volume = mergeShells(
      [spec.shell, ...(spec.extraShells ?? [])],
      spec.slabTop,
      spec.volumeTop,
    );
    if (volume !== null) {
      const mesh = makeMesh(volume, spec.key);
      mesh.material.depthWrite = false;
      meshes.set('volume', mesh);
    }
  }
  if (meshes.size === 0) return null;
  const group = new THREE.Group();
  group.userData.floorKey = spec.key;
  for (const mesh of meshes.values()) group.add(mesh);
  return {
    key: spec.key,
    group,
    offset,
    ghost: spec.ghost === true,
    meshes,
  };
};
