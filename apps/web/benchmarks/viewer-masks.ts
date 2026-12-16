import { createMonolithPainter, DEFAULT_MONOLITH_VISIBLE_LAYERS } from '@/lib/cad/monolith-painter';
import { withMaskReview } from '@/lib/viewer/mask-review';

/** Независимая пиксельная проверка поворота, внутреннего кольца и повторного Path2D. */
export const checkMasks = () => {
  const ratio = window.devicePixelRatio;
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 256 * ratio;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error('Canvas2D');
  const failures = [];
  let checks = 0;
  let maxOffsetPx = 0;
  // Размер исходного листа 800 × 500, контрольное отверстие 20 × 20 в (180,120).
  for (const [rotation, w, h, x, y] of [
    [0, 800, 500, 180, 120],
    [90, 500, 800, 380, 180],
    [180, 800, 500, 620, 380],
    [270, 500, 800, 120, 620],
  ] as const) {
    const painter = createMonolithPainter(
      {
        visibleLayers: DEFAULT_MONOLITH_VISIBLE_LAYERS,
        masks: {
          revision_id: 'synthetic',
          page_index: 1,
          page_size_pt: [w, h],
          rotation,
          mask_status: 'ready',
          sheet_kind: 'horizontal',
          window_pt: null,
          elements: [
            {
              id: 'slab',
              element_class: 'slab',
              polygons_pt: [
                [
                  [
                    [20, 20],
                    [780, 20],
                    [780, 480],
                    [20, 480],
                  ],
                  [
                    [170, 110],
                    [190, 110],
                    [190, 130],
                    [170, 130],
                  ],
                ],
              ],
            },
          ],
        },
      },
      { clear: true },
    );
    const thin = withMaskReview(painter, { mode: 'outline', thin: true });
    for (const zoom of [1, 2.66, 4, 8]) {
      for (const shift of [0, 7.25]) {
        const center = 128 + shift;
        const placement = {
          rotation,
          x: center - x * zoom,
          y: 128 - y * zoom,
          width: w * zoom,
          height: h * zoom,
        };
        const alpha = (u: number) =>
          ctx.getImageData(Math.floor(u * ratio), 128 * ratio, 1, 1).data[3];
        painter.paint(ctx, placement, ratio, null);
        const validHole = alpha(center) === 0 && !!alpha(center + 12 * zoom);
        thin.paint(ctx, placement, ratio, null);
        const row = ctx.getImageData(0, 128 * ratio, canvas.width, 1).data;
        const expected = (center + 10 * zoom) * ratio;
        let moment = 0;
        let weight = 0;
        for (let i = Math.floor(expected) - 3; i <= Math.floor(expected) + 3; i++) {
          const value = row[i * 4 + 3] ?? 0;
          moment += (i + 0.5) * value;
          weight += value;
        }
        const offset = weight ? Math.abs(moment / weight - expected) : Infinity;
        maxOffsetPx = Math.max(maxOffsetPx, offset);
        if (!validHole || offset > 0.5 || alpha(center + 12 * zoom)) {
          failures.push({ rotation, zoom, shift, validHole, offset });
        }
        checks++;
      }
    }
  }
  return { checks, maxOffsetPx, failures };
};
