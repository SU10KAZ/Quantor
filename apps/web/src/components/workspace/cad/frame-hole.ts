import type { CadMonolithSheetMasksRead } from '@quantor/api-client';
import { normalizeMonolithPoint } from '@/lib/cad/monolith-painter';
import { validContour } from '@/lib/cad/zone-contours';
import { ringArea, segmentsTouch, strictlyInside } from '@/lib/cad/zone-split';
import type { NormalizedRect } from '@/lib/viewer/coordinates';

type Point = [number, number];
interface HoleTrial {
  maskId: string;
  frame: NormalizedRect;
  owner: { id: string; ring: number; original: Point[][] };
  original: Point[][];
  variant: Point[][];
}
const contextClasses = new Set(['slab', 'slab_hole', 'stair_review', 'shaft_review']);

// В маске плиты и у отдельного выреза могут отличаться начало обхода и направление.
function sameRing(a: Point[], b: Point[]) {
  if (a.length !== b.length) return false;
  const at = b.findIndex(([x, y]) => a[0]![0] === x && a[0]![1] === y);
  return (
    at >= 0 &&
    [1, -1].some((step) =>
      a.every(([x, y], i) => {
        const p = b[(at + step * i + b.length) % b.length]!;
        return p[0] === x && p[1] === y;
      }),
    )
  );
}

// Отсечение исходного контура четырьмя полуплоскостями прямоугольника.
// Для вогнутого контура встречные отрезки вдоль границы взаимно сокращаются в площади.
function overlaps(original: Point[], trial: Point[]) {
  if (trial.length !== 4) return false;
  let clipped = original;
  for (const axis of [0, 1] as const) {
    const values = new Set(trial.map((p) => p[axis]));
    if (values.size !== 2) return false;
    for (const direction of [1, -1]) {
      const bound = direction === 1 ? Math.min(...values) : Math.max(...values);
      const inside = (p: Point) => direction * (p[axis] - bound) >= 0;
      const result: Point[] = [];
      for (const [i, p] of clipped.entries()) {
        const prev = clipped[i ? i - 1 : clipped.length - 1]!;
        if (inside(prev) !== inside(p)) {
          const t = (bound - prev[axis]) / (p[axis] - prev[axis]);
          result.push([prev[0] + t * (p[0] - prev[0]), prev[1] + t * (p[1] - prev[1])]);
        }
        if (inside(p)) result.push(p);
      }
      clipped = result;
    }
  }
  const intersection = ringArea(clipped);
  const a = ringArea(original),
    b = ringArea(trial);
  return 5 * intersection >= 4 * Math.max(a, b) && a + b - 2 * intersection > 1e-12 * (a + b);
}

/** Вся рамка лежит внутри одной плиты и изолирует единственный вырез.
 * Файл не может задать новую геометрию плиты. Рисуем только отдельный контур. */
export function validHoleTrial(
  masks: CadMonolithSheetMasksRead,
  q: HoleTrial,
  original: Point[],
  trial: Point[],
) {
  const {
    maskId: id,
    owner,
    frame: [l, t, r, b],
  } = q;
  const corners: Point[] = [
    [l, t],
    [r, t],
    [r, b],
    [l, b],
  ];
  const inside = ([x, y]: Point) => l < x && x < r && t < y && y < b;
  // Считаем перекрытие до поворота и нормализации, иначе при ровно 80%
  // округление долей страницы меняет решение в зависимости от поворота.
  const source = q.original[0]!.slice(0, -1);
  if (
    !original.every(inside) ||
    !trial.every(inside) ||
    !overlaps(source, q.variant[0]!.slice(0, -1))
  )
    return false;
  const owners = masks.elements.filter((e) => e.id === owner.id);
  const slab = owners[0];
  const opening = owner.original[owner.ring];
  if (
    owners.length !== 1 ||
    slab?.element_class !== 'slab' ||
    slab.polygons_pt.length !== 1 ||
    JSON.stringify(slab.polygons_pt[0]) !== JSON.stringify(owner.original) ||
    !opening ||
    !sameRing(source, opening.slice(0, -1))
  )
    return false;
  const hole = masks.elements.find((e) => e.id === id);
  if (!hole || hole.details?.roi !== slab.details?.roi || hole.details?.view !== slab.details?.view)
    return false;
  const regions = masks.plan_regions_norm;
  if (regions?.length) {
    const roi = slab.details?.roi;
    if (typeof roi !== 'number' || !Number.isSafeInteger(roi) || roi < 1) return false;
    const region = regions[roi - 1];
    if (!region || slab.details?.view !== `${masks.page_index}.${roi}`) return false;
    if (!(region[0]! < l && region[1]! < t && r < region[2]! && b < region[3]!)) return false;
    if (
      regions.some(([x, y, u, v], i) => i !== roi - 1 && x! <= r && y! <= b && u! >= l && v! >= t)
    )
      return false;
  }
  const [w, h] = masks.page_size_pt;
  for (const e of masks.elements) {
    if (e.id === id || !contextClasses.has(e.element_class)) continue;
    if (!e.polygons_pt.length) return false;
    for (const poly of e.polygons_pt) {
      if (!poly.length) return false;
      for (const [index, raw] of poly.entries()) {
        if (
          raw.length < 4 ||
          raw.some((p) => p.length !== 2) ||
          raw[0]![0] !== raw.at(-1)![0] ||
          raw[0]![1] !== raw.at(-1)![1]
        )
          return false;
        if (e === slab && index === owner.ring) continue;
        const ring = raw
          .slice(0, -1)
          .map(([x, y]): Point => [...normalizeMonolithPoint(x!, y!, w!, h!, masks.rotation)]);
        // Удалённые контуры не требуют проверки всех рёбер на пересечение.
        if (
          !(e === slab && index === 0) &&
          (ring.every(([x]) => x < l) ||
            ring.every(([x]) => x > r) ||
            ring.every(([, y]) => y < t) ||
            ring.every(([, y]) => y > b))
        )
          continue;
        if (!validContour(ring)) return false;
        if (
          ring.some(
            (p, i) =>
              inside(p) ||
              corners.some((c, j) =>
                segmentsTouch(p, ring[(i + 1) % ring.length]!, c, corners[(j + 1) % 4]!),
              ),
          )
        )
          return false;
        if (strictlyInside(ring, corners[0]!) !== (e === slab && index === 0)) return false;
      }
    }
  }
  return true;
}
