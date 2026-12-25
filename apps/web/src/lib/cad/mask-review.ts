import type { CadMonolithMaskElementRead, CadMonolithSheetMasksRead } from '@quantor/api-client';

import { normalizeMonolithPoint, viewGrids } from './monolith-painter';
import { validContour } from './zone-contours';

export interface MaskLink {
  view: string;
  index: number;
  kind: 'vertical' | 'review';
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

/** Только полное кольцо из однозначных исходных отрезков текущего листа. */
export function sourceContour(masks: CadMonolithSheetMasksRead, id: string) {
  const matches = masks.elements.filter((item) => item.id === id);
  const [element] = matches;
  // Одно кольцо не может заменить составную маску или скрыть её вырезы.
  if (
    matches.length !== 1 ||
    !element ||
    element.polygons_pt.length !== 1 ||
    element.polygons_pt[0]?.length !== 1 ||
    !maskRect(masks, element)
  )
    return null;
  const proof = element.details?.primitive_review;
  const [w, h] = masks.page_size_pt;
  if (
    !w ||
    !h ||
    w <= 0 ||
    h <= 0 ||
    ![0, 90, 180, 270].includes(masks.rotation) ||
    !isRecord(proof) ||
    proof.schema !== 'cad_monolith.primitive_review.v1' ||
    proof.edge_match !== true ||
    proof.ambiguous !== 0 ||
    !Array.isArray(proof.source_ring_pt) ||
    !Array.isArray(proof.edges) ||
    proof.source_ring_pt.length !== proof.edges.length ||
    proof.edges.length > 64 ||
    proof.edge_count !== proof.edges.length
  )
    return null;
  const ring: [number, number][] = [];
  const points: [number, number][] = [];
  const ids: string[] = [];
  for (const [i, pt] of proof.source_ring_pt.entries()) {
    const edge: unknown = proof.edges[i];
    if (
      !Array.isArray(pt) ||
      pt.length !== 2 ||
      typeof pt[0] !== 'number' ||
      typeof pt[1] !== 'number' ||
      !Number.isFinite(pt[0]) ||
      !Number.isFinite(pt[1]) ||
      !isRecord(edge) ||
      edge.side !== i ||
      typeof edge.primitive !== 'string' ||
      !/^\d+:\d+:\d+:\d+$/.test(edge.primitive) ||
      !edge.primitive.startsWith(`${masks.page_index}:`)
    )
      return null;
    ids.push(edge.primitive);
    ring.push([pt[0], pt[1]]);
    points.push([...normalizeMonolithPoint(pt[0], pt[1], w, h, masks.rotation)]);
  }
  if (!validContour(points) || new Set(ids).size !== ids.length) return null;
  const grids = viewGrids(masks).filter((g) => g.roi === element.details?.roi);
  const k = grids.length
    ? grids.length === 1
      ? grids[0]?.mm_per_pt
      : null
    : masks.scale_confirmed
      ? masks.mm_per_pt
      : null;
  return {
    ring,
    ids,
    snap: {
      closed: true,
      points,
      source: `PDF · ${id}`,
      edgeLabels: ids.map((key) => `PDF ${key} · ${id}`),
      mm: k && k > 0 ? { x: w * k, y: h * k } : undefined,
    },
  };
}

function link(view: unknown, index: unknown, kind: MaskLink['kind']): MaskLink | null {
  if (typeof view !== 'string' || !/^[1-9]\d*\.[1-9]\d*$/.test(view)) return null;
  if (typeof index !== 'number' || !Number.isSafeInteger(index) || index < 0) return null;
  return { view, index, kind };
}

export function maskLinks(element: CadMonolithMaskElementRead) {
  const d = element.details;
  const related: { target: MaskLink; label: string }[] = [];
  if (element.element_class === 'review' && Array.isArray(d?.peers)) {
    for (const pair of d.peers) {
      if (!Array.isArray(pair)) continue;
      const target = link(pair[0], pair[1], 'review');
      if (!target || (target.view === d.view && target.index === d.index)) continue;
      related.push({ target, label: `Вид ${target.view} · фрагмент ${target.index + 1}` });
    }
  }
  if (Array.isArray(d?.heights)) {
    for (const h of d.heights) {
      if (!isRecord(h)) continue;
      const target = link(h.lower, h.lower_index, 'vertical');
      if (!target) continue;
      const gap =
        h.status === 'local_candidate' && typeof h.clear === 'number'
          ? ` · зазор ≈ ${h.clear} мм`
          : '';
      related.push({ target, label: `Нижний вид ${target.view}${gap}` });
    }
  }
  return related;
}

// Индекс в диагностике локален для вида, а нумерация id — для листа.
export function resolveMaskLink(elements: CadMonolithMaskElementRead[], target: MaskLink) {
  const matches = elements.filter(
    (el) =>
      el.details?.view === target.view &&
      el.details.index === target.index &&
      (target.kind === 'review'
        ? el.element_class === 'review'
        : isRecord(el.details.classification)),
  );
  return matches.length === 1 ? matches[0] : undefined;
}

export function maskRect(masks: CadMonolithSheetMasksRead, element: CadMonolithMaskElementRead) {
  const [w, h] = masks.page_size_pt;
  if (!w || !h || w <= 0 || h <= 0) return null;
  let left = Infinity;
  let right = -Infinity;
  let top = Infinity;
  let bottom = -Infinity;
  for (const polygon of element.polygons_pt) {
    for (const [x, y] of polygon[0] ?? []) {
      if (x === undefined || y === undefined) continue;
      const [u, v] = normalizeMonolithPoint(x, y, w, h, masks.rotation);
      left = Math.min(left, u);
      top = Math.min(top, v);
      right = Math.max(right, u);
      bottom = Math.max(bottom, v);
    }
  }
  if (!(left < right && top < bottom)) return null;
  const padX = Math.max((right - left) * 0.25, 16 / w);
  const padY = Math.max((bottom - top) * 0.25, 16 / h);
  return {
    x: left - padX,
    y: top - padY,
    width: right - left + 2 * padX,
    height: bottom - top + 2 * padY,
  };
}

export const hasLocalGap = (element: CadMonolithMaskElementRead) =>
  Array.isArray(element.details?.heights) &&
  element.details.heights.some((h: unknown) => isRecord(h) && h.status === 'local_candidate');
