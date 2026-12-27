/**
 * Рисовальщик отметок листа-источника (Canvas2D, ADR-0015): прямоугольники мест, откуда расчёт взял
 * данные. Тот же протокол слоя, что у `painter.ts` (ADR-0025). Координаты - нормализованные от левого
 * верхнего угла листа; толщина рамки - в экранных пикселях.
 */

import { beginOverPaint } from '@/lib/cad/remarks-painter';
import type { SheetPlacement } from '@/lib/viewer/coordinates';
import { beginLayerPaint, boundsIntersectAny, visibleRects } from '@/lib/viewer/layer-paint';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

export interface ISourceMark {
  /** Отметки расчётов на одном и том же месте: рисуются один раз, щелчки перебирают их. */
  readonly ids: readonly string[];
  /** [x0, y0, x1, y1] в долях листа. */
  readonly rect: readonly [number, number, number, number];
  readonly color: string;
}

export interface ISourceMarkData {
  readonly marks: readonly ISourceMark[];
  /** Высота листа к ширине. */
  readonly aspect: number;
  /** Цвет выделения (токен `--accent`). */
  readonly accent: string;
  readonly selectedId: string | null;
}

/** Идентификатор отметки: версия расчёта и порядковый номер в ней. */
export const sourceMarkId = (versionId: string, index: number): string => `${versionId}:${index}`;

/** Отметка мельче этого на экране не рисуется, px. */
export const MARK_MIN_PX = 2;
export const MARK_LINE_PX = 1;
export const MARK_SELECTED_LINE_PX = 2.5;
/** Прямоугольники, чьи стороны расходятся не больше этого (pt), - одно место. */
const SAME_PLACE_PT = 0.5;
const FILL_ALPHA = 0.12;
const SELECTED_FILL_ALPHA = 0.24;
const MARGIN = 8;

export interface ISourceMarkInput {
  readonly id: string;
  /** [x0, y0, x1, y1] в точках PDF. */
  readonly areaPt: readonly [number, number, number, number];
  readonly color: string;
}

/**
 * Отметки по местам: одинаковые прямоугольники сливаются в один с цветом первого. Порядок входа
 * сохраняется, стоимость линейна (соседи ищутся по округлённой левой стороне).
 */
export const groupSourceMarks = (
  items: readonly ISourceMarkInput[],
  page: { readonly width: number; readonly height: number },
): readonly ISourceMark[] => {
  interface IPlace extends ISourceMark {
    readonly ids: string[];
    readonly areaPt: ISourceMarkInput['areaPt'];
  }
  const places: IPlace[] = [];
  const buckets = new Map<number, IPlace[]>();
  for (const { id, areaPt, color } of items) {
    const column = Math.round(areaPt[0]);
    const same = [column - 1, column, column + 1]
      .flatMap((key) => buckets.get(key) ?? [])
      .find((place) =>
        place.areaPt.every((side, index) => Math.abs(side - (areaPt[index] ?? 0)) <= SAME_PLACE_PT),
      );
    if (same) {
      same.ids.push(id);
      continue;
    }
    const [x0, y0, x1, y1] = areaPt;
    const place: IPlace = {
      ids: [id],
      areaPt,
      rect: [x0 / page.width, y0 / page.height, x1 / page.width, y1 / page.height],
      color,
    };
    places.push(place);
    const bucket = buckets.get(column);
    if (bucket) bucket.push(place);
    else buckets.set(column, [place]);
  }
  return places;
};

const holds = (mark: ISourceMark, id: string | null): boolean =>
  id !== null && mark.ids.includes(id);

type IBox = readonly [number, number, number, number];

const boxOf = (mark: ISourceMark, placement: SheetPlacement): IBox => [
  placement.x + mark.rect[0] * placement.width,
  placement.y + mark.rect[1] * placement.height,
  placement.x + mark.rect[2] * placement.width,
  placement.y + mark.rect[3] * placement.height,
];

const visibleBox = (
  mark: ISourceMark,
  placement: SheetPlacement,
  rects: ReturnType<typeof visibleRects>,
): IBox | null => {
  const box = boxOf(mark, placement);
  const [x0, y0, x1, y1] = box;
  if (Math.max(x1 - x0, y1 - y0) < MARK_MIN_PX) return null;
  return boundsIntersectAny(x0, y0, x1, y1, rects) ? box : null;
};

export const createSourceMarksPainter = (
  data: ISourceMarkData,
  options: { readonly clear: boolean },
): LayerPainter => ({
  paint: (context, placement, ratio, area) => {
    const rects = options.clear
      ? beginLayerPaint(context, ratio, area, MARGIN)
      : beginOverPaint(context, ratio, area);
    const draw = (mark: ISourceMark, selected: boolean): void => {
      const box = visibleBox(mark, placement, rects);
      if (box === null) return;
      const [x0, y0, x1, y1] = box;
      const color = selected ? data.accent : mark.color;
      context.fillStyle = color;
      context.strokeStyle = color;
      context.lineWidth = selected ? MARK_SELECTED_LINE_PX : MARK_LINE_PX;
      context.globalAlpha = selected ? SELECTED_FILL_ALPHA : FILL_ALPHA;
      context.fillRect(x0, y0, x1 - x0, y1 - y0);
      context.globalAlpha = 1;
      context.strokeRect(x0, y0, x1 - x0, y1 - y0);
    };
    // Выбранная - последней: соседние рамки её не перекрывают.
    let selected: ISourceMark | null = null;
    for (const mark of data.marks) {
      if (holds(mark, data.selectedId)) selected = mark;
      else draw(mark, false);
    }
    if (selected !== null) draw(selected, true);
    context.restore();
  },

  touches: (placement, ratio, area) => {
    const rects = visibleRects(area, ratio, MARGIN);
    return data.marks.some((mark) => visibleBox(mark, placement, rects) !== null);
  },
});

/**
 * Отметка под точкой листа; допуск `tolerance` - в долях ширины листа. Из вложенных - наименьшая.
 * На общем месте нескольких расчётов - первая, а если она уже выбрана - следующая по кругу.
 * `null` - пусто.
 */
export const hitMark = (
  data: ISourceMarkData,
  point: { readonly x: number; readonly y: number },
  tolerance = 0,
): string | null => {
  const ty = tolerance / data.aspect;
  let best: ISourceMark | null = null;
  let bestArea = Number.POSITIVE_INFINITY;
  for (const mark of data.marks) {
    const [x0, y0, x1, y1] = mark.rect;
    if (
      point.x < x0 - tolerance ||
      point.x > x1 + tolerance ||
      point.y < y0 - ty ||
      point.y > y1 + ty
    ) {
      continue;
    }
    const size = (x1 - x0) * (y1 - y0);
    if (size < bestArea) {
      bestArea = size;
      best = mark;
    }
  }
  if (best === null) return null;
  const current = data.selectedId === null ? -1 : best.ids.indexOf(data.selectedId);
  return best.ids[(current + 1) % best.ids.length] ?? null;
};
