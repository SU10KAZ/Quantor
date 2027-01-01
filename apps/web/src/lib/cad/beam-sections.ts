import type {
  CadMonolithMaskElementRead as Element,
  CadMonolithSheetMasksRead as Masks,
  CadSlabFloorRead,
} from '@quantor/api-client';
import { type BeamCut, sectionLabel, taperedLabel } from './beam-cuts';
import type { Point2 } from './building3d-geometry';

type Plate = { top: number; thickness: number };
export type BeamSection = {
  width: number;
  height: number;
  continuation: boolean;
  range?: { start: number; end: number };
  previewOnly?: boolean;
  top?: number;
  cut?: string;
  step?: { width: number; height: number };
};
export type SheetEvidence = { cuts?: readonly BeamCut[]; floor?: CadSlabFloorRead };

function bounds(e: Element) {
  let left = Infinity,
    right = -Infinity,
    low = Infinity,
    high = -Infinity;
  for (const [shell] of e.polygons_pt)
    for (const [x, y] of shell ?? []) {
      if (x === undefined || y === undefined) continue;
      left = Math.min(left, x);
      right = Math.max(right, x);
      low = Math.min(low, y);
      high = Math.max(high, y);
    }
  return { left, right, low, high };
}

const positive = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n) && n > 0;
const finite = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n);

export function plateDatum(
  masks: Masks,
  floor?: CadSlabFloorRead,
  cuts: readonly BeamCut[] = [],
): Plate | undefined {
  if (masks.depth_conflict) return;
  const plates = new Map<string, Plate>();
  function add(top: unknown, thickness: unknown) {
    if (finite(top) && positive(thickness))
      plates.set([top, thickness].join('/'), { top, thickness });
  }
  if (floor) add(floor.top_mm, floor.thickness_mm);
  for (const e of masks.elements) {
    if (e.element_class === 'zone') add(e.details?.plate_top_mm, e.details?.plate_mm);
  }
  if (!plates.size) {
    const thickness = new Set(
      masks.elements.flatMap((e) =>
        e.element_class === 'beam' && Array.isArray(e.details?.slab_t_mm)
          ? e.details.slab_t_mm.filter(positive)
          : [],
      ),
    );
    if (thickness.size === 1) for (const cut of cuts) add(cut.planTop, [...thickness][0]);
  }
  return plates.size === 1 ? [...plates.values()][0] : undefined;
}

function sourceKey(e: Element) {
  const d = e.details;
  const p = d?.label_pt;
  if (!Array.isArray(p) || p.length !== 4 || !p.every(finite) || p[2]! <= p[0]! || p[3]! <= p[1]!)
    return;
  return JSON.stringify([d?.view, p, d?.label]);
}

function own(e: Element) {
  const d = e.details;
  if (d?.section_source !== 'own_label' || !positive(d.b_mm) || !positive(d.h_mm)) return;
  const range = taperedLabel(d.label);
  if (range && range.start <= d.b_mm && d.b_mm <= range.end && range.height === d.h_mm)
    return { width: d.b_mm, height: d.h_mm, range };
  const label = sectionLabel(d.label);
  if (d.label != null && (!label || label[0] !== d.b_mm || label[1] !== d.h_mm)) return;
  return { width: d.b_mm, height: d.h_mm };
}

function conflictsWithZone(beam: Element, zones: Element[]) {
  const a = bounds(beam);
  return zones.some((zone) => {
    const b = bounds(zone);
    return a.left < b.right && a.right > b.left && a.low < b.high && a.high > b.low;
  });
}

// Пары отметок в типовом разрезе могут описывать несколько этажей.
// Берём единственную пару нужной высоты, охватывающую именно нашу плиту.
function placed(cut: BeamCut, part: BeamSection, plate: Plate) {
  const { levels } = cut;
  if (!levels.size && cut.atSlab && part.height >= plate.thickness) return plate.top;
  if (!levels.has(plate.top) || !levels.has(plate.top - plate.thickness)) return;
  const pairs = [...levels].filter(
    (top) =>
      top >= plate.top &&
      top - part.height <= plate.top - plate.thickness &&
      levels.has(top - part.height),
  );
  if (pairs.length === 1) return pairs[0];
  if (
    !pairs.length &&
    levels.size === 2 &&
    cut.split?.includes(plate.thickness) &&
    cut.split[0] + cut.split[1] === part.height
  )
    return plate.top;
}

// Ступень у наружной левой грани. Нужны привязка секущей к маске,
// совпадение обеих ширин в сумме и все четыре отметки. Не продлеваем
// выступ за пределы участка между маркой разреза и собственной подписью.
function edgeStep(
  cut: BeamCut,
  part: BeamSection,
  plate: Plate,
  beam: Element,
  family: Element[],
  edge: number,
) {
  const s = cut.step;
  if (
    !s ||
    s.outer + s.inner !== part.width ||
    !cut.levels.has(plate.top - part.height) ||
    !cut.levels.has(plate.top) ||
    !cut.levels.has(plate.top - plate.thickness)
  )
    return;
  const raised = [...cut.levels].filter((z) => z > plate.top);
  if (raised.length !== 1) return;
  const a = bounds(beam);
  if (Math.abs(a.left - edge) > 0.25 || a.high - a.low < a.right - a.left) return;
  const hits = family.filter((e) => {
    const b = bounds(e);
    return (
      s.left < b.left &&
      s.right > b.right &&
      s.y > b.low &&
      s.y < b.high &&
      Math.abs(b.left - a.left) < 0.25 &&
      Math.abs(b.right - a.right) < 0.25
    );
  });
  if (hits.length !== 1) return;
  if (hits[0] !== beam && part.continuation) return { cut: cut.number };
  return { cut: cut.number, step: { width: s.outer, height: raised[0]! - plate.top } };
}

export function beamSections(
  masks: Masks,
  beams: Element[],
  plate: Plate | undefined,
  cuts: readonly BeamCut[],
) {
  const result = new Map<string, BeamSection>();
  const groups = new Map<string, Element[]>();
  for (const beam of beams) {
    const key = sourceKey(beam);
    if (key) groups.set(key, [...(groups.get(key) ?? []), beam]);
  }
  const zones = masks.elements.filter((e) => e.element_class === 'zone');
  const slabs = masks.elements.filter((e) => e.element_class === 'slab');
  const edge = slabs.length === 1 ? bounds(slabs[0]!).left : Infinity;
  for (const beam of beams) {
    const family = groups.get(sourceKey(beam) ?? '') ?? [beam];
    const owners = family.filter(own);
    const d = beam.details;
    const direct = own(beam);
    const parent = owners.length === 1 ? owners[0] : undefined;
    const size = direct ?? (parent && own(parent));
    if (!size) continue;
    if (
      !direct &&
      (d?.reason !== 'no_own_label' ||
        d.section_source != null ||
        d.h_mm != null ||
        d.b_mm !== size.width ||
        d.h_candidate_mm !== size.height)
    )
      continue;
    const part: BeamSection = { ...size, continuation: !direct };
    result.set(beam.id, part);
    if (!plate || conflictsWithZone(beam, zones)) continue;
    const thickness = parent?.details?.slab_t_mm;
    if (Array.isArray(thickness) && thickness.some((t) => t !== plate.thickness)) continue;
    const matches = cuts.filter(
      (c) =>
        c.section?.[0] === (part.range?.start ?? size.width) &&
        c.widthEnd === part.range?.end &&
        c.section[1] === size.height,
    );
    if (
      matches.length === 1 ||
      (matches.length > 1 && matches.every((c) => c.atSlab && !c.levels.size))
    ) {
      const cut = matches[0]!;
      const top = placed(cut, part, plate);
      if (top !== undefined)
        Object.assign(part, { top, cut: matches.length === 1 ? cut.number : undefined });
    } else if (!matches.length && !masks.rotation && owners.length === 1) {
      const steps = cuts.flatMap((c) => {
        const step = edgeStep(c, part, plate, beam, family, edge);
        return step ? [step] : [];
      });
      if (steps.length === 1) Object.assign(part, { top: plate.top }, steps[0]);
    }
  }
  return result;
}

/** Исправляем только округление поперечного размера у прямого участка.
 * Дуги, длины и подрезки у опор сохраняют форму исходной маски. */
export function nominalShell(shell: Point2[], widthMm: number) {
  const x = shell.map((p) => p[0]),
    y = shell.map((p) => p[1]);
  const dx = Math.max(...x) - Math.min(...x),
    dy = Math.max(...y) - Math.min(...y);
  const w = Math.min(dx, dy);
  if (!w || Math.abs(w - widthMm / 1000) > 0.005) return shell;
  const axis = dx < dy ? x : y;
  const center = (Math.max(...axis) + Math.min(...axis)) / 2;
  const adjust = (n: number) => center + ((n - center) * widthMm) / (w * 1000);
  return shell.map(([a, b]): Point2 => (dx < dy ? [adjust(a), b] : [a, adjust(b)]));
}

export function ledgeShell(shell: Point2[], widthMm: number) {
  const limit = Math.min(...shell.map((p) => p[0])) + widthMm / 1000;
  const result: Point2[] = [];
  let a = shell.at(-1)!;
  for (const b of shell) {
    if (a[0] < limit !== b[0] < limit)
      result.push([limit, a[1] + ((b[1] - a[1]) * (limit - a[0])) / (b[0] - a[0])]);
    if (b[0] < limit) result.push(b);
    a = b;
  }
  return result;
}

// Предпросмотр пролёта без собственной маски. Оба конца должны замыкаться
// на уже привязанных поперечных балках, край плиты прямой и непрерывный.
// Локальный id никогда не попадает в очередь вопросов и в сохранённые решения.
export function spanPreviews(
  masks: Masks,
  beams: Element[],
  sections: Map<string, BeamSection>,
  plate: Plate,
  cuts: readonly BeamCut[],
  mmPerPt: number,
) {
  const slabs = masks.elements.filter((e) => e.element_class === 'slab');
  const slab = slabs[0];
  const shell = slab?.polygons_pt[0]?.[0];
  if (masks.rotation || slabs.length !== 1 || slab?.polygons_pt.length !== 1 || !shell) return [];
  const support = masks.elements
    .filter(
      (e) => ['vertical', 'column', 'wall'].includes(e.element_class) && !e.details?.outside_grid,
    )
    .map(bounds);
  const known = beams.map((e) => ({ ...bounds(e), section: sections.get(e.id) }));
  const result: { id: string; rings: Point2[][] }[] = [];
  for (const cut of cuts) {
    const c = cut.crossing;
    if (
      !c ||
      !cut.section ||
      cut.widthEnd ||
      cuts.some((other) => other !== cut && other.number === cut.number)
    )
      continue;
    const [width, height] = cut.section;
    const part: BeamSection = {
      width,
      height,
      continuation: false,
      previewOnly: true,
      cut: cut.number,
    };
    const top = placed(cut, part, plate);
    if (top === undefined || top <= plate.top) continue;
    const w = width / mmPerPt;
    const edges = shell
      .flatMap(([x, y], i) => {
        const [u, v] = shell[(i + 1) % shell.length]!;
        if (
          x === undefined ||
          y === undefined ||
          u === undefined ||
          v === undefined ||
          y !== v ||
          x === u ||
          y <= c.from ||
          y + w >= c.to
        )
          return [];
        return [{ left: Math.min(x, u), right: Math.max(x, u), y }];
      })
      .sort((a, b) => a.left - b.left);
    const candidates = edges.filter((e) => e.left < c.x && c.x < e.right);
    if (candidates.length !== 1) continue;
    const { y } = candidates[0]!;
    if (c.label.y >= y || y - c.label.y > 35) continue;
    const line = edges.filter((e) => e.y === y);
    const start = line[0]!.left,
      end = line.at(-1)!.right;
    if (
      line.some((e, i) => i > 0 && line[i - 1]!.right !== e.left) ||
      c.label.x < start ||
      c.label.x > end
    )
      continue;
    const left = known.filter(
      (e) =>
        Math.abs(e.left - start) < 0.2 &&
        Math.abs(e.low - y) < 0.2 &&
        e.section?.step &&
        e.section.top !== undefined &&
        e.section.top + e.section.step.height === top,
    );
    const right = known.filter(
      (e) =>
        Math.abs(e.left - end) < 0.2 &&
        Math.abs(e.high - y - w) < 0.2 &&
        e.section?.top === top &&
        e.section.height === height &&
        e.section.width === width,
    );
    if (left.length !== 1 || right.length !== 1) continue;
    const from = left[0]!.right,
      to = right[0]!.left;
    if (
      from >= c.x ||
      to <= c.x ||
      known.some((e) => e.left < to - 0.2 && e.right > from + 0.2 && e.high > y && e.low < y + w)
    )
      continue;
    const posts = support
      .filter((e) => e.left > from && e.right < to && e.low <= y + 0.2 && e.high >= y + w)
      .sort((a, b) => a.left - b.left);
    if (!posts.length || posts.some((e, i) => i > 0 && posts[i - 1]!.right >= e.left)) continue;
    const id = 'pdf-cut-' + cut.number;
    if (masks.elements.some((e) => e.id === id) || sections.has(id)) continue;
    const rings = posts
      .concat([{ left: to, right: to, low: y, high: y + w }])
      .map(({ left: b }, i) => {
        const a = i ? posts[i - 1]!.right : from;
        return [
          [a, -y],
          [b, -y],
          [b, -y - w],
          [a, -y - w],
        ] as Point2[];
      });
    if (!rings.some((r) => r[0]![0] < c.x && c.x < r[1]![0])) continue;
    sections.set(id, { ...part, top });
    for (const ring of rings) result.push({ id, rings: [ring] });
  }
  return result;
}
