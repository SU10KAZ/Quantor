/**
 * Рисовальщик участков кровли для просмотрщика (Canvas2D, ADR-0015, ADR-0064).
 *
 * Тот же слой и протокол, что у конструкций (ADR-0025): полосы панорамы, отсечение по охвату,
 * `touches` не строже `paint`. Участки приходят в мм вида и переводятся в координаты листа тем же
 * кадром, что и конструкции. Принятый, исключённый и непроверенный отличаются цветом, исключённый -
 * ещё и пунктиром; выбранный в списке обведён.
 */

import type { CadRoofAreaRead } from '@quantor/api-client';

import { toScreenPoint, type ScreenPoint, type SheetPlacement } from '@/lib/viewer/coordinates';
import { beginLayerPaint, boundsIntersectAny, visibleRects } from '@/lib/viewer/layer-paint';
import type { PixelRect } from '@/lib/viewer/layer-paint';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';
import type { NormalizedBounds } from '@/lib/viewer/spatial-index';

import { boundsOfRing, type Ring } from './constructions';
import { cadToNormalized, type ICadFrame, type IPageSize } from './frame';

export type RoofShapeState = 'accepted' | 'excluded' | 'unreviewed';

export interface IRoofShape {
  readonly id: string;
  readonly state: RoofShapeState;
  /** Внешнее кольцо, затем отверстия. */
  readonly rings: readonly Ring[];
  readonly bounds: NormalizedBounds;
}

export interface IRoofColors {
  readonly accepted: string;
  readonly excluded: string;
  readonly unreviewed: string;
  /** Контур выбранного участка. */
  readonly accent: string;
}

export interface IRoofPaintData {
  readonly shapes: readonly IRoofShape[];
  readonly colors: IRoofColors;
  readonly activeId: string | null;
}

const FILL_ALPHA = 0.22;
const EXCLUDED_FILL_ALPHA = 0.12;
const ACTIVE_FILL_ALPHA = 0.42;
const LINE_WIDTH = 1.5;
const ACTIVE_LINE_WIDTH = 3;
const EXCLUDED_DASH: readonly number[] = [5, 4];
/** Запас отсечения на толщину контура. */
const MARGIN = 8;

/** Цвета из токенов листа: бумага светлая в обеих темах. */
export const readRoofColors = (): IRoofColors => {
  if (typeof window === 'undefined') {
    return {
      accepted: 'CanvasText',
      excluded: 'CanvasText',
      unreviewed: 'CanvasText',
      accent: 'CanvasText',
    };
  }
  const style = getComputedStyle(document.documentElement);
  const token = (name: string) => style.getPropertyValue(name).trim() || 'CanvasText';
  return {
    accepted: token('--cad-zone-mop'),
    excluded: token('--cad-zone-other'),
    unreviewed: token('--cad-construction-check'),
    accent: token('--sheet-ink'),
  };
};

export const buildRoofShapes = (
  areas: readonly CadRoofAreaRead[],
  frame: ICadFrame,
  page: IPageSize,
): IRoofShape[] => {
  const ringOf = (points: readonly (readonly number[])[]): Ring =>
    points.map((point) => {
      const [x, y] = cadToNormalized(frame, page, point[0] ?? 0, point[1] ?? 0);
      return { x, y };
    });
  return areas.flatMap((area) => {
    const shell = ringOf(area.shell);
    if (shell.length < 3) return [];
    return [
      {
        id: area.id,
        state: area.decision ?? 'unreviewed',
        rings: [shell, ...area.holes.map(ringOf).filter((hole) => hole.length >= 3)],
        bounds: boundsOfRing(shell),
      },
    ];
  });
};

const visible = (
  shape: IRoofShape,
  placement: SheetPlacement,
  rects: readonly PixelRect[],
): boolean => {
  const { minX, minY, maxX, maxY } = shape.bounds;
  const first: ScreenPoint = toScreenPoint({ x: minX, y: minY }, placement);
  const second: ScreenPoint = toScreenPoint({ x: maxX, y: maxY }, placement);
  return boundsIntersectAny(
    Math.min(first.x, second.x),
    Math.min(first.y, second.y),
    Math.max(first.x, second.x),
    Math.max(first.y, second.y),
    rects,
  );
};

/** Подготовка слоя поверх уже нарисованного: ограничение полосами, без очистки. */
const beginOverPaint = (
  context: CanvasRenderingContext2D,
  ratio: number,
  area: readonly PixelRect[] | null,
) => {
  const scale = ratio > 0 ? ratio : 1;
  const { canvas } = context;
  context.setTransform(1, 0, 0, 1, 0, 0);
  context.save();
  const rects = area ?? [{ x: 0, y: 0, width: canvas.width, height: canvas.height }];
  if (area) {
    context.beginPath();
    for (const rect of area) context.rect(rect.x, rect.y, rect.width, rect.height);
    context.clip();
  }
  context.scale(scale, scale);
  return visibleRects(rects, scale, MARGIN);
};

const drawShape = (
  context: CanvasRenderingContext2D,
  shape: IRoofShape,
  placement: SheetPlacement,
  data: IRoofPaintData,
) => {
  const active = shape.id === data.activeId;
  const color = data.colors[shape.state];
  context.beginPath();
  for (const ring of shape.rings) {
    ring.forEach((point, index) => {
      const at = toScreenPoint(point, placement);
      if (index === 0) context.moveTo(at.x, at.y);
      else context.lineTo(at.x, at.y);
    });
    context.closePath();
  }
  context.globalAlpha = active
    ? ACTIVE_FILL_ALPHA
    : shape.state === 'excluded'
      ? EXCLUDED_FILL_ALPHA
      : FILL_ALPHA;
  context.fillStyle = color;
  // Чётно-нечётное правило: отверстия остаются пустыми.
  context.fill('evenodd');
  context.globalAlpha = 1;
  context.strokeStyle = active ? data.colors.accent : color;
  context.lineWidth = active ? ACTIVE_LINE_WIDTH : LINE_WIDTH;
  context.lineJoin = 'round';
  if (shape.state === 'excluded') context.setLineDash([...EXCLUDED_DASH]);
  context.stroke();
  context.setLineDash([]);
};

/**
 * Рисовальщик участков. `clear: true` - слой только с ними (чистит холст сам); `false` - поверх
 * другого рисовальщика того же слоя (см. `composePainters`).
 */
export const createRoofPainter = (
  data: IRoofPaintData,
  options: { readonly clear: boolean },
): LayerPainter => ({
  paint: (context, placement, ratio, area) => {
    const rects = options.clear
      ? beginLayerPaint(context, ratio, area, MARGIN)
      : beginOverPaint(context, ratio, area);
    // Выбранный - последним, чтобы контур не прятался под соседними.
    const ordered = [...data.shapes].sort(
      (first, second) => Number(first.id === data.activeId) - Number(second.id === data.activeId),
    );
    for (const shape of ordered) {
      if (visible(shape, placement, rects)) drawShape(context, shape, placement, data);
    }
    context.restore();
  },

  touches: (placement, ratio, area) => {
    const rects = visibleRects(area, ratio, MARGIN);
    return data.shapes.some((shape) => visible(shape, placement, rects));
  },
});
