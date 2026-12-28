import type { CadMonolithSheetMasksRead, CadZoneRead } from '@quantor/api-client';

import { GridIndex } from '@/lib/viewer/spatial-index';

import { type ISnapScale, type ISnapShape, SNAP_RADIUS_PX } from './zone-snap';
import { normalizeMonolithPoint } from './monolith-painter';
import { ringArea, segmentsTouch, strictlyInside } from './zone-split';
import { zoneTitle } from './zones';

type Pair = [number, number];

/** Участок правки и контекст сверки. Контакт в XY не означает связи в Z. */
export const zoneContext = (area: Pair[], masks: CadMonolithSheetMasksRead) => {
  const [w, h] = masks.page_size_pt;
  const probe = area[0];
  if (!probe || !w || !h || w <= 0 || h <= 0) return null;
  const grid = new GridIndex<number>();
  const bounds = ([x, y]: Pair, [u, v]: Pair) => ({
    minX: Math.min(x, u),
    maxX: Math.max(x, u),
    minY: Math.min(y, v),
    maxY: Math.max(y, v),
  });
  const next = (ring: Pair[], i: number) => ring[i + 1] ?? ring[0]!;
  area.forEach((a, i) => grid.set(i, bounds(a, next(area, i))));
  const touches = (ring: Pair[]) =>
    ring.some((a, i) => {
      const b = next(ring, i);
      for (const j of grid.search(bounds(a, b))) {
        if (segmentsTouch(a, b, area[j]!, next(area, j))) return true;
      }
      return false;
    });
  const neighbors = new Set<string>();
  const levels = new Set<string>();
  const openings = new Set<string>();
  for (const el of masks.elements) {
    for (const [part, polygon] of el.polygons_pt.entries()) {
      const rings = polygon.map((raw) =>
        raw.flatMap(([x, y]): Pair[] =>
          x === undefined || y === undefined
            ? []
            : [[...normalizeMonolithPoint(x, y, w, h, masks.rotation)]],
        ),
      );
      const outer = rings[0];
      if (!outer?.[0]) continue;
      const inside = (ring: Pair[]) => !!ring[0] && strictlyInside(area, ring[0]);
      const holes = rings.slice(1);
      let contact = touches(outer) || inside(outer);
      const over =
        strictlyInside(outer, probe) && !holes.some((hole) => strictlyInside(hole, probe));
      for (const [index, hole] of holes.entries()) {
        const cross = touches(hole);
        contact ||= cross;
        if (cross || inside(hole) || strictlyInside(hole, probe))
          openings.add(`${el.id} · кольцо ${part + 1}.${index + 1}`);
      }
      if (!contact && !over) continue;
      if (
        ['slab_hole', 'shaft_review'].includes(el.element_class) ||
        el.details?.reason === 'missing_opening'
      )
        openings.add(el.id);
      else neighbors.add(el.id);
      const tops = el.details?.tops;
      if (tops && typeof tops === 'object' && !Array.isArray(tops))
        for (const [floor, value] of Object.entries(tops))
          if (typeof value === 'number') levels.add(`этаж ${floor}: ${value} мм`);
    }
  }
  return { neighbors: [...neighbors], openings: [...openings], levels: [...levels] };
};

export interface IZoneContour {
  readonly points: Pair[];
  readonly closed: boolean;
  readonly label: string;
  readonly zone: CadZoneRead | null;
}

export const zoneContours = (shapes: readonly ISnapShape[], zones: readonly CadZoneRead[]) => {
  const result: IZoneContour[] = [];
  for (const zone of zones) {
    if (zone.kind !== 'door') {
      result.push({ points: zone.points, closed: true, label: zoneTitle(zone), zone });
    }
  }
  for (const shape of shapes) {
    const points: Pair[] = shape.points.map(([x, y]) => [x, y]);
    const first = points[0];
    const last = points.at(-1);
    if (!first || !last || points.length < 3) continue;
    const repeated = first[0] === last[0] && first[1] === last[1];
    if (repeated) points.pop();
    if (points.length < 3) continue;
    result.push({
      points,
      closed: shape.closed || repeated,
      label: shape.source ?? 'Контур чертежа',
      zone: null,
    });
  }
  return result;
};

/** Открытый путь выбирается только возле настоящего ребра, не внутри воображаемого кольца. */
export const contoursAt = (items: readonly IZoneContour[], point: Pair, scale: ISnapScale) => {
  const near: IZoneContour[] = [];
  const inside: IZoneContour[] = [];
  for (const item of items) {
    const { points, closed } = item;
    const hit = points.some((a, i) => {
      const b = points[i + 1] ?? (closed ? points[0] : null);
      if (!b) return false;
      const x = (point[0] - a[0]) * scale.x;
      const y = (point[1] - a[1]) * scale.y;
      const dx = (b[0] - a[0]) * scale.x;
      const dy = (b[1] - a[1]) * scale.y;
      const t = Math.max(0, Math.min(1, (x * dx + y * dy) / (dx * dx + dy * dy)));
      return Math.hypot(x - t * dx, y - t * dy) <= SNAP_RADIUS_PX;
    });
    if (hit) near.push(item);
    else if (closed && strictlyInside(points, point)) inside.push(item);
  }
  const smallest = (a: IZoneContour, b: IZoneContour) => ringArea(a.points) - ringArea(b.points);
  return [...near.sort(smallest), ...inside.sort(smallest)];
};

/** Проверяется и новая замыкающая хорда. Не исправляем невалидные пути обрезкой координат. */
export const validContour = (points: Pair[]): boolean => {
  if (points.length < 3 || points.length > 10_000 || !(ringArea(points) > 1e-10)) return false;
  if (!points.every((p) => p.every((n) => n >= 0 && n <= 1))) return false;
  const grid = new GridIndex<number>();
  const count = points.length;
  return points.every((a, i) => {
    const b = points[(i + 1) % count];
    const c = points[(i + 2) % count];
    if (!b || !c || (a[0] === b[0] && a[1] === b[1])) return false;
    if (segmentsTouch(a, b, c, c) || segmentsTouch(b, c, a, a)) return false;
    const box = {
      minX: Math.min(a[0], b[0]),
      maxX: Math.max(a[0], b[0]),
      minY: Math.min(a[1], b[1]),
      maxY: Math.max(a[1], b[1]),
    };
    for (const j of grid.search(box)) {
      if (j === i - 1 || (j === 0 && i === count - 1)) continue;
      const start = points[j];
      const end = points[j + 1];
      if (start && end && segmentsTouch(a, b, start, end)) return false;
    }
    grid.set(i, box);
    return true;
  });
};

/** Склейка только по целому общему ребру. Никаких допусков для «почти» смежных контуров. */
export const joinContour = (zone: Pair[], part: Pair[]): Pair[] | null => {
  if (!validContour(zone) || !validContour(part)) return null;
  const starts = new Map(part.map(([x, y], i) => [`${x}:${y}`, i]));
  const sum = ringArea(zone) + ringArea(part);
  for (const [i, a] of zone.entries()) {
    const b = zone[(i + 1) % zone.length];
    const j = starts.get(`${a[0]}:${a[1]}`);
    if (!b || j === undefined) continue;
    for (const dir of [1, -1]) {
      const end = part[(j + dir + part.length) % part.length];
      if (!end || end[0] !== b[0] || end[1] !== b[1]) continue;
      const joined = zone.slice(0, i + 1);
      for (let k = 1; k < part.length - 1; k++) {
        const point = part[(j - dir * k + part.length) % part.length];
        if (point) joined.push(point);
      }
      joined.push(...zone.slice(i + 1));
      return validContour(joined) && Math.abs(ringArea(joined) - sum) < 1e-12 ? joined : null;
    }
  }
  return null;
};
