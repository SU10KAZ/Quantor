/**
 * Рисовальщик разметки фасадов поверх листа (Canvas2D, ADR-0015, ADR-0048, ADR-0082).
 *
 * Рамки вида и окон приходят от генератора в долях отображаемой страницы (поворот уже учтён,
 * ADR-0008) и кладутся на лист как есть. Статус вида виден не только цветом: у отклонённого штрих
 * пунктирный. Цвета - те же токены чернил листа, что у разрезов.
 *
 * Со слоями (`layers`) рисуются элементы оболочки: у каждого слоя свой штрих и толщина, поэтому слои
 * различимы и без цвета. Без `layers` разметка прежняя: рамка вида и окна.
 */

import type { FacadeElementV2, FacadeViewRead } from '@quantor/api-client';

import {
  toScreenPolygon,
  toScreenRect,
  type NormalizedRect,
  type ScreenPoint,
  type SheetPlacement,
} from '@/lib/viewer/coordinates';
import { beginLayerPaint, boundsIntersectAny, visibleRects } from '@/lib/viewer/layer-paint';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

import type { IFacadeElementRef } from './facades-v2';
import { beginOverPaint } from './remarks-painter';
import type { ISectionColors } from './sections-painter';

export type IFacadeColors = ISectionColors;

/** Порядок рисования: крупные зоны снизу, проёмы и отметки сверху. */
export const FACADE_LAYERS = [
  'cladding_zones',
  'unclassified',
  'plinths',
  'bands',
  'balconies',
  'curtain_walls',
  'windows',
  'axes',
  'marks',
  'ground_line',
] as const;
export type FacadeLayer = (typeof FACADE_LAYERS)[number];

export const FACADE_LAYER_LABELS: Readonly<Record<FacadeLayer, string>> = {
  cladding_zones: 'Зоны облицовки',
  unclassified: 'Без отделки',
  plinths: 'Цоколь и отмостка',
  bands: 'Пояски и карнизы',
  balconies: 'Балконы и лоджии',
  curtain_walls: 'Витражи',
  windows: 'Окна и двери',
  axes: 'Оси',
  marks: 'Отметки',
  ground_line: 'Линия земли',
};

interface ILayerStroke {
  readonly dash: readonly number[];
  readonly width: number;
  readonly token: string;
}

/** Пары «штрих + толщина» не повторяются: слой узнаётся без цвета. */
export const FACADE_LAYER_STROKES: Readonly<Record<FacadeLayer, ILayerStroke>> = {
  cladding_zones: { dash: [10, 5], width: 1.25, token: '--cad-layer-8' },
  unclassified: { dash: [3, 5], width: 2, token: '--sheet-ink-danger' },
  plinths: { dash: [2, 2], width: 2, token: '--cad-layer-4' },
  bands: { dash: [14, 4], width: 2.5, token: '--cad-layer-5' },
  balconies: { dash: [8, 3, 2, 3], width: 1.5, token: '--cad-layer-6' },
  curtain_walls: { dash: [], width: 2.25, token: '--cad-layer-1' },
  windows: { dash: [], width: 1, token: '--cad-layer-9' },
  axes: { dash: [16, 4, 2, 4], width: 1, token: '--cad-mep-node' },
  marks: { dash: [1, 3], width: 1.5, token: '--sheet-ink' },
  ground_line: { dash: [], width: 3, token: '--cad-layer-4' },
};

export type IFacadeLayerColors = Readonly<Record<FacadeLayer, string>>;

export const readFacadeLayerColors = (): IFacadeLayerColors => {
  const style = typeof window === 'undefined' ? null : getComputedStyle(document.documentElement);
  return Object.fromEntries(
    FACADE_LAYERS.map((layer) => [
      layer,
      style?.getPropertyValue(FACADE_LAYER_STROKES[layer].token).trim() || 'CanvasText',
    ]),
  ) as Record<FacadeLayer, string>;
};

const KIND_LAYERS: Readonly<Record<FacadeElementV2['element_kind'], FacadeLayer>> = {
  window: 'windows',
  balcony_door: 'windows',
  entrance_door: 'windows',
  curtain_wall: 'curtain_walls',
  balcony: 'balconies',
  loggia: 'balconies',
  plinth: 'plinths',
  blind_area: 'plinths',
  belt_course: 'bands',
  cornice: 'bands',
  parapet: 'bands',
  cladding_zone: 'cladding_zones',
};

/** Зона без системы отделки попадает в свой слой: именно её человеку и нужно разобрать. */
export const facadeElementLayer = (
  element: Pick<FacadeElementV2, 'element_kind' | 'system'>,
): FacadeLayer =>
  element.element_kind === 'cladding_zone' && (element.system ?? 'unknown') === 'unknown'
    ? 'unclassified'
    : KIND_LAYERS[element.element_kind];

type PaintView = Pick<FacadeViewRead, 'id' | 'status' | 'bbox' | 'windows'> &
  Partial<Pick<FacadeViewRead, 'elements_v2' | 'axes' | 'marks' | 'ground_line_points'>>;

export interface IFacadePaintData {
  /** Виды показанной страницы. */
  readonly views: readonly PaintView[];
  readonly colors: IFacadeColors;
  /** Выбранный вид: рисуется толще и с заливкой. */
  readonly activeId: string | null;
  /** Показанные слои оболочки; нет - прежняя разметка без элементов. */
  readonly layers?: ReadonlySet<FacadeLayer>;
  /** Цвета слоёв; нет - цвет статуса вида. */
  readonly layerColors?: IFacadeLayerColors;
  /** Выбранный элемент: рисуется последним, толще и с заливкой. */
  readonly activeElement?: IFacadeElementRef | null;
}

export const facadeColor = (colors: IFacadeColors, status: FacadeViewRead['status']): string =>
  colors[status];

const LINE_WIDTH = 1.5;
const ACTIVE_LINE_WIDTH = 3.5;
const WINDOW_LINE_WIDTH = 1;
const REJECTED_DASH = [5, 4];
const REJECTED_ALPHA = 0.35;
const MARGIN = 12;

interface IBox {
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly height: number;
}

const boxOf = (rect: NormalizedRect, placement: SheetPlacement): IBox =>
  toScreenRect(rect, placement);

const hits = (box: IBox, rects: readonly IBox[]): boolean =>
  boundsIntersectAny(box.x, box.y, box.x + box.width, box.y + box.height, rects);

/* ------------------------------------------------------------------ слои оболочки */

/** Фигура слоя на экране: прямоугольник или ломаная. */
interface IShape {
  readonly layer: FacadeLayer;
  readonly box: IBox;
  readonly points?: readonly ScreenPoint[];
  readonly closed?: boolean;
  readonly rejected?: boolean;
  readonly active?: boolean;
}

const boundsOf = (points: readonly ScreenPoint[]): IBox => {
  const xs = points.map((point) => point.x);
  const ys = points.map((point) => point.y);
  const [x, y] = [Math.min(...xs), Math.min(...ys)];
  return { x, y, width: Math.max(...xs) - x, height: Math.max(...ys) - y };
};

const lineShape = (
  layer: FacadeLayer,
  line: readonly (readonly [number, number])[],
  placement: SheetPlacement,
): IShape => {
  const points = toScreenPolygon(line, placement);
  return { layer, points, box: boundsOf(points) };
};

const elementShape = (
  element: FacadeElementV2,
  placement: SheetPlacement,
  active: boolean,
): IShape | null => {
  const look = {
    layer: facadeElementLayer(element),
    rejected: element.status === 'rejected',
    active,
  };
  if (element.polygon && element.polygon.length >= 3) {
    return { ...look, ...lineShape(look.layer, element.polygon, placement), closed: true };
  }
  return element.bbox ? { ...look, box: boxOf(element.bbox, placement) } : null;
};

const shapesOf = (
  view: PaintView,
  placement: SheetPlacement,
  layers: ReadonlySet<FacadeLayer>,
  selected: IFacadeElementRef | null,
): IShape[] => {
  const elements = view.elements_v2 ?? [];
  const shapes = elements.flatMap((element) => {
    const active = selected?.viewId === view.id && selected.elementId === element.element_id;
    return elementShape(element, placement, active) ?? [];
  });
  // Вид прежнего разбора: окна есть только в старом поле.
  if (!elements.some((element) => element.element_kind === 'window')) {
    for (const window of view.windows) {
      shapes.push({ layer: 'windows', box: boxOf(window.bbox, placement) });
    }
  }
  const top = Math.min(view.bbox[1], view.bbox[3]);
  for (const axis of view.axes ?? []) {
    const line = [
      [axis.x, top],
      [axis.x, axis.y],
    ] as const;
    shapes.push(lineShape('axes', line, placement));
  }
  for (const mark of view.marks ?? []) {
    shapes.push({ layer: 'marks', box: boxOf(mark.bbox, placement) });
  }
  const ground = view.ground_line_points ?? [];
  if (ground.length >= 2) shapes.push(lineShape('ground_line', ground, placement));

  const order = (shape: IShape): number =>
    shape.active ? FACADE_LAYERS.length : FACADE_LAYERS.indexOf(shape.layer);
  return shapes.filter(({ layer }) => layers.has(layer)).sort((a, b) => order(a) - order(b));
};

const drawShape = (
  context: CanvasRenderingContext2D,
  shape: IShape,
  color: string,
  rects: readonly IBox[],
): void => {
  const { box, points } = shape;
  if (!hits(box, rects)) return;
  const stroke = FACADE_LAYER_STROKES[shape.layer];
  const alpha = shape.rejected && !shape.active ? REJECTED_ALPHA : 1;
  context.strokeStyle = color;
  context.fillStyle = color;
  context.setLineDash([...stroke.dash]);
  context.lineWidth = shape.active ? ACTIVE_LINE_WIDTH : stroke.width;
  context.globalAlpha = alpha;
  if (points === undefined) {
    if (shape.active) {
      context.globalAlpha = 0.18;
      context.fillRect(box.x, box.y, box.width, box.height);
      context.globalAlpha = alpha;
    }
    context.strokeRect(box.x, box.y, box.width, box.height);
  } else {
    context.beginPath();
    points.forEach((point, index) => {
      if (index === 0) context.moveTo(point.x, point.y);
      else context.lineTo(point.x, point.y);
    });
    if (shape.closed) context.closePath();
    if (shape.active) {
      context.globalAlpha = 0.18;
      context.fill();
      context.globalAlpha = alpha;
    }
    context.stroke();
  }
  context.globalAlpha = 1;
};

/* --------------------------------------------------------------------------- вид */

const viewBoxes = (
  view: PaintView,
  data: IFacadePaintData,
  placement: SheetPlacement,
): readonly IBox[] => [
  boxOf(view.bbox, placement),
  ...(data.layers
    ? shapesOf(view, placement, data.layers, null).map((shape) => shape.box)
    : view.windows.map((window) => boxOf(window.bbox, placement))),
];

const drawView = (
  context: CanvasRenderingContext2D,
  view: PaintView,
  placement: SheetPlacement,
  data: IFacadePaintData,
  rects: readonly IBox[],
): void => {
  const color = facadeColor(data.colors, view.status);
  const active = view.id === data.activeId;
  const dash = view.status === 'rejected' ? REJECTED_DASH : [];
  context.strokeStyle = color;
  context.setLineDash([...dash]);

  const frame = boxOf(view.bbox, placement);
  if (hits(frame, rects)) {
    if (active) {
      context.globalAlpha = 0.08;
      context.fillStyle = color;
      context.fillRect(frame.x, frame.y, frame.width, frame.height);
      context.globalAlpha = 1;
    }
    context.lineWidth = active ? ACTIVE_LINE_WIDTH : LINE_WIDTH;
    context.strokeRect(frame.x, frame.y, frame.width, frame.height);
  }
  if (data.layers) {
    for (const shape of shapesOf(view, placement, data.layers, data.activeElement ?? null)) {
      drawShape(context, shape, data.layerColors?.[shape.layer] ?? color, rects);
    }
    return;
  }
  context.lineWidth = WINDOW_LINE_WIDTH;
  for (const window of view.windows) {
    const box = boxOf(window.bbox, placement);
    if (hits(box, rects)) context.strokeRect(box.x, box.y, box.width, box.height);
  }
};

/**
 * Рисовальщик разметки фасадов. `clear: true` - слой только с разметкой (чистит холст сам);
 * `false` - поверх другого рисовальщика того же слоя (см. `composePainters`).
 */
export const createFacadesPainter = (
  data: IFacadePaintData,
  options: { readonly clear: boolean },
): LayerPainter => ({
  paint: (context, placement, ratio, area) => {
    const rects = options.clear
      ? beginLayerPaint(context, ratio, area, MARGIN)
      : beginOverPaint(context, ratio, area);
    // Выбранный вид рисуется последним: его рамки не перекрываются соседними.
    const views = [...data.views].sort(
      (a, b) => Number(a.id === data.activeId) - Number(b.id === data.activeId),
    );
    for (const view of views) drawView(context, view, placement, data, rects);
    context.setLineDash([]);
    context.globalAlpha = 1;
    context.restore();
  },

  touches: (placement, ratio, area) => {
    const rects = visibleRects(area, ratio, MARGIN);
    return data.views.some((view) =>
      viewBoxes(view, data, placement).some((box) => hits(box, rects)),
    );
  },
});
