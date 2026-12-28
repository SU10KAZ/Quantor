/**
 * Рисовальщик мокрых помещений для просмотрщика (Canvas2D, ADR-0015, ADR-0072).
 *
 * Тот же слой и протокол, что у кровли: полосы панорамы, отсечение по охвату, `touches` не строже
 * `paint`. Пол залит, завод на стены - жирная линия; у дверей и открытых границ она прерывается, и
 * там идёт тонкий пунктир. Помещения приходят в мм вида и ложатся на лист кадром конструкций.
 */

import type { CadWetSheetRead } from '@quantor/api-client';

import type { IWorkspaceCadConstructionPicker } from '@/components/workspace/cad/types';
import { boundsOfRing, distanceToRings, pointInRings, type Ring } from '@/lib/cad/constructions';
import { cadToNormalized, type ICadFrame, type IPageSize } from '@/lib/cad/frame';
import { toScreenPoint, type NormalizedPoint, type SheetPlacement } from '@/lib/viewer/coordinates';
import { beginLayerPaint, boundsIntersectAny, visibleRects } from '@/lib/viewer/layer-paint';
import type { PixelRect } from '@/lib/viewer/layer-paint';
import type { NormalizedBounds } from '@/lib/viewer/spatial-index';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

import type { IWetContour } from './types';
import { needsCheck, openItems } from './wet-rooms';

type Mm = readonly [number, number];
type Segment = readonly [NormalizedPoint, NormalizedPoint];

export type WetShapeState = 'accepted' | 'excluded' | 'unreviewed' | 'check';

export interface IWetShape {
  readonly id: string;
  readonly state: WetShapeState;
  /** Внешнее кольцо, затем отверстия. */
  readonly rings: readonly Ring[];
  readonly bounds: NormalizedBounds;
  /** Где гидроизоляция заходит на стену. */
  readonly upstand: readonly Segment[];
  /** Двери и открытые границы. */
  readonly breaks: readonly Segment[];
  /** Проёмы без двери: их проверяет человек. */
  readonly gaps: readonly Segment[];
}

export interface IWetMark {
  readonly id: string;
  readonly at: NormalizedPoint;
}

export interface IWetColors extends Readonly<Record<WetShapeState, string>> {
  /** Контур выбранного помещения. */
  readonly accent: string;
  /** Проём без двери. */
  readonly gap: string;
  /** Знак внутри цветной метки. */
  readonly badge: string;
}

export interface IWetPaintData {
  readonly shapes: readonly IWetShape[];
  readonly marks: readonly IWetMark[];
  readonly contour: IWetContour | null;
  readonly colors: IWetColors;
  readonly activeId: string | null;
}

/** Насколько линия проёма может отойти от стороны контура: движок округляет координаты. */
const CUT_TOLERANCE_MM = 20;
const MIN_SEGMENT_MM = 1;

/** Стороны кольца без проёмов и открытых границ: по ним идёт завод на стены. */
export const upstandSegments = (
  ring: readonly Mm[],
  cuts: readonly (readonly [Mm, Mm])[],
): (readonly [Mm, Mm])[] =>
  ring.flatMap((start, index) => {
    const end = ring[(index + 1) % ring.length] ?? start;
    const length = Math.hypot(end[0] - start[0], end[1] - start[1]);
    if (length < MIN_SEGMENT_MM) return [];
    const ux = (end[0] - start[0]) / length;
    const uy = (end[1] - start[1]) / length;
    const along = ([x, y]: Mm) => (x - start[0]) * ux + (y - start[1]) * uy;
    const off = ([x, y]: Mm) => Math.abs((y - start[1]) * ux - (x - start[0]) * uy);
    const spans = cuts
      .filter(([a, b]) => off(a) <= CUT_TOLERANCE_MM && off(b) <= CUT_TOLERANCE_MM)
      .map(([a, b]) => [Math.min(along(a), along(b)), Math.max(along(a), along(b))] as const)
      .sort((first, second) => first[0] - second[0]);
    const at = (distance: number): Mm => [start[0] + ux * distance, start[1] + uy * distance];
    const result: (readonly [Mm, Mm])[] = [];
    let from = 0;
    for (const [low, high] of [...spans, [length, length] as const]) {
      const to = Math.min(low, length);
      if (to - from >= MIN_SEGMENT_MM) result.push([at(from), at(to)]);
      from = Math.max(from, high);
    }
    return result;
  });

export const buildWetShapes = (
  { rooms, unplaced }: Pick<CadWetSheetRead, 'rooms' | 'unplaced'>,
  frame: ICadFrame,
  page: IPageSize,
): { readonly shapes: IWetShape[]; readonly marks: IWetMark[] } => {
  const pointOf = ([mmX, mmY]: Mm): NormalizedPoint => {
    const [x, y] = cadToNormalized(frame, page, mmX, mmY);
    return { x, y };
  };
  const segmentOf = ([a, b]: readonly [Mm, Mm]): Segment => [pointOf(a), pointOf(b)];
  const shapes = rooms.flatMap((room): IWetShape[] => {
    if (room.shell.length < 3) return [];
    const doors = room.openings.filter((opening) => opening.kind === 'door');
    const gaps = room.openings.filter((opening) => opening.kind === 'gap');
    const breaks = [...doors, ...room.open_edges].map(({ line }) => line);
    const cuts = [...breaks, ...gaps.map(({ line }) => line)];
    const rings = [room.shell, ...room.holes.filter((hole) => hole.length >= 3)];
    const shell = room.shell.map(pointOf);
    return [
      {
        id: room.id,
        state: needsCheck(room) ? 'check' : (room.decision ?? 'unreviewed'),
        rings: rings.map((ring) => ring.map(pointOf)),
        bounds: boundsOfRing(shell),
        upstand: rings.flatMap((ring) => upstandSegments(ring, cuts)).map(segmentOf),
        breaks: breaks.map(segmentOf),
        gaps: gaps.map(({ line }) => segmentOf(line)),
      },
    ];
  });
  const marks = openItems(unplaced).map((item) => ({
    id: item.id,
    at: pointOf(item.mark_mm),
  }));
  return { shapes, marks };
};

/** Цвета из токенов листа: бумага светлая в обеих темах. */
export const readWetColors = (): IWetColors => {
  const style = typeof window === 'undefined' ? null : getComputedStyle(document.documentElement);
  const token = (name: string) => style?.getPropertyValue(name).trim() || 'CanvasText';
  return {
    accepted: token('--cad-zone-mop'),
    excluded: token('--cad-zone-other'),
    unreviewed: token('--cad-zone-wet'),
    check: token('--cad-construction-check'),
    accent: token('--sheet-ink'),
    gap: token('--sheet-ink-danger'),
    badge: token('--region-tag-text'),
  };
};

const FILL_ALPHA = 0.2;
const EXCLUDED_FILL_ALPHA = 0.08;
const ACTIVE_FILL_ALPHA = 0.4;
const HALO_ALPHA = 0.45;
const HALO_WIDTH = 9;
const UPSTAND_WIDTH = 3;
const BREAK_WIDTH = 1.25;
const BREAK_DASH = [4, 3];
const MARK_RADIUS = 9;
const FONT = '600 12px system-ui, sans-serif';
/** Запас отсечения на толщину линий и метку. */
const MARGIN = 14;

const strokeSegments = (
  context: CanvasRenderingContext2D,
  segments: readonly Segment[],
  placement: SheetPlacement,
) => {
  if (segments.length === 0) return;
  context.beginPath();
  for (const [start, end] of segments) {
    const from = toScreenPoint(start, placement);
    const to = toScreenPoint(end, placement);
    context.moveTo(from.x, from.y);
    context.lineTo(to.x, to.y);
  }
  context.stroke();
};

const tracePath = (
  context: CanvasRenderingContext2D,
  rings: readonly Ring[],
  placement: SheetPlacement,
) => {
  context.beginPath();
  for (const ring of rings) {
    ring.forEach((point, index) => {
      const at = toScreenPoint(point, placement);
      if (index === 0) context.moveTo(at.x, at.y);
      else context.lineTo(at.x, at.y);
    });
    context.closePath();
  }
};

const drawShape = (
  context: CanvasRenderingContext2D,
  shape: IWetShape,
  placement: SheetPlacement,
  { colors, activeId }: IWetPaintData,
) => {
  const active = shape.id === activeId;
  const excluded = shape.state === 'excluded';
  const color = colors[shape.state];
  tracePath(context, shape.rings, placement);
  context.globalAlpha = active ? ACTIVE_FILL_ALPHA : excluded ? EXCLUDED_FILL_ALPHA : FILL_ALPHA;
  context.fillStyle = color;
  // Чётно-нечётное правило: отверстия остаются пустыми.
  context.fill('evenodd');
  context.lineJoin = 'round';
  if (active) {
    context.globalAlpha = HALO_ALPHA;
    context.strokeStyle = colors.accent;
    context.lineWidth = HALO_WIDTH;
    context.stroke();
  }
  context.globalAlpha = 1;
  context.strokeStyle = color;
  context.lineWidth = BREAK_WIDTH;
  context.setLineDash(BREAK_DASH);
  if (excluded) {
    // Исключённое в счёт не идёт: завода у него нет.
    context.stroke();
    context.setLineDash([]);
    return;
  }
  strokeSegments(context, shape.breaks, placement);
  context.strokeStyle = colors.gap;
  context.lineWidth = UPSTAND_WIDTH;
  strokeSegments(context, shape.gaps, placement);
  context.setLineDash([]);
  context.strokeStyle = color;
  strokeSegments(context, shape.upstand, placement);
};

const drawBadge = (
  context: CanvasRenderingContext2D,
  at: { readonly x: number; readonly y: number },
  text: string,
  color: string,
  ink: string,
) => {
  context.beginPath();
  context.arc(at.x, at.y, MARK_RADIUS, 0, Math.PI * 2);
  context.fillStyle = color;
  context.fill();
  context.fillStyle = ink;
  context.font = FONT;
  context.textAlign = 'center';
  context.textBaseline = 'middle';
  context.fillText(text, at.x, at.y + 0.5);
};

const contourRing = (contour: IWetContour): Ring => contour.points.map(([x, y]) => ({ x, y }));

/** Стороны обведённого контура по порядку: сторона `i` идёт от точки `i` к следующей. */
const contourSides = (contour: IWetContour): Segment[] => {
  const ring = contourRing(contour);
  return ring.flatMap((start, index): Segment[] => {
    const end = ring[(index + 1) % ring.length];
    return end ? [[start, end]] : [];
  });
};

/** Обведённый контур с номерами сторон: по ним в панели называют двери и открытые границы. */
const drawContour = (
  context: CanvasRenderingContext2D,
  contour: IWetContour,
  placement: SheetPlacement,
  { colors }: IWetPaintData,
) => {
  tracePath(context, [contourRing(contour)], placement);
  context.globalAlpha = FILL_ALPHA;
  context.fillStyle = colors.accent;
  context.fill();
  context.globalAlpha = 1;
  const sides = contourSides(contour);
  sides.forEach((side, index) => {
    const wall = contour.sides[index] === 'wall';
    context.strokeStyle = colors.accent;
    context.lineWidth = wall ? UPSTAND_WIDTH : BREAK_WIDTH;
    context.setLineDash(wall ? [] : BREAK_DASH);
    strokeSegments(context, [side], placement);
  });
  context.setLineDash([]);
  sides.forEach(([start, end], index) => {
    const middle = { x: (start.x + end.x) / 2, y: (start.y + end.y) / 2 };
    const wall = contour.sides[index] === 'wall';
    drawBadge(
      context,
      toScreenPoint(middle, placement),
      String(index + 1),
      wall ? colors.accent : colors.gap,
      colors.badge,
    );
  });
};

const visible = (
  bounds: NormalizedBounds,
  placement: SheetPlacement,
  rects: readonly PixelRect[],
): boolean => {
  const first = toScreenPoint({ x: bounds.minX, y: bounds.minY }, placement);
  const second = toScreenPoint({ x: bounds.maxX, y: bounds.maxY }, placement);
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

const pointBounds = ({ x, y }: NormalizedPoint): NormalizedBounds => ({
  minX: x,
  minY: y,
  maxX: x,
  maxY: y,
});

/**
 * `clear: true` - слой только с помещениями (чистит холст сам); `false` - поверх другого
 * рисовальщика того же слоя (см. `composePainters`).
 */
export const createWetPainter = (
  data: IWetPaintData,
  options: { readonly clear: boolean },
): LayerPainter => {
  const contourBounds = data.contour ? boundsOfRing(contourRing(data.contour)) : null;
  // Выбранное - последним, чтобы контур не прятался под соседними.
  const ordered = [...data.shapes].sort(
    (first, second) => Number(first.id === data.activeId) - Number(second.id === data.activeId),
  );
  return {
    paint: (context, placement, ratio, area) => {
      const rects = options.clear
        ? beginLayerPaint(context, ratio, area, MARGIN)
        : beginOverPaint(context, ratio, area);
      for (const shape of ordered) {
        if (visible(shape.bounds, placement, rects)) drawShape(context, shape, placement, data);
      }
      for (const mark of data.marks) {
        if (!visible(pointBounds(mark.at), placement, rects)) continue;
        const { colors, activeId } = data;
        const color = mark.id === activeId ? colors.accent : colors.check;
        drawBadge(context, toScreenPoint(mark.at, placement), '!', color, colors.badge);
      }
      if (data.contour && contourBounds && visible(contourBounds, placement, rects)) {
        drawContour(context, data.contour, placement, data);
      }
      context.restore();
    },

    touches: (placement, ratio, area) => {
      const rects = visibleRects(area, ratio, MARGIN);
      return (
        data.shapes.some((shape) => visible(shape.bounds, placement, rects)) ||
        data.marks.some((mark) => visible(pointBounds(mark.at), placement, rects)) ||
        (contourBounds !== null && visible(contourBounds, placement, rects))
      );
    },
  };
};

type PickIndex = IWorkspaceCadConstructionPicker['index'];

const spanOf = ({ minX, minY, maxX, maxY }: NormalizedBounds): number =>
  (maxX - minX) * (maxY - minY);

/** Щелчок по плану: марка без контура, затем помещение; кухонная зона внутри кухни - раньше неё. */
export const wetPickIndex = (
  shapes: readonly IWetShape[],
  marks: readonly IWetMark[],
): PickIndex => ({
  size: shapes.length + marks.length,
  search: () => [],
  hit: (point, tolerance) => {
    const mark = marks.find(
      ({ at }) => Math.hypot(at.x - point.x, at.y - point.y) <= Math.max(0, tolerance) * 1.5,
    );
    if (mark) return mark.id;
    const inside = shapes.filter((shape) => pointInRings(point, shape.rings));
    const [smallest] = inside.sort((first, second) => spanOf(first.bounds) - spanOf(second.bounds));
    return smallest?.id ?? null;
  },
});

/** Щелчок по стороне обведённого контура: её номер с нуля. */
export const contourPickIndex = (contour: IWetContour): PickIndex => {
  const sides = contourSides(contour);
  return {
    size: sides.length,
    search: () => [],
    hit: (point, tolerance) => {
      const distances = sides.map((side) => distanceToRings(point, [side]));
      const best = Math.min(...distances);
      return best <= Math.max(0, tolerance) * 2 ? String(distances.indexOf(best)) : null;
    },
  };
};
