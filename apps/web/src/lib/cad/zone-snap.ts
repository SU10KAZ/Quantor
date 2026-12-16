import type { CadZoneRead } from '@quantor/api-client';

import type { NormalizedPoint } from '@/lib/viewer/coordinates';
import { GridIndex } from '@/lib/viewer/spatial-index';

export const SNAP_RADIUS_PX = 10;
/** Ограничитель интерфейса при отдалении, не допуск строительного расчёта. */
export const SNAP_RADIUS_MM = 50;

export type SnapKind = 'corner' | 'vertex' | 'intersection' | 'edge' | 'ortho' | 'none';

export interface ISnapResult {
  readonly point: NormalizedPoint;
  readonly kind: SnapKind;
  readonly label?: string;
}

export interface ISnapScale {
  readonly x: number;
  readonly y: number;
}

export interface ISnapShape {
  readonly points: readonly (readonly [number, number])[];
  readonly closed: boolean;
  readonly source?: string;
  readonly edgeLabels?: readonly string[];
}

interface ISnapEdge {
  readonly a: NormalizedPoint;
  readonly b: NormalizedPoint;
  readonly source?: string;
}

export interface ISnapIndex {
  readonly vertices: readonly NormalizedPoint[];
  readonly edges: readonly ISnapEdge[];
  readonly vertexGrid: GridIndex<number>;
  readonly edgeGrid: GridIndex<number>;
  readonly mm?: ISnapScale;
  readonly candidate?: number;
  readonly vertexLabels?: ReadonlyMap<number, string>;
  readonly sourceIndex?: ISnapIndex;
}

export interface ISnapOptions {
  readonly index: ISnapIndex;
  readonly walls?: ISnapIndex | null;
  /** Размер листа на экране в CSS-пикселях. */
  readonly scale: ISnapScale;
  readonly placed: readonly NormalizedPoint[];
  readonly shift: boolean;
  readonly alt: boolean;
  readonly radiusPx?: number;
  readonly radiusMm?: number;
  readonly candidate?: number;
}

export const zonesToSnapShapes = (zones: readonly CadZoneRead[]): ISnapShape[] =>
  zones.map((zone) => ({ points: zone.points, closed: zone.kind !== 'door' }));

export const buildSnapIndex = (shapes: readonly ISnapShape[]): ISnapIndex => {
  const vertices: NormalizedPoint[] = [];
  const edges: ISnapEdge[] = [];
  const vertexGrid = new GridIndex<number>();
  const edgeGrid = new GridIndex<number>();
  const vertexLabels = new Map<number, string>();
  for (const shape of shapes) {
    const points = shape.points.map(([x, y]) => ({ x, y }));
    for (const [i, { x, y }] of points.entries()) {
      const label = shape.edgeLabels?.[i];
      if (label) vertexLabels.set(vertices.length, `Начало · ${label}`);
      vertexGrid.set(vertices.length, { minX: x, minY: y, maxX: x, maxY: y });
      vertices.push({ x, y });
    }
    const count = points.length;
    const last = shape.closed && count > 2 ? count : count - 1;
    for (let at = 0; at < last; at += 1) {
      const a = points[at];
      const b = points[(at + 1) % count];
      if (!a || !b || (a.x === b.x && a.y === b.y)) continue;
      edgeGrid.set(edges.length, {
        minX: Math.min(a.x, b.x),
        minY: Math.min(a.y, b.y),
        maxX: Math.max(a.x, b.x),
        maxY: Math.max(a.y, b.y),
      });
      edges.push({ a, b, source: shape.edgeLabels?.[at] ?? shape.source });
    }
  }
  return { vertices, edges, vertexGrid, edgeGrid, vertexLabels };
};

const distance = (a: NormalizedPoint, b: NormalizedPoint, scale: ISnapScale) =>
  Math.hypot((a.x - b.x) * scale.x, (a.y - b.y) * scale.y);

const along = ({ a, b }: ISnapEdge, t: number) => ({
  x: a.x + (b.x - a.x) * t,
  y: a.y + (b.y - a.y) * t,
});

/** Концы уже есть в индексе вершин. Не продолжаем отрезки за их пределы. */
const crossing = (one: ISnapEdge, two: ISnapEdge): NormalizedPoint | null => {
  const dx = one.b.x - one.a.x;
  const dy = one.b.y - one.a.y;
  const ex = two.b.x - two.a.x;
  const ey = two.b.y - two.a.y;
  const det = dx * ey - dy * ex;
  if (Math.abs(det) < 1e-14) return null;
  const x = two.a.x - one.a.x;
  const y = two.a.y - one.a.y;
  const t = (x * ey - y * ex) / det;
  const u = (x * dy - y * dx) / det;
  return t > 0 && t < 1 && u > 0 && u < 1 ? along(one, t) : null;
};

/** Приоритет: угол стены, вершина зоны/черновика, пересечение, грань стены, ребро зоны. */
export const snapCandidates = (raw: NormalizedPoint, options: ISnapOptions): ISnapResult[] => {
  const { scale, placed, walls, index, shift, alt } = options;
  const radius = options.radiusPx ?? SNAP_RADIUS_PX;
  if (alt || !(scale.x > 0 && scale.y > 0 && radius >= 0)) return [];
  const mm = walls?.mm ?? index.mm;
  const limit = options.radiusMm ?? SNAP_RADIUS_MM;
  const anchor = placed.at(-1);
  const ortho = shift && anchor;
  const horizontal =
    ortho && Math.abs((raw.x - ortho.x) * scale.x) >= Math.abs((raw.y - ortho.y) * scale.y);
  const target = ortho ? (horizontal ? { x: raw.x, y: ortho.y } : { x: ortho.x, y: raw.y }) : raw;
  const bounds = {
    minX: target.x - radius / scale.x,
    maxX: target.x + radius / scale.x,
    minY: target.y - radius / scale.y,
    maxY: target.y + radius / scale.y,
  };
  const hits: { result: ISnapResult; priority: number; px: number }[] = [];
  const nearby: { edge: ISnapEdge; px: number }[] = [];
  const add = (point: NormalizedPoint, kind: SnapKind, priority: number, label?: string) => {
    const px = distance(point, target, scale);
    if (px > radius || (anchor && distance(point, anchor, scale) < 1e-7)) return;
    if (mm && distance(point, target, mm) > limit + 1e-8) return;
    if (point.x < 0 || point.y < 0 || point.x > 1 || point.y > 1) return;
    hits.push({ result: label ? { point, kind, label } : { point, kind }, priority, px });
  };
  const visit = (data: ISnapIndex, wall: boolean) => {
    for (const at of data.vertexGrid.search(bounds)) {
      const vertex = data.vertices[at];
      if (vertex) add(vertex, wall ? 'corner' : 'vertex', wall ? 0 : 1, data.vertexLabels?.get(at));
    }
    for (const at of data.edgeGrid.search(bounds)) {
      const edge = data.edges[at];
      if (!edge) continue;
      const { a, b } = edge;
      let t: number;
      if (ortho) {
        const axis = horizontal ? 'y' : 'x';
        if (a[axis] === b[axis]) continue;
        t = (target[axis] - a[axis]) / (b[axis] - a[axis]);
        if (t < 0 || t > 1) continue;
      } else {
        const dx = (b.x - a.x) * scale.x;
        const dy = (b.y - a.y) * scale.y;
        const dot = (target.x - a.x) * scale.x * dx + (target.y - a.y) * scale.y * dy;
        t = Math.max(0, Math.min(1, dot / (dx * dx + dy * dy)));
      }
      const point = along(edge, t);
      const px = distance(point, target, scale);
      if (px > radius) continue;
      if (!ortho) nearby.push({ edge, px });
      add(point, 'edge', wall ? 3 : 4, edge.source);
    }
  };
  if (walls?.sourceIndex) visit(walls.sourceIndex, true);
  if (walls) visit(walls, true);
  visit(index, false);
  for (const point of placed) add(point, 'vertex', 1);
  // Ограничиваем попарную проверку в плотном узле, не весь поиск граней.
  const local = nearby.sort((a, b) => a.px - b.px).slice(0, 32);
  local.forEach(({ edge }, i) => {
    for (let j = 0; j < i; j++) {
      const other = local[j];
      if (!other) continue;
      const point = crossing(edge, other.edge);
      if (point)
        add(point, 'intersection', 2, [edge.source, other.edge.source].filter(Boolean).join(' × '));
    }
  });
  const results: ISnapResult[] = [];
  const seen = new Set<string>();
  for (const { result } of hits.sort((a, b) => a.priority - b.priority || a.px - b.px)) {
    const key = `${result.point.x.toFixed(10)}:${result.point.y.toFixed(10)}`;
    if (!seen.has(key)) results.push(result);
    seen.add(key);
  }
  if (ortho && !results.length) results.push({ point: target, kind: 'ortho' });
  return results;
};

export const snapPoint = (raw: NormalizedPoint, options: ISnapOptions): ISnapResult => {
  const hits = snapCandidates(raw, options);
  if (!hits.length) return { point: raw, kind: 'none' };
  const offset = options.candidate ?? options.walls?.candidate ?? 0;
  const at = ((offset % hits.length) + hits.length) % hits.length;
  const hit = hits[at];
  if (!hit) return { point: raw, kind: 'none' };
  if (options.walls?.candidate === undefined || hit.kind === 'ortho') return hit;
  const labels = {
    corner: 'Угол стены',
    vertex: 'Вершина',
    edge: 'Ребро зоны',
    intersection: '',
    none: '',
  };
  const number = hits.length > 1 ? `${at + 1}/${hits.length} ` : '';
  return { ...hit, label: `${number}${hit.label ?? labels[hit.kind]}` };
};
