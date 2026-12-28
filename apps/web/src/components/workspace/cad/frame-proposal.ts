import type {
  CadFrameReviewRead,
  CadMonolithFrameRead,
  CadMonolithSheetMasksRead,
} from '@quantor/api-client';
import { z } from 'zod';

import { normalizeMonolithPoint } from '@/lib/cad/monolith-painter';
import { validContour } from '@/lib/cad/zone-contours';
import { segmentsTouch, strictlyInside } from '@/lib/cad/zone-split';
import type { NormalizedRect } from '@/lib/viewer/coordinates';
import { validHoleTrial } from './frame-hole';

// Файл и ответ сервера проверяем независимо от указанного в пакете результата проверки.
const point = z.tuple([z.number(), z.number()]);
const polygon = z
  .array(z.array(point).min(4).max(2049))
  .min(1)
  .max(64)
  .refine((rings) => rings.reduce((sum, r) => sum + r.length, 0) <= 2049);
const common = {
  check: z.literal('geometry-verified'),
  source: z.string().trim().min(1).max(140),
  pdf: z.string().regex(/^[0-9a-f]{64}$/),
  publication: z.string().min(1),
  revision: z.string().min(1),
  updatedAt: z.string().min(1).max(64),
  page: z.int().positive(),
  size: point,
  rotation: z.number(),
  index: z.int().nonnegative(),
  frame: z.tuple([z.number(), z.number(), z.number(), z.number()]),
  maskId: z.string().min(1),
  original: polygon,
  variant: polygon,
};
const proposal = z.discriminatedUnion('schema', [
  z.strictObject({ ...common, schema: z.literal('review.geometry.v1'), kind: z.string().min(1) }),
  z.strictObject({
    ...common,
    schema: z.literal('review.hole.v1'),
    kind: z.literal('slab_hole'),
    comment: z.string().min(1).max(1000),
    // Диагностика из файла может только добавить предупреждение.
    risks: z
      .array(z.enum(['material', 'ink', 'seam']))
      .max(3)
      .optional(),
    owner: z.strictObject({ id: z.string().min(1), ring: z.int().positive(), original: polygon }),
  }),
]);
const item = z.object({
  review_only: z.literal(true),
  accepted: z.literal(false),
  proposal,
});
const pack = z.array(item).min(1).max(64);
// В старых файлах допустимы дополнительные поля диагностики; сервер отдаёт только вариант.
const serverPack = z.array(item.strict()).max(64);

/** Пакет с сервера относится к одному листу. Без вариантов допустимы только удержания. */
export function reviewEntries(
  result: CadFrameReviewRead,
  masks: CadMonolithSheetMasksRead,
  frames: readonly CadMonolithFrameRead[],
  pdf: string,
  publication: string,
  updated: string,
) {
  if (
    result.status !== 'ready' ||
    !Array.isArray(result.entries) ||
    !Array.isArray(result.holds) ||
    frames.length > 64 ||
    result.entries.length + result.holds.length !== frames.length
  )
    return null;
  const parsed = serverPack.safeParse(result.entries);
  if (!parsed.success) return null;
  const entries = parsed.data.map((e) => e.proposal);
  const seen = new Set<number>();
  for (const q of entries) {
    const frame = frames[q.index];
    if (
      !frame ||
      seen.has(q.index) ||
      frame.edge_ids?.length ||
      q.page !== masks.page_index ||
      q.revision !== masks.revision_id ||
      q.pdf !== pdf ||
      !same(q.size, masks.page_size_pt) ||
      q.rotation !== masks.rotation ||
      q.publication !== publication ||
      utc(q.updatedAt) !== utc(updated) ||
      frame.resolved ||
      frame.snapshot_id !== publication ||
      !same(q.frame, frame.bbox_norm) ||
      (q.schema === 'review.hole.v1'
        ? !q.risks || q.risks.includes('material')
        : q.kind !== 'slab' && q.kind !== 'foundation')
    )
      return null;
    seen.add(q.index);
  }
  for (const hold of result.holds) {
    if (
      !hold ||
      !Number.isInteger(hold.index) ||
      !frames[hold.index] ||
      seen.has(hold.index) ||
      typeof hold.reason !== 'string' ||
      !/^[a-z][a-z0-9_]{0,63}$/.test(hold.reason)
    )
      return null;
    seen.add(hold.index);
  }
  return entries;
}
type Point = z.infer<typeof point>;
type Proposal = z.infer<typeof proposal>;
export type FrameMode = 'before' | 'after' | 'overlay';
export const invalidFile = 'Не удалось прочитать варианты. Нужен файл сверки JSON до 1 МиБ.';
export async function readProposals(file: File): Promise<Proposal[] | null> {
  if (!file.size || file.size > 1024 * 1024) return null;
  try {
    const raw: unknown = JSON.parse(await file.text());
    if (!Array.isArray(raw) || raw.length > 64) return null;
    return pack.parse(raw).map((entry) => entry.proposal);
  } catch {
    return null;
  }
}

const same = (a: readonly number[], b: readonly number[]) =>
  a.length === b.length && a.every((v, i) => v === b[i]);

const utc = (v: string) =>
  v
    .replace(/\+00:00$/, 'Z')
    .replace(/(\.\d*?[1-9])0+Z$/, '$1Z')
    .replace(/\.0+Z$/, 'Z');

function onSegment([x, y]: Point, [a, b]: Point, [c, d]: Point) {
  const dx = c - a,
    dy = d - b;
  if (dx === 0 && dy === 0) return Math.hypot(x - a, y - b) < 1e-10;
  const t = Math.max(0, Math.min(1, ((x - a) * dx + (y - b) * dy) / (dx * dx + dy * dy)));
  return Math.hypot(x - a - t * dx, y - b - t * dy) < 1e-10;
}

/** Одна врезка во внешнее кольцо. Концы на прежних рёбрах, вся замена в рамке. */
function localChange(a: Point[], b: Point[], rect: NormalizedRect) {
  const start = b.findIndex((p, i) => !a[i] || !same(p, a[i]));
  if (start < 1) return false;
  let endA = a.length,
    endB = b.length;
  while (endA > start && endB > start && same(a[endA - 1]!, b[endB - 1]!)) {
    endA--;
    endB--;
  }
  if (endA === a.length || endB - start < 3) return false;
  // Координаты вставки PDF в MuPDF проходят через float32.
  const eps = 1e-7;
  const [x, y, r, s] = rect;
  const inside = ([u, v]: Point) => u >= x - eps && u <= r + eps && v >= y - eps && v <= s + eps;
  if (
    !a.slice(start, endA).every(inside) ||
    !b.slice(start, endB).every(inside) ||
    !onSegment(b[start]!, a[start - 1]!, a[start]!) ||
    !onSegment(b[endB - 1]!, a[endA - 1]!, a[endA]!)
  )
    return false;
  const old = [b[start]!, ...a.slice(start, endA), b[endB - 1]!];
  // Разбиение того же отрезка дополнительными вершинами не является предложением.
  return b
    .slice(start + 1, endB - 1)
    .some(
      (p) =>
        p[0] > x &&
        p[0] < r &&
        p[1] > y &&
        p[1] < s &&
        old.every((v, i) => i === 0 || !onSegment(p, old[i - 1]!, v)),
    );
}

function validChange(q: Proposal, masks: CadMonolithSheetMasksRead, frame: CadMonolithFrameRead) {
  const [w, h] = q.size;
  if (
    w <= 0 ||
    h <= 0 ||
    ![0, 90, 180, 270].includes(q.rotation) ||
    JSON.stringify(q.original.slice(1)) !== JSON.stringify(q.variant.slice(1))
  )
    return false;
  const normalize = (ring: Point[]) =>
    ring.map(([x, y]): Point => [...normalizeMonolithPoint(x, y, w, h, q.rotation)]);
  const a = normalize(q.original[0]!);
  const b = normalize(q.variant[0]!);
  if (
    !same(q.original[0]![0]!, q.original[0]!.at(-1)!) ||
    !same(q.variant[0]![0]!, q.variant[0]!.at(-1)!) ||
    !validContour(a.slice(0, -1)) ||
    !validContour(b.slice(0, -1))
  )
    return false;
  if (q.schema === 'review.hole.v1')
    return (
      q.comment === frame.comment &&
      !frame.edge_ids?.length &&
      q.original.length === 1 &&
      validHoleTrial(masks, q, a.slice(0, -1), b.slice(0, -1))
    );
  if (q.kind === 'slab_hole' || !localChange(a, b, q.frame)) return false;
  return q.original.slice(1).every((ring) => {
    const hole = normalize(ring);
    return (
      same(hole[0]!, hole.at(-1)!) &&
      validContour(hole.slice(0, -1)) &&
      strictlyInside(b.slice(0, -1), hole[0]!) &&
      hole.every(
        (p, i) => !i || b.every((v, j) => !j || !segmentsTouch(hole[i - 1]!, p, b[j - 1]!, v)),
      )
    );
  });
}

export function frameProposal(
  entries: Proposal[] | null | undefined,
  masks: CadMonolithSheetMasksRead,
  frame: CadMonolithFrameRead,
  index: number,
  pdf: string,
  publication: string,
  updated: string,
) {
  const stale = 'Публикация или лист изменились. Нужен новый вариант.';
  if (!frame.snapshot_id || frame.snapshot_id !== publication || frame.resolved)
    return { message: stale };
  if (entries === null) return { message: invalidFile };
  const missing = 'Нет предложения для этой рамки.';
  if (!entries) return { message: missing };
  if (entries.some((q) => q.pdf !== pdf || q.revision !== masks.revision_id))
    return { message: 'Файл относится к другому PDF или другой его версии.' };
  if (entries.some((q) => q.publication !== publication)) return { message: stale };
  const matches = entries.filter((q) => q.page === masks.page_index && q.index === index);
  const q = matches[0];
  if (!q) return { message: missing };
  if (utc(q.updatedAt) !== utc(updated)) return { message: stale };
  const elements = masks.elements.filter((e) => e.id === q.maskId);
  const original = elements[0];
  if (
    matches.length !== 1 ||
    (q.schema === 'review.hole.v1' &&
      entries.some((other) => other !== q && other.page === q.page && other.maskId === q.maskId)) ||
    !same(q.frame, frame.bbox_norm) ||
    q.rotation !== masks.rotation ||
    !same(q.size, masks.page_size_pt) ||
    elements.length !== 1 ||
    !original ||
    original.element_class !== q.kind ||
    original.polygons_pt.length !== 1 ||
    JSON.stringify(original.polygons_pt[0]) !== JSON.stringify(q.original) ||
    !validChange(q, masks, frame)
  )
    return { message: 'Проверьте рамку, исходный контур и границы изменения.' };
  return {
    original,
    risks: q.schema === 'review.hole.v1' ? q.risks : undefined,
    candidate: { id: original.id, element_class: original.element_class, polygons_pt: [q.variant] },
  };
}
