import type { LayerPainter } from './viewport-layer';

export type MaskMode = 'fill' | 'outline' | 'differences';

interface MaskReview {
  readonly mode: MaskMode;
  readonly thin: boolean;
}

// Составные слои передают контекст вложенным рисовальщикам, но не их параметры.
// Ограничиваем настройку одним синхронным вызовом, не меняя сам Canvas API.
const active = new WeakMap<CanvasRenderingContext2D, MaskReview & { detected: boolean }>();

export const maskReview = (context: CanvasRenderingContext2D) => {
  const review = active.get(context);
  if (review) review.detected = true;
  return review;
};

export const withMaskReview = (
  painter: LayerPainter,
  review: MaskReview,
  report?: (available: boolean) => void,
): LayerPainter => {
  const settings = { ...review, detected: false };
  let reported = false;
  return {
    hasDifferences: painter.hasDifferences,
    touches: (...args) => painter.touches(...args),
    paint(context, ...args) {
      const previous = active.get(context);
      active.set(context, settings);
      try {
        painter.paint(context, ...args);
        if (!reported) {
          reported = true;
          report?.(settings.detected);
        }
      } finally {
        if (previous) active.set(context, previous);
        else active.delete(context);
      }
    },
  };
};
