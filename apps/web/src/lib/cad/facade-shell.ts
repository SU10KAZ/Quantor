import type {
  CadBuilding3dFloorRead,
  FacadeBindingRead,
  FacadeElementV2,
  FacadeViewRead,
} from '@quantor/api-client';

import type { FacadeKind, IArFloor, IFacadeShell } from './building-kinds';
import { floorKey, type Point2 } from './building3d-geometry';

/**
 * Оболочка фасада в 3D здания: элементы привязанных видов ложатся на участки граней, которые нашёл
 * сервер. Это только показ. Элемент рисуется габаритом, вынос от стены условный, площади и
 * количества отсюда не берутся.
 */

const KINDS: Readonly<Record<FacadeElementV2['element_kind'], FacadeKind>> = {
  cladding_zone: 'facade_cladding',
  plinth: 'facade_bands',
  blind_area: 'facade_bands',
  belt_course: 'facade_bands',
  cornice: 'facade_bands',
  parapet: 'facade_bands',
  curtain_wall: 'facade_curtain_walls',
  window: 'facade_windows',
  balcony_door: 'facade_windows',
  entrance_door: 'facade_windows',
  balcony: 'facade_balconies',
  loggia: 'facade_balconies',
};

/** Условный вынос от грани плиты, мм: проёмы и пояски видны поверх облицовки. */
const DEPTH_MM: Readonly<Record<FacadeKind, number>> = {
  facade_cladding: 60,
  facade_bands: 140,
  facade_curtain_walls: 110,
  facade_windows: 90,
  facade_balconies: 600,
};

const DRAWN_BINDINGS: readonly FacadeBindingRead['binding_status'][] = ['linked', 'manual', 'weak'];
const LEVEL_TOLERANCE_MM = 1;
const MIN_SIZE_MM = 1;

const numberOf = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null;

const pointOf = (value: unknown): Point2 | null => {
  if (!Array.isArray(value)) return null;
  const [x, y] = [numberOf(value[0]), numberOf(value[1])];
  return x === null || y === null ? null : [x, y];
};

/** Участок грани: начало, единичное направление, наружная нормаль и его место на развёртке вида. */
interface ISpan {
  readonly start: Point2;
  readonly axis: Point2;
  readonly normal: Point2;
  readonly from: number;
  readonly to: number;
  readonly bottomMm: number | null;
  readonly topMm: number | null;
  /** Перевод доли листа в мм развёртки: `a * x + b`. */
  readonly a: number | null;
  readonly b: number;
}

const spansOf = (binding: FacadeBindingRead): ISpan[] =>
  (binding.segments ?? []).flatMap((raw) => {
    const covered = binding.covered_edge_ids ?? null;
    if (covered !== null && !covered.some((id) => id === raw.edge_id)) return [];
    const row = { ...binding.axis_transform, ...raw };
    const [start, end] = [pointOf(row.start_mm), pointOf(row.end_mm)];
    const [from, to] = [numberOf(row.c0_mm), numberOf(row.c1_mm)];
    if (start === null || end === null || from === null || to === null || to <= from) return [];
    const [dx, dy] = [end[0] - start[0], end[1] - start[1]];
    const length = Math.hypot(dx, dy);
    if (length < MIN_SIZE_MM) return [];
    const axis: Point2 = [dx / length, dy / length];
    return [
      {
        start,
        axis,
        // Контур обходится против часовой стрелки: наружу - вправо по ходу.
        normal: pointOf(row.normal) ?? [axis[1], -axis[0]],
        from,
        to,
        bottomMm: numberOf(row.z_bottom_mm),
        topMm: numberOf(row.z_top_mm),
        a: numberOf(row.a),
        b: numberOf(row.b) ?? 0,
      },
    ];
  });

/** Границы элемента по листу в долях; `null` - контура нет. */
const sheetRange = (element: FacadeElementV2): readonly [number, number] | null => {
  if (element.polygon?.length) {
    const xs = element.polygon.map(([x]) => x);
    return [Math.min(...xs), Math.max(...xs)];
  }
  return element.bbox ? [element.bbox[0], element.bbox[2]] : null;
};

/** Положение элемента на развёртке участка, мм: по листу, а без него - по размерам элемента. */
const rangeOf = (element: FacadeElementV2, span: ISpan): readonly [number, number] | null => {
  const sheet = sheetRange(element);
  const [u0, u1] =
    sheet !== null && span.a !== null
      ? [span.a * sheet[0] + span.b, span.a * sheet[1] + span.b]
      : [element.u0_mm ?? null, element.u1_mm ?? null];
  return u0 === null || u1 === null ? null : [Math.min(u0, u1), Math.max(u0, u1)];
};

const heightsOf = (element: FacadeElementV2): readonly [number, number] | null => {
  const height = element.height_mm ?? null;
  const bottom =
    element.z_bottom_mm ??
    (height !== null && element.z_top_mm != null ? element.z_top_mm - height : null);
  const top = element.z_top_mm ?? (height !== null && bottom !== null ? bottom + height : null);
  return bottom === null || top === null || top <= bottom ? null : [bottom, top];
};

/** Этажи здания, на которые приходится участок: по одному листу на отметку. */
const levelsOf = (
  floors: readonly CadBuilding3dFloorRead[],
  groupKey: string,
  span: ISpan,
): CadBuilding3dFloorRead[] => {
  const levels = new Map<number, CadBuilding3dFloorRead>();
  for (const floor of floors) {
    if (floor.group_key !== groupKey || !floor.elevation_known) continue;
    const near =
      span.bottomMm === null || Math.abs(floor.base_z_mm - span.bottomMm) <= LEVEL_TOLERANCE_MM;
    if (near && !levels.has(floor.base_z_mm)) levels.set(floor.base_z_mm, floor);
  }
  return [...levels.values()];
};

const shellOf = (span: ISpan, from: number, to: number, depth: number): readonly Point2[] => {
  const at = (along: number, out: number): Point2 => [
    span.start[0] + span.axis[0] * (along - span.from) + span.normal[0] * out,
    span.start[1] + span.axis[1] * (along - span.from) + span.normal[1] * out,
  ];
  return [at(from, 0), at(to, 0), at(to, depth), at(from, depth)];
};

export type FacadeShellsByFloor = ReadonlyMap<string, readonly IFacadeShell[]>;

/** Элементы фасадов по ключам этажей (`floorKey`). Отклонённое и непривязанное не показывается. */
export const facadeShells = (
  views: readonly FacadeViewRead[],
  bindings: readonly FacadeBindingRead[],
  floors: readonly CadBuilding3dFloorRead[],
): FacadeShellsByFloor => {
  const result = new Map<string, IFacadeShell[]>();
  const byView = new Map(bindings.map((binding) => [binding.facade_view_id, binding]));
  for (const view of views) {
    const binding = byView.get(view.id);
    const groupKey = binding?.group_key;
    if (view.status === 'rejected' || !binding || !groupKey) continue;
    if (!DRAWN_BINDINGS.includes(binding.binding_status)) continue;
    const elements = (view.elements_v2 ?? []).filter((item) => item.status !== 'rejected');
    for (const span of spansOf(binding)) {
      for (const floor of levelsOf(floors, groupKey, span)) {
        const floorTop = span.topMm ?? floor.base_z_mm + floor.floor_height_mm;
        const key = floorKey(floor);
        const shells = result.get(key) ?? [];
        for (const element of elements) {
          const [range, heights] = [rangeOf(element, span), heightsOf(element)];
          if (range === null || heights === null) continue;
          const [from, to] = [Math.max(range[0], span.from), Math.min(range[1], span.to)];
          const bottomMm = Math.max(heights[0], floor.base_z_mm);
          const topMm = Math.min(heights[1], floorTop);
          if (to - from < MIN_SIZE_MM || topMm - bottomMm < MIN_SIZE_MM) continue;
          const kind = KINDS[element.element_kind];
          shells.push({
            id: `${view.id}:${element.element_id}`,
            kind,
            candidate: view.status !== 'accepted' || element.status !== 'accepted',
            shell: shellOf(span, from, to, DEPTH_MM[kind]),
            bottomMm,
            topMm,
          });
        }
        if (shells.length > 0) result.set(key, shells);
      }
    }
  }
  return result;
};

/** Добавляет этажам включённые слои фасада; ничего не включено - те же этажи. */
export const withFacadeShells = (
  floors: readonly IArFloor[],
  shells: FacadeShellsByFloor,
  on: ReadonlySet<FacadeKind>,
): readonly IArFloor[] => {
  if (on.size === 0 || shells.size === 0) return floors;
  return floors.map((floor) => {
    const shown = (shells.get(floorKey(floor)) ?? []).filter(({ kind }) => on.has(kind));
    return shown.length > 0 ? { ...floor, facadeShells: shown } : floor;
  });
};
