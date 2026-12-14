import type { CadMonolithMaskElementRead, CadMonolithSheetMasksRead } from '@quantor/api-client';

import { normalizeMonolithPoint } from './monolith-painter';

export interface MaskLink {
  view: string;
  index: number;
  kind: 'vertical' | 'review';
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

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
