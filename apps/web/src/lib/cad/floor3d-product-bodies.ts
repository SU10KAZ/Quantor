import type { CalcProduct } from '@quantor/api-client';
import * as THREE from 'three';

import {
  DISPLAY_DN_UNKNOWN_MM,
  MM_IN_M,
  cylinderBetween,
  jointSphere,
  normalizeAxis,
} from './floor3d-mep-geometry';
import type { IRouteContent } from './floor3d-products';
import {
  boxProfile,
  circleProfile,
  coverProfile,
  packCables,
  railProfile,
  rectProfile,
  rungCount,
  rungStations,
  sideOf,
  sweepEdges,
  sweepPath,
  sweepProfile,
  trayProfile,
  type CableSpace,
  type ISweepPath,
} from './floor3d-profiles';

/**
 * Тела трассы с изделием (ADR-0072): что и из какого вида материала построить по ломаной в метрах
 * сцены. Чистые функции: материалы и меши - в `floor3d-product-materials.ts` и `floor3d-routes.ts`.
 */

export type ProductMaterialKind =
  | 'metal'
  | 'perforated'
  | 'wire'
  | 'cover'
  | 'pipe-smooth'
  | 'pipe-corrugated'
  | 'cable'
  | 'firebox'
  | 'busbar';

/** Оболочки: полупрозрачны в режиме `ghost`. */
export const SHELL_KINDS: ReadonlySet<ProductMaterialKind> = new Set([
  'cover',
  'pipe-smooth',
  'pipe-corrugated',
  'firebox',
]);

export interface IProductRouteFields {
  readonly dn_mm?: number | null;
  readonly w_mm?: number | null;
  readonly h_mm?: number | null;
  readonly product?: CalcProduct | null;
  readonly cover?: CalcProduct | null;
  readonly contents?: readonly IRouteContent[] | null;
  /** Куда открыт лоток: единичный вектор × 1000, система плана. */
  readonly up?: readonly number[] | null;
}

export interface IProductPart {
  readonly material: ProductMaterialKind;
  /** Неиндексированная, с `position`, `normal`, `uv` - сливается с любой другой частью. */
  readonly geometry: THREE.BufferGeometry;
}

export interface IProductBodies {
  readonly parts: IProductPart[];
  /** Рёбра короба и шинопровода: пары точек. */
  readonly edges: THREE.Vector3[];
}

export const MIN_SHEET_MM = 1;
export const TRAY_LIP_MM = 8;
export const RAIL_FLANGE_MM = 15;
export const RUNG_WIDTH_MM = 30;
export const RUNG_HEIGHT_MM = 15;
export const RUNG_PITCH_MM = 300;
export const RUNG_CLEARANCE_MM = 30;
/** Перекладин на линию не больше; сверх предела лестница рисуется одними бортами. */
export const MAX_LINE_RUNGS = 2_000;
export const COVER_DROP_MM = 15;
/** Стенка короба, если в изделии не задана, мм: только для отрисовки. */
export const FIRE_BOX_WALL_MM = 10;
export const PRODUCT_PIPE_SEGMENTS = 14;
/** Кабелей одного объекта на экране не больше. */
export const MAX_DRAWN_CABLES = 64;

/** Общий предел: `false` - столько уже не помещается, остаток не тратится. */
export const createBudget = (limit: number): ((count: number) => boolean) => {
  let left = limit;
  return (count) => {
    if (count > left) return false;
    left -= count;
    return true;
  };
};

const positive = (value: number | null | undefined): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value > 0;

type ProductShape =
  | {
      readonly kind: 'tray' | 'busbar' | 'firebox';
      readonly w: number;
      readonly h: number;
    }
  | { readonly kind: 'pipe' | 'cable'; readonly r: number };

/** Габарит изделия, м; `null` - форма не рисуется изделием или нет размеров (путь без изделия). */
export const productShape = (polyline: IProductRouteFields): ProductShape | null => {
  const product = polyline.product;
  if (!product) return null;
  const rect = (kind: 'tray' | 'busbar' | 'firebox'): ProductShape | null => {
    const w = product.w_mm ?? polyline.w_mm;
    const h = product.h_mm ?? polyline.h_mm;
    return positive(w) && positive(h) ? { kind, w: w / MM_IN_M, h: h / MM_IN_M } : null;
  };
  const round = (kind: 'pipe' | 'cable'): ProductShape => {
    const od = [product.od_mm, polyline.dn_mm].find(positive) ?? DISPLAY_DN_UNKNOWN_MM;
    return { kind, r: od / 2 / MM_IN_M };
  };
  switch (product.form) {
    case 'tray_ladder':
    case 'tray_perforated':
    case 'tray_sheet':
    case 'tray_wire':
      return rect('tray');
    case 'busbar':
      return rect('busbar');
    case 'fire_box':
      return rect('firebox');
    case 'pipe_corrugated':
    case 'pipe_smooth':
      return round('pipe');
    case 'cable':
      return round('cable');
    default:
      return null;
  }
};

const sheetOf = (product: CalcProduct): number =>
  Math.max(MIN_SHEET_MM, product.thickness_mm ?? MIN_SHEET_MM) / MM_IN_M;

/** Общий путь и рамка оболочки и содержимого. */
const pathOf = (
  polyline: IProductRouteFields,
  points: readonly THREE.Vector3[],
  shape: ProductShape,
): ISweepPath | null =>
  sweepPath(points, {
    up: polyline.up ? normalizeAxis(polyline.up) : null,
    wide: 'r' in shape || shape.w >= shape.h,
  });

/** UV вдоль цилиндра - в метрах (гофра с постоянным шагом). */
const scaleV = (geometry: THREE.BufferGeometry, factor: number): THREE.BufferGeometry => {
  const uv = geometry.getAttribute('uv');
  for (let i = 0; i < uv.count; i += 1) uv.setY(i, uv.getY(i) * factor);
  return geometry;
};

const loose = (geometry: THREE.BufferGeometry): THREE.BufferGeometry => {
  if (geometry.index === null) return geometry;
  const result = geometry.toNonIndexed();
  geometry.dispose();
  return result;
};

/** Цилиндры по участкам и сферы в изломах без фасонины. */
const roundBodies = (
  points: readonly THREE.Vector3[],
  radius: number,
  openEnded: boolean,
  hasFittingAt: (index: number) => boolean,
): THREE.BufferGeometry[] => {
  const result: THREE.BufferGeometry[] = [];
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1];
    const b = points[i];
    if (a === undefined || b === undefined) continue;
    const length = a.distanceTo(b);
    if (!openEnded) {
      const part = cylinderBetween(a, b, radius);
      if (part !== null) result.push(loose(scaleV(part, length)));
      continue;
    }
    if (length < 1e-9) continue;
    const tube = new THREE.CylinderGeometry(radius, radius, length, PRODUCT_PIPE_SEGMENTS, 1, true);
    scaleV(tube, length);
    tube.applyQuaternion(
      new THREE.Quaternion().setFromUnitVectors(
        new THREE.Vector3(0, 1, 0),
        b.clone().sub(a).normalize(),
      ),
    );
    const middle = a.clone().lerp(b, 0.5);
    result.push(loose(tube.translate(middle.x, middle.y, middle.z)));
  }
  for (let i = 1; i < points.length - 1; i += 1) {
    const [prev, point, next] = [points[i - 1], points[i], points[i + 1]];
    if (!prev || !point || !next || hasFittingAt(i)) continue;
    const before = point.clone().sub(prev).normalize();
    if (before.dot(next.clone().sub(point).normalize()) > 0.9999) continue;
    result.push(loose(scaleV(jointSphere(point, radius), Math.PI * radius)));
  }
  return result;
};

const rungTotal = (path: ISweepPath, pitch: number): number =>
  path.points.reduce((sum, point, i) => {
    const next = path.points[i + 1];
    return next ? sum + rungCount(point.distanceTo(next), pitch, RUNG_CLEARANCE_MM / MM_IN_M) : sum;
  }, 0);

const rungs = (path: ISweepPath, w: number, h: number, pitch: number): THREE.BufferGeometry[] => {
  const result: THREE.BufferGeometry[] = [];
  const height = Math.min(RUNG_HEIGHT_MM / MM_IN_M, h);
  path.dirs.forEach((dir, segment) => {
    const a = path.points[segment];
    const b = path.points[segment + 1];
    const up = path.ups[segment];
    if (!a || !b || !up) return;
    const across = sideOf(path, segment).negate();
    for (const d of rungStations(a.distanceTo(b), pitch, RUNG_CLEARANCE_MM / MM_IN_M)) {
      const center = a
        .clone()
        .addScaledVector(dir, d)
        .addScaledVector(up, (height - h) / 2);
      const box = new THREE.BoxGeometry(w, height, RUNG_WIDTH_MM / MM_IN_M);
      box.applyMatrix4(new THREE.Matrix4().makeBasis(across, up, dir).setPosition(center));
      result.push(loose(box));
    }
  });
  return result;
};

/** Тела трассы с изделием (без содержимого); `null` - рисовать по-старому. */
export const productBodies = (
  polyline: IProductRouteFields,
  points: readonly THREE.Vector3[],
  hasFittingAt: (index: number) => boolean = () => false,
  /** Общий предел вызова: можно ли построить ещё столько перекладин. */
  allowRungs: (count: number) => boolean = () => true,
): IProductBodies | null => {
  const shape = productShape(polyline);
  const product = polyline.product;
  if (shape === null || !product) return null;
  const parts: IProductPart[] = [];
  const edges: THREE.Vector3[] = [];
  const add = (material: ProductMaterialKind, geometry: THREE.BufferGeometry): void => {
    parts.push({ material, geometry });
  };
  if ('r' in shape) {
    const material =
      shape.kind === 'cable'
        ? 'cable'
        : product.form === 'pipe_corrugated'
          ? 'pipe-corrugated'
          : 'pipe-smooth';
    for (const part of roundBodies(points, shape.r, shape.kind === 'pipe', hasFittingAt)) {
      add(material, part);
    }
    return { parts, edges };
  }
  const { w, h } = shape;
  const path = pathOf(polyline, points, shape);
  if (path === null) return { parts, edges };
  const t = Math.min(sheetOf(product), Math.min(w, h) / 4);
  if (shape.kind === 'busbar') {
    add('busbar', sweepProfile(path, rectProfile(w, h)));
    edges.push(...sweepEdges(path, rectProfile(w, h)));
    return { parts, edges };
  }
  if (shape.kind === 'firebox') {
    const wall =
      (positive(product.thickness_mm) ? product.thickness_mm : FIRE_BOX_WALL_MM) / MM_IN_M;
    const profile = boxProfile(w, h, wall);
    add('firebox', sweepProfile(path, profile));
    edges.push(...sweepEdges(path, profile));
    return { parts, edges };
  }
  if (product.form === 'tray_ladder') {
    const flange = Math.min(RAIL_FLANGE_MM / MM_IN_M, w / 3);
    add('metal', sweepProfile(path, railProfile(w, h, t, flange, -1)));
    add('metal', sweepProfile(path, railProfile(w, h, t, flange, 1)));
    const pitch = (positive(product.pitch_mm) ? product.pitch_mm : RUNG_PITCH_MM) / MM_IN_M;
    const count = rungTotal(path, pitch);
    if (count <= MAX_LINE_RUNGS && allowRungs(count)) {
      for (const rung of rungs(path, w - 2 * t, h, pitch)) add('metal', rung);
    }
  } else if (product.form === 'tray_wire') {
    add('wire', sweepProfile(path, trayProfile(w, h, t, 0)));
  } else {
    const material = product.form === 'tray_perforated' ? 'perforated' : 'metal';
    add(material, sweepProfile(path, trayProfile(w, h, t, TRAY_LIP_MM / MM_IN_M)));
  }
  const partition = polyline.contents?.find((item) => item.product.form === 'partition')?.product;
  if (partition) {
    const sheet = sheetOf(partition);
    const inner = h - t;
    const height = positive(partition.h_mm) ? Math.min(partition.h_mm / MM_IN_M, inner) : inner;
    add('metal', sweepProfile(path, rectProfile(sheet, height, 0, -h / 2 + t + height / 2)));
  }
  const cover = polyline.cover;
  if (cover) {
    const drop = positive(cover.h_mm) ? cover.h_mm : COVER_DROP_MM;
    add(
      'cover',
      sweepProfile(path, coverProfile(w, h, sheetOf(cover), Math.min(drop / MM_IN_M, h))),
    );
  }
  return { parts, edges };
};

/** Внутреннее пространство трубы или короба; `null` - у формы нет внутренности. */
export const cableSpace = (polyline: IProductRouteFields): CableSpace | null => {
  const shape = productShape(polyline);
  const product = polyline.product;
  if (shape === null || !product) return null;
  if (shape.kind === 'pipe') {
    const od = shape.r * 2 * MM_IN_M;
    const id = positive(product.id_mm)
      ? product.id_mm
      : positive(product.thickness_mm)
        ? od - 2 * product.thickness_mm
        : od * 0.8;
    return positive(id) ? { shape: 'circle', r: Math.min(id, od) / 2 / MM_IN_M } : null;
  }
  if (!('w' in shape) || shape.kind !== 'firebox') return null;
  const wall = (positive(product.thickness_mm) ? product.thickness_mm : FIRE_BOX_WALL_MM) / MM_IN_M;
  const w = shape.w - 2 * wall;
  const h = shape.h - 2 * wall;
  return w > 0 && h > 0 ? { shape: 'rect', w, h } : null;
};

/** Кабели внутри трубы или короба: по телу на каждый. */
export const contentBodies = (
  polyline: IProductRouteFields,
  points: readonly THREE.Vector3[],
): THREE.BufferGeometry[] => {
  const shape = productShape(polyline);
  const space = cableSpace(polyline);
  if (shape === null || space === null) return [];
  const radii: number[] = [];
  for (const { product, count } of polyline.contents ?? []) {
    if (product.form !== 'cable' || !positive(product.od_mm)) continue;
    for (let i = 0; i < count && radii.length < MAX_DRAWN_CABLES; i += 1) {
      radii.push(product.od_mm / 2 / MM_IN_M);
    }
  }
  if (radii.length === 0) return [];
  const path = pathOf(polyline, points, shape);
  if (path === null) return [];
  const vertical = path.dirs.every((dir) => Math.abs(dir.y) > 0.7);
  return packCables(space, radii, vertical).map(({ s, u, r }) =>
    sweepProfile(path, circleProfile(r, s, u)),
  );
};
