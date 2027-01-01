import type {
  CadBuilding3dDoorRead,
  CadBuilding3dFloorRead,
  CadBuilding3dLiftShaftRead,
  CadBuilding3dStairFlightRead,
  CadBuilding3dStairRead,
} from '@quantor/api-client';
import * as THREE from 'three';

import { cleanOutline, MM_IN_M, type Point2 } from './building3d-geometry';
import {
  arOpacity,
  HOVER_TINT,
  SELECTED_TINT,
  type ArTone,
  type FacadeTone,
  type IBuildingViewerColors,
} from './building-viewer-colors';
import type { IFloorEntry } from './building-viewer-floor';
import {
  mergeWalls,
  wallMaterialOf,
  type SceneFloor,
  type ScenePlan,
} from './building-viewer-geometry';
import { stairSurface, type IViewerStep } from './stair-preview';

/** Элементы АР: приходят в ответе, только когда их выдача включена на сервере. */
export const AR_KINDS = ['doors', 'lift_doors', 'lintels', 'stairs', 'shafts'] as const;
export type ArKind = (typeof AR_KINDS)[number];

/** Виды конструкций, которые можно скрыть на модели по листам; плиты держат этаж и видны всегда. */
export type BuildingKind = 'monolith' | 'masonry' | 'windows' | ArKind;

export const AR_KIND_TONES: Readonly<Record<ArKind, ArTone>> = {
  doors: 'door',
  lift_doors: 'liftDoor',
  lintels: 'lintel',
  stairs: 'stair',
  shafts: 'liftShaft',
};

/** Слои оболочки фасада (ADR-0082): строятся из привязанных видов, в ответе здания их нет. */
export const FACADE_KINDS = [
  'facade_cladding',
  'facade_bands',
  'facade_curtain_walls',
  'facade_windows',
  'facade_balconies',
] as const;
export type FacadeKind = (typeof FACADE_KINDS)[number];

export const FACADE_KIND_TONES: Readonly<Record<FacadeKind, FacadeTone>> = {
  facade_cladding: 'facadeCladding',
  facade_bands: 'facadeBand',
  facade_curtain_walls: 'facadeCurtain',
  facade_windows: 'facadeWindow',
  facade_balconies: 'facadeBalcony',
};

/** Часть элемента фасада в пределах этажа: след в плане и отметки, мм, в системе контура плиты. */
export interface IFacadeShell {
  readonly id: string;
  readonly kind: FacadeKind;
  /** Вид или элемент не принят человеком: рисуется бледнее. */
  readonly candidate: boolean;
  readonly shell: readonly Point2[];
  readonly bottomMm: number;
  readonly topMm: number;
}

/**
 * Этаж с шахтами, которые через него проходят (сервер присылает шахты на здание целиком), и с
 * показанными слоями фасада.
 */
export interface IArFloor extends CadBuilding3dFloorRead {
  readonly lift_shafts?: readonly CadBuilding3dLiftShaftRead[];
  readonly facadeShells?: readonly IFacadeShell[];
}

const doorKind = (door: CadBuilding3dDoorRead): ArKind =>
  door.kind === 'lift_door' ? 'lift_doors' : 'doors';

const withoutAr = (floor: IArFloor, off: ReadonlySet<BuildingKind>): Partial<IArFloor> => ({
  ...(floor.doors && { doors: floor.doors.filter((door) => !off.has(doorKind(door))) }),
  ...(floor.lintels && off.has('lintels') && { lintels: [] }),
  ...(floor.stairs && off.has('stairs') && { stairs: [] }),
  ...(floor.lift_shafts && off.has('shafts') && { lift_shafts: [] }),
});

export const withoutKinds = (
  floors: readonly IArFloor[],
  off: ReadonlySet<BuildingKind>,
): readonly IArFloor[] =>
  off.size === 0
    ? floors
    : floors.map((floor) => ({
        ...floor,
        walls: floor.walls?.filter((wall) => {
          const material = wallMaterialOf(wall.kind);
          return material === null || !off.has(material);
        }),
        windows: off.has('windows') ? [] : floor.windows,
        ...withoutAr(floor, off),
      }));

/** Ключ уровня в `storey_keys` шахты. */
const storeyKey = (floor: Pick<CadBuilding3dFloorRead, 'group_key' | 'base_z_mm'>): string =>
  `${floor.group_key}:z${floor.base_z_mm}`;

const contains = (ring: readonly Point2[], [x, y]: Point2): boolean => {
  let inside = false;
  ring.forEach(([x1, y1], i) => {
    const [x2, y2] = ring[(i + 1) % ring.length] as Point2;
    if (y1 > y !== y2 > y && x < ((x2 - x1) * (y - y1)) / (y2 - y1) + x1) inside = !inside;
  });
  return inside;
};

/** Лист, на котором стоит шахта: уровень бывает собран из нескольких листов-частей. */
const shaftSheet = (
  parts: readonly CadBuilding3dFloorRead[],
  shaft: CadBuilding3dLiftShaftRead,
): CadBuilding3dFloorRead | undefined => {
  const zone = cleanOutline(shaft.zone_shell) ?? [];
  const mean = (axis: 0 | 1): number =>
    zone.reduce((sum, point) => sum + point[axis], 0) / Math.max(1, zone.length);
  const center: Point2 = [mean(0), mean(1)];
  return (
    parts.find((floor) =>
      [floor.outline, ...(floor.outline_parts ?? [])].some((ring) =>
        contains(cleanOutline(ring) ?? [], center),
      ),
    ) ?? parts[0]
  );
};

/** Раздаёт шахты здания этажам, через которые они проходят; шахт нет - те же этажи. */
export const withLiftShafts = (
  floors: readonly CadBuilding3dFloorRead[],
  shafts: readonly CadBuilding3dLiftShaftRead[] | undefined,
): readonly IArFloor[] => {
  if (!shafts?.length) return floors;
  const levels = new Map<string, CadBuilding3dFloorRead[]>();
  for (const floor of floors) {
    if (!floor.elevation_known) continue;
    const key = storeyKey(floor);
    levels.set(key, [...(levels.get(key) ?? []), floor]);
  }
  const owned = new Map<CadBuilding3dFloorRead, CadBuilding3dLiftShaftRead[]>();
  for (const shaft of shafts) {
    for (const key of shaft.storey_keys ?? []) {
      const sheet = shaftSheet(levels.get(key) ?? [], shaft);
      if (sheet) owned.set(sheet, [...(owned.get(sheet) ?? []), shaft]);
    }
  }
  return floors.map((floor) => {
    const own = owned.get(floor);
    return own ? { ...floor, lift_shafts: own } : floor;
  });
};

const ASSUMPTION = 'skill_assumption';
const isAssumed = (source: string | undefined): boolean => source === ASSUMPTION;
// У лестницы, марша и площадки источник по умолчанию в контракте - допущение, у остальных - правило.
const isStairAssumed = (part: { readonly resolution_source?: string }): boolean =>
  isAssumed(part.resolution_source ?? ASSUMPTION);
const stairParts = (stair: CadBuilding3dStairRead) => [
  stair,
  ...(stair.flights ?? []),
  ...(stair.landings ?? []),
];

/** Элементы АР этажа по видам: по одному признаку «принят по допущению»; исключённых дверей здесь нет. */
export const arElements = (floor: IArFloor): Readonly<Record<ArKind, readonly boolean[]>> => {
  const doors = (kind: ArKind): boolean[] =>
    (floor.doors ?? [])
      .filter((door) => !door.excluded_reason && doorKind(door) === kind)
      .map((door) => isAssumed(door.resolution_source));
  return {
    doors: doors('doors'),
    lift_doors: doors('lift_doors'),
    lintels: (floor.lintels ?? []).map((lintel) => isAssumed(lintel.resolution_source)),
    stairs: (floor.stairs ?? []).map((stair) => stairParts(stair).some(isStairAssumed)),
    shafts: (floor.lift_shafts ?? []).map((shaft) => isAssumed(shaft.resolution_source)),
  };
};

/** Виды АР, которые есть на модели; этажи без отметки в 3D не строятся. */
export const arKindsOf = (floors: readonly IArFloor[]): readonly ArKind[] => {
  const known = floors.filter((floor) => floor.elevation_known).map(arElements);
  return AR_KINDS.filter((kind) => known.some((elements) => elements[kind].length > 0));
};

/** Слои фасада, которые сейчас есть на модели. */
export const facadeKindsOf = (floors: readonly IArFloor[]): readonly FacadeKind[] => {
  const known = floors.filter((floor) => floor.elevation_known);
  return FACADE_KINDS.filter((kind) =>
    known.some((floor) => floor.facadeShells?.some((shell) => shell.kind === kind)),
  );
};

type ModelKind = ArKind | FacadeKind;
const MODEL_KINDS: readonly ModelKind[] = [...AR_KINDS, ...FACADE_KINDS];
const MODEL_KIND_TONES = { ...AR_KIND_TONES, ...FACADE_KIND_TONES };

export interface IArGeometry {
  readonly kind: ModelKind;
  /** Принято по допущению или ещё не принято: рисуется бледнее. */
  readonly candidate: boolean;
  readonly geometry: THREE.BufferGeometry;
}

interface IArSolid {
  readonly kind: ModelKind;
  readonly candidate: boolean;
  readonly id: string;
  readonly shell: readonly Point2[];
  readonly bottom: number;
  readonly top: number;
}

type Place = (point: Point2) => Point2;
type Height = (mm: number) => number;

/** Ступени марша от нижнего подступенка; без толщины, как у лестниц на масках КР. */
const flightSteps = (
  flight: CadBuilding3dStairFlightRead,
  place: Place,
  height: Height,
): IViewerStep[] => {
  const [x0, y0] = flight.start_xy_mm;
  const [x1, y1] = flight.end_xy_mm;
  const { riser_count: risers, tread_count: treads, width_mm: width, z_bottom_mm: base } = flight;
  if (x0 === undefined || y0 === undefined || x1 === undefined || y1 === undefined) return [];
  const length = Math.hypot(x1 - x0, y1 - y0);
  if (!(length > 0 && width > 0 && risers >= 1 && treads >= 1 && flight.z_top_mm > base)) return [];
  const [ux, uy] = [(x1 - x0) / length, (y1 - y0) / length];
  const rise = (flight.z_top_mm - base) / risers;
  const edge = (step: number, side: 1 | -1): Point2 => {
    const along = (length / treads) * step;
    const across = (width / 2) * side;
    return place([x0 + ux * along - uy * across, y0 + uy * along + ux * across]);
  };
  return Array.from({ length: risers }, (_, i) => ({
    // Последний подъём выходит на площадку: у него только подступенок.
    shell:
      i < treads
        ? [edge(i, -1), edge(i, 1), edge(i + 1, 1), edge(i + 1, -1)]
        : [edge(i, -1), edge(i, 1)],
    holes: [],
    riserBottom: height(base + rise * i),
    top: height(base + rise * (i + 1)),
  }));
};

const stairSteps = (
  stairs: readonly CadBuilding3dStairRead[],
  candidate: boolean,
  place: Place,
  height: Height,
): IViewerStep[] =>
  stairs.flatMap((stair) => {
    const shown = (part: { readonly resolution_source?: string }): boolean =>
      (isStairAssumed(stair) || isStairAssumed(part)) === candidate;
    const landings = (stair.landings ?? []).filter(shown).flatMap((landing) => {
      const shell = cleanOutline(landing.shell_mm);
      return shell ? [{ shell: shell.map(place), holes: [], top: height(landing.z_top_mm) }] : [];
    });
    const flights = (stair.flights ?? []).filter(shown);
    return [...flights.flatMap((flight) => flightSteps(flight, place, height)), ...landings];
  });

/**
 * Геометрия АР этажа, слитая по видам и источнику, в координатах сцены. Место берётся от первой вершины
 * контура и верха плиты: сдвиг здания на «Всём объекте» уже учтён в них. Шахта режется по этажам, чтобы
 * разноситься и выделяться вместе с ними.
 */
export const arGeometries = (spec: SceneFloor): IArGeometry[] => {
  // У масок КР этих полей нет: их сцена остаётся прежней.
  const floor: Partial<IArFloor> = spec.floor;
  const { doors = [], lintels = [], stairs = [], lift_shafts: shafts = [] } = floor;
  const facade = floor.facadeShells ?? [];
  const sizes = [doors, lintels, stairs, shafts, facade].map((items) => items.length);
  if (sizes.every((size) => size === 0)) return [];
  const from = cleanOutline(floor.outline ?? [])?.[0];
  const to = spec.shell[0];
  if (from === undefined || to === undefined) return [];
  const base = spec.floor.base_z_mm;
  const place: Place = ([x, y]) => [
    to[0] + (x - from[0]) / MM_IN_M,
    to[1] + (y - from[1]) / MM_IN_M,
  ];
  const height: Height = (mm) => spec.slabTop + (mm - base) / MM_IN_M;

  const solids: IArSolid[] = [];
  const add = (
    kind: ArKind,
    item: { id: string; source?: string; ring: readonly Point2[] | null },
    bottomMm: number,
    topMm: number,
  ): void => {
    if (item.ring === null) return;
    solids.push({
      kind,
      candidate: isAssumed(item.source),
      id: item.id,
      shell: item.ring.map(place),
      bottom: height(bottomMm),
      top: height(topMm),
    });
  };
  for (const door of doors) {
    if (door.excluded_reason) continue;
    const ring = cleanOutline(door.leaf_shell ?? []) ?? cleanOutline(door.shell);
    const item = { id: door.opening_id, source: door.resolution_source, ring };
    add(doorKind(door), item, door.z_bottom_mm, door.z_top_mm);
  }
  for (const lintel of lintels) {
    const ring = cleanOutline(lintel.shell);
    const item = { id: lintel.opening_id, source: lintel.resolution_source, ring };
    add('lintels', item, lintel.z_bottom_mm, lintel.z_top_mm);
  }
  for (const shaft of shafts) {
    const key = storeyKey({ group_key: floor.group_key ?? '', base_z_mm: base });
    const lowest = shaft.storey_keys?.[0] === key;
    const item = {
      id: shaft.shaft_id,
      source: shaft.resolution_source,
      ring: cleanOutline(shaft.zone_shell),
    };
    // Приямок известен только у нижнего этажа шахты; неизвестный не достраивается.
    const bottom = lowest ? (shaft.z_bottom_mm ?? base) : base;
    add('shafts', item, bottom, Math.min(shaft.z_top_mm, base + (floor.floor_height_mm ?? 0)));
  }
  for (const { id, kind, candidate, shell, bottomMm, topMm } of facade) {
    const [bottom, top] = [height(bottomMm), height(topMm)];
    solids.push({ id, kind, candidate, shell: shell.map(place), bottom, top });
  }

  const result: IArGeometry[] = [];
  for (const kind of MODEL_KINDS) {
    for (const candidate of [false, true]) {
      const geometry =
        kind === 'stairs'
          ? stairSurface(stairSteps(stairs, candidate, place, height))
          : (mergeWalls(
              solids.filter((solid) => solid.kind === kind && solid.candidate === candidate),
              spec.slabTop,
              spec.wallTop,
            )?.geometry ?? null);
      if (geometry) result.push({ kind, candidate, geometry });
    }
  }
  return result;
};

type ArMesh = THREE.Mesh<THREE.BufferGeometry, THREE.MeshLambertMaterial>;

/** Вид этажа: доля акцента и предел непрозрачности (приглушённый или не поставленный на объект). */
export interface IArLook {
  readonly tint: number;
  readonly limit: number;
}

/** Меши АР в группах этажей: двигаются с этажом при разнесении, выбираются вместе с ним. */
export const createArLayer = () => {
  const floors = new Map<string, { part: IArGeometry; mesh: ArMesh }[]>();
  const accent = new THREE.Color();
  const clear = (): void => {
    for (const { mesh } of [...floors.values()].flat()) {
      mesh.removeFromParent();
      mesh.geometry.dispose();
      mesh.material.dispose();
    }
    floors.clear();
  };
  /** Прежние меши освобождаются; возвращает новые - цели для луча. */
  const set = (plan: ScenePlan | null, entries: readonly IFloorEntry[]): ArMesh[] => {
    clear();
    const groups = new Map(entries.map((entry) => [entry.key, entry.group]));
    for (const spec of plan?.floors ?? []) {
      const group = groups.get(spec.key);
      if (group === undefined || floors.has(spec.key)) continue;
      const items = arGeometries(spec).map((part) => {
        const stairs = part.kind === 'stairs';
        const material = new THREE.MeshLambertMaterial({
          transparent: true,
          vertexColors: stairs,
          side: stairs ? THREE.DoubleSide : THREE.FrontSide,
          // Грани проёма совпадают с гранями стены и плиты.
          polygonOffset: true,
          polygonOffsetFactor: -1,
          polygonOffsetUnits: -1,
        });
        const mesh: ArMesh = new THREE.Mesh(part.geometry, material);
        mesh.userData.floorKey = spec.key;
        group.add(mesh);
        return { part, mesh };
      });
      if (items.length) floors.set(spec.key, items);
    }
    return [...floors.values()].flat().map(({ mesh }) => mesh);
  };
  const style = (key: string, colors: IBuildingViewerColors, look: IArLook): void => {
    for (const { part, mesh } of floors.get(key) ?? []) {
      const { material } = mesh;
      const tone = MODEL_KIND_TONES[part.kind];
      material.color.set(colors[tone]).lerp(accent.set(colors.accent), look.tint);
      material.opacity = Math.min(arOpacity(tone, part.candidate), look.limit);
      const transparent = material.opacity < 1;
      if (material.transparent !== transparent) {
        material.transparent = transparent;
        material.needsUpdate = true;
      }
      material.depthWrite = !transparent;
    }
  };
  /** «Сети без стен»: элементы АР прячутся вместе со стенами, луч их тоже не видит. */
  const show = (key: string, visible: boolean): void => {
    for (const { mesh } of floors.get(key) ?? []) mesh.visible = visible;
  };
  return { set, style, show, clear };
};

/** Доля акцента у выбранного и наведённого этажа. */
export const lookTint = (selected: boolean, hovered: boolean): number => {
  if (selected) return SELECTED_TINT;
  return hovered ? HOVER_TINT : 0;
};
