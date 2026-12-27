/**
 * Обрезка наложения листа-источника по планам: сети движка начинаются на плане и уходят за край
 * листа и на соседнее поле. Координаты - нормализованные от левого верхнего угла листа.
 */

import { beginLayerPaint } from '@/lib/viewer/layer-paint';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

/** [x0, y0, x1, y1] в долях листа. */
export type ClipArea = readonly [number, number, number, number];

/** Поле вокруг плана, pt. */
export const PLAN_MARGIN_PT = 20;

const WHOLE_PAGE: ClipArea = [0, 0, 1, 1];

/**
 * Прямоугольники планов расчётов с полем, в пределах страницы. Планов нет (схема, текст) - вся
 * страница.
 */
export const planAreas = (
  calcs: readonly { readonly places: readonly { readonly area_pt: readonly number[] }[] }[],
  page: { readonly width: number; readonly height: number },
): readonly ClipArea[] => {
  const areas = calcs.flatMap((calc) =>
    calc.places.flatMap((place): ClipArea[] => {
      const [x0, y0, x1, y1] = place.area_pt;
      if (x0 === undefined || y0 === undefined || x1 === undefined || y1 === undefined) return [];
      const left = Math.max((x0 - PLAN_MARGIN_PT) / page.width, 0);
      const top = Math.max((y0 - PLAN_MARGIN_PT) / page.height, 0);
      const right = Math.min((x1 + PLAN_MARGIN_PT) / page.width, 1);
      const bottom = Math.min((y1 + PLAN_MARGIN_PT) / page.height, 1);
      return right > left && bottom > top ? [[left, top, right, bottom]] : [];
    }),
  );
  return areas.length > 0 ? areas : [WHOLE_PAGE];
};

export const insideAreas = (
  areas: readonly ClipArea[],
  point: { readonly x: number; readonly y: number },
): boolean =>
  areas.some(
    ([x0, y0, x1, y1]) => point.x >= x0 && point.x <= x1 && point.y >= y0 && point.y <= y1,
  );

/**
 * Обёртка первого рисовальщика слоя: сначала чистит холст (весь или полосы) без обрезки, потом
 * ограничивает рисование прямоугольниками. Вложенный рисовальщик создаётся с `clear: false`.
 */
export const clipToAreas = (inner: LayerPainter, areas: readonly ClipArea[]): LayerPainter => ({
  paint: (context, placement, ratio, area) => {
    beginLayerPaint(context, ratio, area, 0);
    context.beginPath();
    for (const [x0, y0, x1, y1] of areas) {
      context.rect(
        placement.x + x0 * placement.width,
        placement.y + y0 * placement.height,
        (x1 - x0) * placement.width,
        (y1 - y0) * placement.height,
      );
    }
    context.clip();
    // Вложенный сбрасывает преобразование, но обрезка живёт в пикселях холста и остаётся.
    inner.paint(context, placement, ratio, area);
    context.restore();
  },
  touches: (placement, ratio, area) => inner.touches(placement, ratio, area),
});
