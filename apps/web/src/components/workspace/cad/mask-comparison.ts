import type { CadMonolithMaskElementRead } from '@quantor/api-client';

import {
  createMonolithPainter,
  createPlanPainter,
  type IMonolithPaintData,
  type INormalizedPolygon,
  normalizeMonolithPoint,
} from '@/lib/cad/monolith-painter';
import { composePainters } from '@/lib/cad/remarks-painter';
import type { FrameMode } from './frame-proposal';

export const ORIGINAL_STROKE = '#1d4ed8';
export const PREVIEW_STROKE = '#c2410c';
const HIGHLIGHT_STYLE = { fill: 'rgba(37, 99, 235, 0.45)', stroke: ORIGINAL_STROKE };

export interface ReviewPaintData extends IMonolithPaintData {
  /** Ссылка на выбранный элемент той же публикации, только на время примерки. */
  readonly original?: CadMonolithMaskElementRead;
  /** Выбран щелчком по плану или в 3D: обводится поверх, остальные маски остаются. */
  readonly highlight?: CadMonolithMaskElementRead;
  readonly frameTrial?: {
    original: CadMonolithMaskElementRead;
    candidate: CadMonolithMaskElementRead;
    mode: FrameMode;
  };
}

export function createReviewPainter(data: ReviewPaintData, options: { clear: boolean }) {
  const { masks, frameTrial, highlight } = data;
  const original = frameTrial?.original ?? data.original;
  const candidate = frameTrial?.candidate ?? masks.elements[0];
  const [width = 0, height = 0] = masks.page_size_pt;
  if (!highlight && (!original || !candidate || candidate.id !== original.id)) {
    return createMonolithPainter(data, options);
  }

  if (width <= 0 || height <= 0) return createMonolithPainter(data, options);
  // Оба контура в одной системе координат. Общая рамка отсечения включает и вылеты за маску.
  const bounds: [number, number, number, number] = [Infinity, Infinity, -Infinity, -Infinity];
  const prepare = (element: CadMonolithMaskElementRead): INormalizedPolygon[] =>
    element.polygons_pt.map((polygon) => ({
      bounds,
      rings: polygon
        .map((ring) => {
          const points: number[] = [];
          for (const [x, y] of ring) {
            if (x === undefined || y === undefined || !Number.isFinite(x) || !Number.isFinite(y))
              continue;
            const [u, v] = normalizeMonolithPoint(x, y, width, height, masks.rotation);
            bounds[0] = Math.min(bounds[0], u);
            bounds[1] = Math.min(bounds[1], v);
            bounds[2] = Math.max(bounds[2], u);
            bounds[3] = Math.max(bounds[3], v);
            points.push(u, v);
          }
          return points;
        })
        .filter((ring) => ring.length >= 6),
    }));
  if (highlight) {
    const base = createMonolithPainter(data, options);
    const mark = createPlanPainter([{ style: HIGHLIGHT_STYLE, polygons: prepare(highlight) }], {
      clear: false,
    });
    return composePainters(base, mark) ?? base;
  }
  if (!original || !candidate) return createMonolithPainter(data, options);
  const before = prepare(original);
  const after = prepare(candidate);
  if (frameTrial && frameTrial.mode !== 'overlay') {
    const first = frameTrial.mode === 'before';
    return createPlanPainter(
      [
        {
          style: { stroke: first ? ORIGINAL_STROKE : PREVIEW_STROKE, fill: 'transparent' },
          polygons: first ? before : after,
        },
      ],
      options,
    );
  }
  // Заливка evenodd выделяет промежуток между линиями. Совпадающие границы
  // видны как чередование цветов: поверх сплошной линии рисуем пунктир.
  const comparison = createPlanPainter(
    [
      {
        style: { fill: 'rgba(245, 158, 11, 0.32)', stroke: 'transparent' },
        polygons: [{ bounds, rings: [...before, ...after].flatMap((polygon) => polygon.rings) }],
      },
      { style: { stroke: PREVIEW_STROKE, fill: 'transparent' }, polygons: after },
      { style: { stroke: ORIGINAL_STROKE, fill: 'transparent' }, polygons: before, dashed: true },
    ],
    options,
  );
  if (frameTrial || !data.visibleLayers.depth_label || !masks.depth_groups?.length)
    return comparison;
  const labels = createMonolithPainter(
    { ...data, masks: { ...masks, elements: [] } },
    { clear: false },
  );
  return composePainters(comparison, labels) ?? comparison;
}
