import type { CadBuilding3dFloorRead, CadBuilding3dWallRead } from '@quantor/api-client';
import * as THREE from 'three';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';

import {
  MM_IN_M,
  buildBuildingPlan,
  cleanOutline,
  type IBuildingFloorSpec,
  type Point2,
} from './building3d-geometry';
import { sheetFloorTone, type SlabTone } from './building-viewer-colors';
import type { IViewerStep } from './stair-preview';

/**
 * Просмотрщик объекта (страница «3D: общий вид объекта»): чистая геометрия без DOM и без рендерера.
 *
 * Конвенция та же, что в колонке «Здание» и в 3D этажа: контур `(u, v) = (x, y)` DXF в метрах от общего
 * центра здания, в сцене three `X = u`, `Y` = высота, `Z = -v` (поворот призмы на -90° вокруг X).
 * Стены этажа - экструзия `shell` от верха плиты на высоту `floor_height - slab_thickness`
 * (не ниже 100 мм); все стены одного материала сливаются в одну геометрию. Стена с верхом по знаку
 * отметки (парапет кровли, `top_mm`) поднимается до него.
 *
 * Окна этажа (ADR-0048 п. 6) - те же высоты, что в 3D этажа: подоконная часть от верха плиты до низа
 * стекла, стекло, перемычка до верха стены; контуры уже в системе объекта. Окна без высоты сервер не
 * присылает: проём остаётся щелью.
 *
 * Этаж с участками уровней (`levels`: кровля со скатами и нишами, ступенчатый первый этаж) - плита из
 * участков, каждый своей толщины плиты под своим верхом, с отверстиями.
 */

export type ViewerWallMaterial = 'monolith' | 'masonry';

export interface IViewerWall {
  /** Идентификатор конструкции из walls.json: по нему клик в 3D находит карточку конструкции. */
  readonly id: string;
  readonly material: ViewerWallMaterial;
  /** Контур в плане, м, от общего центра. */
  readonly shell: readonly Point2[];
  /** Верх по знаку отметки (парапет), м, от общего центра по высоте; нет - верх стен этажа. */
  readonly top?: number;
}

/** Окно этажа: контур проёма в плане и четыре отметки по высоте, м, от общего центра. */
export interface IViewerWindow {
  readonly id: string;
  readonly shell: readonly Point2[];
  /** Низ подоконной части (верх плиты); равен `glassBottom`, если подоконной части нет. */
  readonly sillBottom: number;
  readonly glassBottom: number;
  readonly glassTop: number;
  /** Верх перемычки (верх стены); равен `glassTop`, если перемычки нет. */
  readonly lintelTop: number;
  /** Высота принята человеком (принятый вид фасада или ручной ввод); иначе - кандидат, бледнее. */
  readonly accepted: boolean;
}

/** Участок плиты на своей отметке; контуры, м, от общего центра; верх плиты, м, по высоте. */
export interface IViewerLevel {
  /** Элемент маски КР: по нему щелчок в 3D находит контур плана. */
  readonly id?: string;
  readonly shell: readonly Point2[];
  readonly holes: readonly (readonly Point2[])[];
  readonly top: number;
  /** Перепад в пробе КР: null — только поверхность; отсутствие — толщина этажа. */
  readonly depth?: number | null;
  readonly probe?: 'addition' | 'disputed' | 'thickening' | 'estimate' | 'edited';
  readonly tone?: SlabTone;
}

export interface IViewerFloorSpec extends IBuildingFloorSpec {
  readonly walls: readonly IViewerWall[];
  /** Окна этажа с высотой; пусто - окон нет или контуры не запрошены. */
  readonly windows: readonly IViewerWindow[];
  /** Участки уровней плиты; пусто - одна плита по `shell`. */
  readonly levels: readonly IViewerLevel[];
  /** Тон плиты этажа; у участка `levels` может быть свой. Нет - плита корпуса. */
  readonly tone?: SlabTone;
  /** Верх стен, м, от общего центра по высоте (низ стен = верх плиты). */
  readonly wallTop: number;
  /** Этаж здания, не поставленного на объект («Весь объект»): рисуется полупрозрачным. */
  readonly ghost?: boolean;
}

/** Подпись группы (корпус, секция) над зданием в режиме «Весь объект»; координаты сцены, м. */
export interface IViewerGroupLabel {
  readonly key: string;
  readonly text: string;
  /** Короткая подпись уровня у края модели на узком экране. */
  readonly compactText?: string;
  readonly x: number;
  readonly y: number;
  readonly z: number;
  /** Верхний этаж группы: при разнесении подпись поднимается вместе с ним. */
  readonly floorKey: string;
  /** Вторая строка подписи: здание не поставлено на объект. */
  readonly note?: string;
}

export interface IViewerPlan {
  readonly floors: readonly IViewerFloorSpec[];
  readonly size: { readonly width: number; readonly depth: number; readonly height: number };
  /** Отметка (мм), от которой отсчитаны высоты плана: нужна, чтобы свести группы к общим отметкам. */
  readonly zCenterMm: number;
  /** Подписи групп; у плана одного здания пусто. */
  readonly labels: readonly IViewerGroupLabel[];
}

// Сцене нужны отметки и геометрия, но не задание cad_walls: у масок КР его нет.
export type SceneFloor = Omit<IViewerFloorSpec, 'floor'> & {
  readonly floor: Pick<CadBuilding3dFloorRead, 'base_z_mm'> &
    Partial<Pick<CadBuilding3dFloorRead, 'floor_height_mm'>>;
  /** Маски КР с внутренними кольцами. При неизвестной высоте показываем только след. */
  readonly maskVerticals?: readonly IViewerLevel[];
  /** Сечение в метрах от верха до низа. У ступенчатого сечения несколько частей с общим id. */
  readonly maskBeams?: readonly (IViewerLevel & { id: string; depth: number | null })[];
  readonly stairs?: readonly IViewerStep[];
  /** Только индикатор промежутка между планами, не высота конструкций. */
  readonly intervalTop?: number;
  readonly hideSlab?: boolean;
  /** Для обзора КР: поверхность без выдуманной толщины. */
  readonly surfaceOnly?: boolean;
};
/** Что скрыто у этажа без пересборки геометрии: весь этаж, плиты или вертикали масок. */
export type HiddenPart = 'all' | 'slabs' | 'verticals';
export type ScenePlan = Omit<IViewerPlan, 'floors'> & {
  readonly startDirection?: readonly [number, number, number];
  /** Площадка КР: осмотр нижних граней и свой кадр. */
  readonly siteModel?: boolean;
  /** Центр модели в плане, м. Нет - контуры отсчитаны от общего центра. */
  readonly center?: Point2;
  /** Камера вписывается при смене этого ключа; нет - при смене набора этажей. */
  readonly cameraKey?: string;
  readonly hidden?: ReadonlyMap<string, HiddenPart>;
  /** Этажи с непринятых листов: все их тела одного цвета «На проверке». Нет - обычные цвета. */
  readonly reviewKeys?: ReadonlySet<string>;
  readonly floors: readonly SceneFloor[];
  /** В разнесённой подземной части подписываем уровни вместо общей группы. */
  readonly explodedLabels?: readonly IViewerGroupLabel[];
  /** Для широких подземных плит, которые закрывают друг друга в аксонометрии. */
  readonly minExplodeGapM?: number;
};

/** Диапазон треугольников слитой геометрии, принадлежащий одной конструкции: `[start, end)`. */
export interface IWallRange {
  readonly id: string;
  readonly start: number;
  readonly end: number;
}

export interface IMergedWalls {
  readonly geometry: THREE.BufferGeometry;
  /** Диапазоны по порядку слияния: по ним `faceIndex` луча переводится в конструкцию. */
  readonly ranges: readonly IWallRange[];
}

export interface IViewerBounds {
  /** Центр описанной сферы в координатах сцены, м. */
  readonly center: readonly [number, number, number];
  readonly radius: number;
}

export interface IWallCounts {
  readonly monolith: number;
  readonly masonry: number;
  readonly partition: number;
}

/** Нижняя граница высоты стены, мм: толщина плиты не должна «съедать» этаж. */
export const MIN_WALL_HEIGHT_MM = 100;
/** Зазор между этажами при «разнесении» - в высотах этажа. */
export const EXPLODE_GAP_FACTOR = 1.5;
/** Площадь контура меньше этого (м2) - вырожденный контур, не строится. */
const MIN_AREA_M2 = 1e-6;
const FALLBACK_FLOOR_HEIGHT_M = 3;

/** Высота стен этажа, мм. */
export const wallHeightMm = (
  floor: Pick<CadBuilding3dFloorRead, 'floor_height_mm' | 'slab_thickness_mm'>,
): number => {
  const height =
    floor.floor_height_mm -
    (Number.isFinite(floor.slab_thickness_mm) ? floor.slab_thickness_mm : 0);
  return Number.isFinite(height) ? Math.max(MIN_WALL_HEIGHT_MM, height) : MIN_WALL_HEIGHT_MM;
};

/**
 * Материал стены для окраски: монолит - отдельно, кладка и перегородки - вместе. Плита перекрытия как
 * стена не строится (плита этажа рисуется по контуру), для неё `null`.
 */
export const wallMaterialOf = (kind: CadBuilding3dWallRead['kind']): ViewerWallMaterial | null => {
  if (kind === 'floor_slab') return null;
  return kind === 'monolith_wall' || kind === 'monolith_pylon' || kind === 'monolith_column'
    ? 'monolith'
    : 'masonry';
};

/** Число конструкций этажа по видам; `null` - контуров конструкций в ответе нет. */
export const countWalls = (
  walls: readonly CadBuilding3dWallRead[] | null | undefined,
): IWallCounts | null => {
  if (!walls) return null;
  let monolith = 0;
  let masonry = 0;
  let partition = 0;
  for (const wall of walls) {
    if (wall.kind === 'frame_partition') partition += 1;
    else if (wallMaterialOf(wall.kind) === 'monolith') monolith += 1;
    else if (wall.kind === 'masonry') masonry += 1;
  }
  return { monolith, masonry, partition };
};

const polygonAreaM2 = (shell: readonly Point2[]): number => {
  let sum = 0;
  for (let i = 0; i < shell.length; i += 1) {
    const a = shell[i] as Point2;
    const b = shell[(i + 1) % shell.length] as Point2;
    sum += a[0] * b[1] - b[0] * a[1];
  }
  return Math.abs(sum) / 2;
};

/** План просмотрщика: призмы этажей колонки «Здание» плюс контуры стен каждого этажа. Нет этажей с отметкой - `null`. */
export const buildViewerPlan = (floors: readonly CadBuilding3dFloorRead[]): IViewerPlan | null => {
  const base = buildBuildingPlan(floors);
  if (base === null) return null;
  const toPlan = ([x, y]: readonly [number, number]): Point2 => [
    (x - base.center.x) / MM_IN_M,
    (y - base.center.y) / MM_IN_M,
  ];
  const height = (mm: number): number => (mm - base.center.z) / MM_IN_M;
  const specs: IViewerFloorSpec[] = base.floors.map((spec) => {
    const walls: IViewerWall[] = [];
    for (const wall of spec.floor.walls ?? []) {
      // Контур остаётся на листе, но общая высота этажа не доказывает верх перегородки.
      if (wall.height_pending) continue;
      const material = wallMaterialOf(wall.kind);
      const outline = cleanOutline(wall.shell);
      if (material === null || outline === null) continue;
      const shell = outline.map(toPlan);
      if (polygonAreaM2(shell) < MIN_AREA_M2) continue;
      const top = wall.top_mm;
      walls.push(
        top === null || top === undefined
          ? { id: wall.id, material, shell }
          : { id: wall.id, material, shell, top: height(top) },
      );
    }
    const windows: IViewerWindow[] = [];
    for (const window of spec.floor.windows ?? []) {
      const outline = cleanOutline(window.shell);
      if (outline === null) continue;
      const shell = outline.map(toPlan);
      if (polygonAreaM2(shell) < MIN_AREA_M2) continue;
      windows.push({
        id: window.opening_id,
        shell,
        sillBottom: height(window.sill_z_bottom_mm),
        glassBottom: height(window.glass_z_bottom_mm),
        glassTop: height(window.glass_z_top_mm),
        lintelTop: height(window.lintel_z_top_mm),
        accepted: window.accepted,
      });
    }
    const levels: IViewerLevel[] = [];
    for (const zone of spec.floor.levels ?? []) {
      const outline = cleanOutline(zone.shell);
      if (outline === null) continue;
      const holes = zone.holes
        .map((ring) => cleanOutline(ring))
        .filter((ring): ring is NonNullable<typeof ring> => ring !== null)
        .map((ring) => ring.map(toPlan));
      levels.push({ shell: outline.map(toPlan), holes, top: height(zone.top_mm) });
    }
    return {
      ...spec,
      walls,
      windows,
      levels,
      tone: sheetFloorTone(spec.floor),
      wallTop: spec.slabTop + wallHeightMm(spec.floor) / MM_IN_M,
    };
  });
  return { floors: specs, size: base.size, zCenterMm: base.center.z, labels: [] };
};

/** Номер уровня каждого этажа снизу вверх: этажи на одной отметке (мм) делят уровень. */
const levelRanks = (plan: ScenePlan): { ranks: ReadonlyMap<string, number>; levels: number } => {
  const marks = [...new Set(plan.floors.map((spec) => Math.round(spec.floor.base_z_mm)))].sort(
    (a, b) => a - b,
  );
  const index = new Map(marks.map((mark, position) => [mark, position]));
  const ranks = new Map<string, number>();
  for (const spec of plan.floors)
    ranks.set(spec.key, index.get(Math.round(spec.floor.base_z_mm)) ?? 0);
  return { ranks, levels: marks.length };
};

/** Типовая (медианная) высота этажа плана, м. */
const typicalFloorHeightM = (plan: ScenePlan): number => {
  const heights = plan.floors
    .map((spec) => (spec.floor.floor_height_mm ?? 0) / MM_IN_M)
    .filter((value) => Number.isFinite(value) && value > 0)
    .sort((a, b) => a - b);
  return heights[Math.floor(heights.length / 2)] ?? FALLBACK_FLOOR_HEIGHT_M;
};

/**
 * Сдвиг каждого этажа по вертикали при «разнесении», м: уровень снизу вверх × зазор
 * (`EXPLODE_GAP_FACTOR` типовых высот этажа). Нижний уровень остаётся на месте.
 */
export const explodeOffsets = (plan: ScenePlan): ReadonlyMap<string, number> => {
  const gap = Math.max(plan.minExplodeGapM ?? 0, EXPLODE_GAP_FACTOR * typicalFloorHeightM(plan));
  const { ranks } = levelRanks(plan);
  return new Map([...ranks].map(([key, rank]) => [key, rank * gap]));
};

export const floorBottom = (floor: SceneFloor): number =>
  floor.maskBeams?.reduce(
    (low, beam) => Math.min(low, beam.top - (beam.depth ?? 0)),
    floor.slabBottom,
  ) ?? floor.slabBottom;

/** Описанная сфера здания в координатах сцены; с `exploded` - с учётом раздвинутых этажей. */
export const viewerBounds = (plan: ScenePlan, exploded: boolean): IViewerBounds => {
  const offsets = exploded ? explodeOffsets(plan) : null;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const spec of plan.floors) {
    if (plan.hidden?.get(spec.key) === 'all') continue;
    const shift = offsets?.get(spec.key) ?? 0;
    minY = Math.min(minY, floorBottom(spec) + shift);
    maxY = Math.max(maxY, spec.volumeTop + shift);
  }
  if (minY > maxY) [minY, maxY] = [0, 0];
  const height = maxY - minY;
  const { width, depth } = plan.size;
  const [u, v] = plan.center ?? [0, 0];
  return {
    center: [u, (minY + maxY) / 2, -v],
    radius: Math.max(0.5, Math.sqrt(width * width + depth * depth + height * height) / 2),
  };
};

/**
 * Расстояние от камеры до центра, при котором сфера радиуса `radius` целиком в кадре
 * (по меньшему из вертикального и горизонтального углов обзора), с запасом `margin`.
 */
export const fitDistance = (
  radius: number,
  fovDeg: number,
  aspect: number,
  margin = 1.08,
): number => {
  const vertical = THREE.MathUtils.degToRad(fovDeg) / 2;
  const horizontal = Math.atan(Math.tan(vertical) * Math.max(0.1, aspect));
  return (Math.max(radius, 0.1) / Math.sin(Math.min(vertical, horizontal))) * margin;
};

/** Контур без подряд идущих одинаковых вершин; меньше трёх вершин - `null`. */
const dedupe = (shell: readonly Point2[]): Point2[] | null => {
  const points: Point2[] = [];
  for (const point of shell) {
    const last = points[points.length - 1];
    if (last === undefined || last[0] !== point[0] || last[1] !== point[1]) points.push(point);
  }
  return points.length >= 3 ? points : null;
};

/** Контур призмы: вершины против часовой стрелки в плане и треугольники крышки (тройки индексов). */
interface IPrism {
  readonly points: readonly Point2[];
  readonly caps: readonly number[];
}

/** Удвоенная ориентированная площадь треугольника плана: > 0 - против часовой стрелки. */
const cross2 = (a: Point2, b: Point2, c: Point2): number =>
  (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);

/** Подготовка призмы: обход против часовой стрелки и триангуляция крышки; нечего строить - `null`. */
const preparePrism = (shell: readonly Point2[]): IPrism | null => {
  const deduped = dedupe(shell);
  if (deduped === null) return null;
  let area = 0;
  for (let i = 0; i < deduped.length; i += 1) {
    const a = deduped[i] as Point2;
    const b = deduped[(i + 1) % deduped.length] as Point2;
    area += a[0] * b[1] - b[0] * a[1];
  }
  if (area === 0 || !Number.isFinite(area)) return null;
  const points = area > 0 ? deduped : [...deduped].reverse();
  let faces: number[][];
  try {
    faces = THREE.ShapeUtils.triangulateShape(
      points.map(([u, v]) => new THREE.Vector2(u, v)),
      [],
    );
  } catch {
    // Триангуляция самопересечения не берёт: контур пропускается, остальные строятся.
    return null;
  }
  const caps: number[] = [];
  for (const face of faces) {
    const [i, j, k] = face;
    if (i === undefined || j === undefined || k === undefined) continue;
    const a = points[i];
    const b = points[j];
    const c = points[k];
    if (a === undefined || b === undefined || c === undefined) continue;
    // Крышка против часовой стрелки в плане: в сцене её нормаль смотрит вверх.
    if (cross2(a, b, c) >= 0) caps.push(i, j, k);
    else caps.push(i, k, j);
  }
  return caps.length === 0 ? null : { points, caps };
};

/** Треугольников в призме: две крышки и по два на каждую боковую грань. */
const prismTriangles = (prism: IPrism): number =>
  (prism.caps.length / 3) * 2 + prism.points.length * 2;

/**
 * Запись призмы в общие буферы с позиции `offset` (в вершинах). Сцена: `X = u`, `Y` - высота, `Z = -v`.
 * Нормали плоские, по граням - как у `ExtrudeGeometry` без фасок; UV не нужны (материалы без текстур).
 */
const writePrism = (
  prism: IPrism,
  yBottom: number,
  yTop: number,
  positions: Float32Array,
  normals: Float32Array,
  offset: number,
): number => {
  let at = offset * 3;
  const put = (u: number, y: number, v: number, nx: number, ny: number, nz: number): void => {
    positions[at] = u;
    positions[at + 1] = y;
    positions[at + 2] = -v;
    normals[at] = nx;
    normals[at + 1] = ny;
    normals[at + 2] = nz;
    at += 3;
  };
  const { points, caps } = prism;
  for (let t = 0; t < caps.length; t += 3) {
    const a = points[caps[t] as number] as Point2;
    const b = points[caps[t + 1] as number] as Point2;
    const c = points[caps[t + 2] as number] as Point2;
    // Верх: обход против часовой стрелки в плане - нормаль +Y; низ - обратный обход, нормаль -Y.
    put(a[0], yTop, a[1], 0, 1, 0);
    put(b[0], yTop, b[1], 0, 1, 0);
    put(c[0], yTop, c[1], 0, 1, 0);
    put(a[0], yBottom, a[1], 0, -1, 0);
    put(c[0], yBottom, c[1], 0, -1, 0);
    put(b[0], yBottom, b[1], 0, -1, 0);
  }
  for (let i = 0; i < points.length; i += 1) {
    const a = points[i] as Point2;
    const b = points[(i + 1) % points.length] as Point2;
    const du = b[0] - a[0];
    const dv = b[1] - a[1];
    const length = Math.hypot(du, dv);
    // Наружная нормаль ребра обхода против часовой стрелки: (dv, -du) в плане, в сцене (dv, 0, du).
    const nx = length > 0 ? dv / length : 0;
    const nz = length > 0 ? du / length : 0;
    put(a[0], yBottom, a[1], nx, 0, nz);
    put(b[0], yBottom, b[1], nx, 0, nz);
    put(b[0], yTop, b[1], nx, 0, nz);
    put(a[0], yBottom, a[1], nx, 0, nz);
    put(b[0], yTop, b[1], nx, 0, nz);
    put(a[0], yTop, a[1], nx, 0, nz);
  }
  return at / 3;
};

const geometryOf = (positions: Float32Array, normals: Float32Array): THREE.BufferGeometry => {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute('normal', new THREE.BufferAttribute(normals, 3));
  return geometry;
};

/** Призма из контура от `yBottom` до `yTop`, м; нельзя построить (вырожденный или самопересекающийся контур) - `null`. */
export const extrudeShell = (
  shell: readonly Point2[],
  yBottom: number,
  yTop: number,
): THREE.BufferGeometry | null => mergeWalls([{ id: '', shell }], yBottom, yTop)?.geometry ?? null;

/**
 * Конструкции одним мешем: все призмы пишутся сразу в один буфер (без промежуточных геометрий и
 * слияния), с диапазонами треугольников каждой. Контур, который не строится, пропускается. Нечего
 * строить - `null`.
 */
export const mergeWalls = (
  walls: readonly {
    readonly id: string;
    readonly shell: readonly Point2[];
    readonly top?: number;
    /** Свой низ призмы (окно: подоконная часть, стекло, перемычка); нет - `yBottom`. */
    readonly bottom?: number;
  }[],
  yBottom: number,
  yTop: number,
): IMergedWalls | null => {
  const prisms: { id: string; prism: IPrism; top: number; bottom: number }[] = [];
  const ranges: IWallRange[] = [];
  let triangles = 0;
  for (const wall of walls) {
    // Верх по знаку отметки (парапет) - свой; ниже низа стены - стена не строится.
    const top = wall.top ?? yTop;
    const bottom = wall.bottom ?? yBottom;
    if (!(top - bottom > 0)) continue;
    const prism = preparePrism(wall.shell);
    if (prism === null) continue;
    const count = prismTriangles(prism);
    ranges.push({ id: wall.id, start: triangles, end: triangles + count });
    triangles += count;
    prisms.push({ id: wall.id, prism, top, bottom });
  }
  if (prisms.length === 0) return null;
  const positions = new Float32Array(triangles * 9);
  const normals = new Float32Array(triangles * 9);
  let offset = 0;
  for (const { prism, top, bottom } of prisms)
    offset = writePrism(prism, bottom, top, positions, normals, offset);
  return { geometry: geometryOf(positions, normals), ranges };
};

/**
 * Плита из участков уровней: каждый участок с отверстиями - призма толщиной `thickness` под своим верхом.
 * Сцена та же: `X = u`, `Y` - высота, `Z = -v` (форма в плоскости XY выдавливается по Z и
 * поворачивается на -90° вокруг X). Для следа вертикали без высоты (`null`) — плоская
 * поверхность без экструзии. Нечего строить - `null`.
 */
export const extrudeLevels = (
  levels: readonly IViewerLevel[],
  thickness: number | null,
): THREE.BufferGeometry | null => {
  if (thickness !== null && !(thickness > 0)) return null;
  const parts: THREE.BufferGeometry[] = [];
  const ranges: IWallRange[] = [];
  let triangles = 0;
  for (const level of levels) {
    const depth = level.depth === undefined ? thickness : level.depth;
    if (depth !== null && !(depth > 0)) continue;
    const shape = new THREE.Shape(level.shell.map(([u, v]) => new THREE.Vector2(u, v)));
    for (const hole of level.holes)
      shape.holes.push(new THREE.Path(hole.map(([u, v]) => new THREE.Vector2(u, v))));
    const geometry =
      depth === null
        ? new THREE.ShapeGeometry(shape)
        : new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false });
    geometry.rotateX(-Math.PI / 2);
    geometry.translate(0, level.top - (depth ?? 0), 0);
    // Атрибуты как у слитых призм (позиция и нормали): без UV слияние не спотыкается о разный состав.
    geometry.deleteAttribute('uv');
    const part = geometry.index === null ? geometry : geometry.toNonIndexed();
    if (part !== geometry) geometry.dispose();
    const count = part.getAttribute('position').count / 3;
    ranges.push({ id: level.id ?? '', start: triangles, end: triangles + count });
    triangles += count;
    parts.push(part);
  }
  if (parts.length === 0) return null;
  const merged = mergeGeometries(parts, false);
  for (const part of parts) part.dispose();
  // Диапазоны лежат в самой геометрии: она общая у копий одинаковых этажей.
  if (merged && ranges.some((range) => range.id)) merged.userData.ranges = ranges;
  return merged;
};

/** Все контуры одним мешем: слияние в одну геометрию. Нечего сливать - `null`. */
export const mergeShells = (
  shells: readonly (readonly Point2[])[],
  yBottom: number,
  yTop: number,
): THREE.BufferGeometry | null =>
  mergeWalls(
    shells.map((shell) => ({ id: '', shell })),
    yBottom,
    yTop,
  )?.geometry ?? null;

/** Конструкция, которой принадлежит треугольник слитой геометрии; номера нет в диапазонах - `null`. */
export const wallIdAtFace = (
  ranges: readonly IWallRange[],
  faceIndex: number | null | undefined,
): string | null => {
  if (
    faceIndex === undefined ||
    faceIndex === null ||
    !Number.isInteger(faceIndex) ||
    faceIndex < 0
  )
    return null;
  let low = 0;
  let high = ranges.length - 1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    const range = ranges[mid] as IWallRange;
    if (faceIndex < range.start) high = mid - 1;
    else if (faceIndex >= range.end) low = mid + 1;
    else return range.id;
  }
  return null;
};
