/**
 * Рисовальщик слоя «Расчёты» для просмотрщика (Canvas2D, ADR-0015, ADR-0051).
 *
 * Идёт тем же слоем, что геометрия CAD, и подчиняется тому же протоколу слоя (ADR-0025): полосы
 * панорамы, отсечение по охвату, `touches` не строже `paint`. Рисуется поверх уже нарисованного.
 * Толщина штриха и размер значков - в экранных пикселях, от зума не зависят; прибор с размерами
 * рисуется в масштабе листа. Подписи `mark` - только при крупном зуме и без наложений друг на друга.
 * Координаты - нормализованные от левого верхнего угла листа.
 */

import type { CalcElement, CalcPolyline } from '@quantor/api-client';

import { beginOverPaint } from '@/lib/cad/remarks-painter';
import type { SheetPlacement } from '@/lib/viewer/coordinates';
import { beginLayerPaint, boundsIntersectAny, visibleRects } from '@/lib/viewer/layer-paint';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

import type { ITenderRef } from './info';

export interface ITenderPath {
  readonly kind: CalcPolyline['kind'];
  /** Плоский список x0, y0, x1, y1, … в нормализованных координатах листа. */
  readonly points: Float64Array;
  readonly bounds: readonly [number, number, number, number];
  /** Подпись `mark`, если задана. */
  readonly label: string | null;
  readonly color: string;
  readonly ref: ITenderRef;
}

export interface ITenderMark {
  readonly type: CalcElement['type'];
  readonly x: number;
  readonly y: number;
  /** Направление оси элемента на экране (единичный вектор). */
  readonly dx: number;
  readonly dy: number;
  /** Полуразмеры корпуса прибора в долях листа; `null` - размеров нет, рисуется значок. */
  readonly half: readonly [number, number] | null;
  readonly label: string | null;
  readonly color: string;
  readonly ref: ITenderRef;
}

export interface ITenderPaintData {
  readonly paths: readonly ITenderPath[];
  readonly marks: readonly ITenderMark[];
  /** Высота листа к ширине: нормализованные расстояния по Y и X соизмеримы только с ней. */
  readonly aspect: number;
  /** Цвет выделения (токен `--accent`). */
  readonly accent: string;
  /** Подложка подписей (токен `--surface`): текст читается на любом чертеже. */
  readonly halo: string;
  /** Выбранный объект: рисуется толще и цветом выделения. */
  readonly selected: ITenderRef | null;
}

/** Толщина штриха полилинии по виду, px. */
export const LINE_WIDTHS: Readonly<Record<CalcPolyline['kind'], number>> = {
  route: 2,
  jumper: 1.5,
  riser: 2,
  leadin: 1.5,
  cable: 1,
  tray: 4,
  duct: 4,
  pipe: 2,
  box: 5,
};
const SELECTED_EXTRA_PX = 2;
const GLYPH_HALF_PX = 5;
/** Прибор в масштабе листа не мельче этого: на общем плане его ещё видно. */
export const DEVICE_MIN_HALF_PX = 1.5;
const RISER_RADIUS_PX = 4;
const SLEEVE_HALF_PX = 5;
const FONT = '600 11px system-ui, sans-serif';
const LABEL_OFFSET_PX = 7;
/** Подписи `mark` показываются, когда лист на экране шире этого, px (крупный зум). */
export const LABEL_MIN_SHEET_PX = 3500;
/** Запас отсечения на толщину штриха, значок и подпись. */
const MARGIN = 40;
/** Высота строки подписи: шрифт 11 px и обводка подложкой. */
const LABEL_HEIGHT_PX = 14;
/** Поле рамки подписи по горизонтали: половина обводки. */
const LABEL_PAD_PX = 1.5;
/** Ячейка сетки занятых мест: порядка одной подписи, поэтому проверка пересечения - у соседей. */
const CELL_WIDTH_PX = 64;
const CELL_HEIGHT_PX = LABEL_HEIGHT_PX;

interface IBox {
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly height: number;
}

const boxOf = (
  bounds: readonly [number, number, number, number],
  placement: SheetPlacement,
): readonly [number, number, number, number] => [
  placement.x + bounds[0] * placement.width,
  placement.y + bounds[1] * placement.height,
  placement.x + bounds[2] * placement.width,
  placement.y + bounds[3] * placement.height,
];

const hitsBounds = (
  bounds: readonly [number, number, number, number],
  placement: SheetPlacement,
  rects: readonly IBox[],
): boolean => {
  const [minX, minY, maxX, maxY] = boxOf(bounds, placement);
  return boundsIntersectAny(minX, minY, maxX, maxY, rects);
};

const sameObject = (ref: ITenderRef, selected: ITenderRef | null): boolean =>
  selected !== null && ref.object.data === selected.object.data;

const drawLabel = (
  context: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  color: string,
  halo: string,
): void => {
  context.font = FONT;
  context.textBaseline = 'middle';
  context.lineJoin = 'round';
  context.lineWidth = 3;
  context.strokeStyle = halo;
  context.strokeText(text, x, y);
  context.fillStyle = color;
  context.fillText(text, x, y);
};

/** Точка привязки подписи линии. */
const pathLabelAt = (path: ITenderPath, placement: SheetPlacement): readonly [number, number] => [
  placement.x + (path.points[0] ?? 0) * placement.width + LABEL_OFFSET_PX,
  placement.y + (path.points[1] ?? 0) * placement.height - LABEL_OFFSET_PX,
];

/** Полуширина и полувысота значка или корпуса прибора, px. */
const markHalf = (
  mark: ITenderMark,
  placement: SheetPlacement,
  selected: boolean,
): readonly [number, number] => {
  const grow = selected ? 1.5 : 0;
  if (!mark.half) return [GLYPH_HALF_PX + grow, GLYPH_HALF_PX + grow];
  return [
    Math.max(mark.half[0] * placement.width, DEVICE_MIN_HALF_PX) + grow,
    Math.max(mark.half[1] * placement.height, DEVICE_MIN_HALF_PX) + grow,
  ];
};

const markLabelAt = (
  mark: ITenderMark,
  placement: SheetPlacement,
  selected: boolean,
): readonly [number, number] => [
  placement.x + mark.x * placement.width + markHalf(mark, placement, selected)[0] + 3,
  placement.y + mark.y * placement.height,
];

type Labeled = ITenderPath | ITenderMark;

interface ILabelBox {
  readonly x0: number;
  readonly y0: number;
  readonly x1: number;
  readonly y1: number;
}

/**
 * Какие подписи рисовать при этом масштабе: без пересечения рамок, в порядке «выбранный объект,
 * приборы, линии». Считается по всему листу в его собственных координатах (смещение камеры не
 * участвует), поэтому частичная перерисовка даёт тот же набор и подписи при панораме не мигают.
 * Стоимость линейна по числу подписей: занятые места лежат в сетке ячеек.
 * `repeatGap` > 0 - одинаковый текст ближе этого расстояния не повторяется.
 */
const layoutLabels = (
  context: CanvasRenderingContext2D,
  data: ITenderPaintData,
  sheet: SheetPlacement,
  repeatGap: number,
): ReadonlySet<Labeled> => {
  const shown = new Set<Labeled>();
  const taken = new Map<string, ILabelBox[]>();
  const repeats = new Map<string, (readonly [number, number])[]>();
  const widths = new Map<string, number>();
  context.font = FONT;

  const repeated = (text: string, x: number, y: number): boolean => {
    if (repeatGap <= 0) return false;
    const column = Math.floor(x / repeatGap);
    const row = Math.floor(y / repeatGap);
    for (let dx = -1; dx <= 1; dx += 1) {
      for (let dy = -1; dy <= 1; dy += 1) {
        const near = repeats.get(`${column + dx}:${row + dy}:${text}`) ?? [];
        if (near.some(([ax, ay]) => Math.hypot(ax - x, ay - y) < repeatGap)) return true;
      }
    }
    const key = `${column}:${row}:${text}`;
    repeats.set(key, [...(repeats.get(key) ?? []), [x, y]]);
    return false;
  };

  const place = (item: Labeled, text: string, [x, y]: readonly [number, number]): void => {
    let width = widths.get(text);
    if (width === undefined) {
      width = context.measureText(text).width;
      widths.set(text, width);
    }
    const box: ILabelBox = {
      x0: x - LABEL_PAD_PX,
      y0: y - LABEL_HEIGHT_PX / 2,
      x1: x + width + LABEL_PAD_PX,
      y1: y + LABEL_HEIGHT_PX / 2,
    };
    const cells: string[] = [];
    const lastColumn = Math.floor(box.x1 / CELL_WIDTH_PX);
    const lastRow = Math.floor(box.y1 / CELL_HEIGHT_PX);
    for (let column = Math.floor(box.x0 / CELL_WIDTH_PX); column <= lastColumn; column += 1) {
      for (let row = Math.floor(box.y0 / CELL_HEIGHT_PX); row <= lastRow; row += 1) {
        cells.push(`${column}:${row}`);
      }
    }
    const overlaps = cells.some((cell) =>
      (taken.get(cell) ?? []).some(
        (other) => box.x0 < other.x1 && box.x1 > other.x0 && box.y0 < other.y1 && box.y1 > other.y0,
      ),
    );
    if (overlaps || repeated(text, x, y)) return;
    for (const cell of cells) {
      const list = taken.get(cell);
      if (list) list.push(box);
      else taken.set(cell, [box]);
    }
    shown.add(item);
  };

  const placeMark = (mark: ITenderMark, selected: boolean): void => {
    if (mark.label !== null) place(mark, mark.label, markLabelAt(mark, sheet, selected));
  };
  const placePath = (path: ITenderPath): void => {
    if (path.label !== null) place(path, path.label, pathLabelAt(path, sheet));
  };
  for (const mark of data.marks) if (sameObject(mark.ref, data.selected)) placeMark(mark, true);
  for (const path of data.paths) if (sameObject(path.ref, data.selected)) placePath(path);
  for (const mark of data.marks) if (!sameObject(mark.ref, data.selected)) placeMark(mark, false);
  for (const path of data.paths) if (!sameObject(path.ref, data.selected)) placePath(path);
  return shown;
};

const drawPath = (
  context: CanvasRenderingContext2D,
  path: ITenderPath,
  placement: SheetPlacement,
  data: ITenderPaintData,
  labels: ReadonlySet<Labeled>,
): void => {
  const selected = sameObject(path.ref, data.selected);
  const color = selected ? data.accent : path.color;
  const { points } = path;
  const count = points.length / 2;
  const px = (index: number): number => placement.x + (points[index * 2] ?? 0) * placement.width;
  const py = (index: number): number =>
    placement.y + (points[index * 2 + 1] ?? 0) * placement.height;
  const width = LINE_WIDTHS[path.kind] + (selected ? SELECTED_EXTRA_PX : 0);

  // Все вершины в одной точке плана (стояк): круг, а не штрих нулевой длины.
  let flat = true;
  for (let index = 1; index < count && flat; index += 1) {
    flat = Math.abs(px(index) - px(0)) < 0.5 && Math.abs(py(index) - py(0)) < 0.5;
  }
  context.strokeStyle = color;
  context.fillStyle = color;
  context.lineWidth = width;
  context.lineJoin = 'round';
  context.lineCap =
    path.kind === 'tray' || path.kind === 'duct' || path.kind === 'box' ? 'butt' : 'round';
  if (flat || path.kind === 'riser') {
    context.beginPath();
    context.arc(px(0), py(0), RISER_RADIUS_PX + (selected ? 1 : 0), 0, Math.PI * 2);
    context.globalAlpha = 0.35;
    context.fill();
    context.globalAlpha = 1;
    context.stroke();
  }
  if (!flat) {
    context.beginPath();
    context.moveTo(px(0), py(0));
    for (let index = 1; index < count; index += 1) context.lineTo(px(index), py(index));
    context.stroke();
  }
  if (labels.has(path) && path.label !== null) {
    const [x, y] = pathLabelAt(path, placement);
    drawLabel(context, path.label, x, y, color, data.halo);
  }
};

const drawMark = (
  context: CanvasRenderingContext2D,
  mark: ITenderMark,
  placement: SheetPlacement,
  data: ITenderPaintData,
  labels: ReadonlySet<Labeled>,
): void => {
  const selected = sameObject(mark.ref, data.selected);
  const color = selected ? data.accent : mark.color;
  const x = placement.x + mark.x * placement.width;
  const y = placement.y + mark.y * placement.height;
  const half = GLYPH_HALF_PX + (selected ? 1.5 : 0);
  const [halfX, halfY] = markHalf(mark, placement, selected);
  context.strokeStyle = color;
  context.fillStyle = color;
  context.lineWidth = selected ? 2.5 : mark.half ? 1 : 1.5;
  context.lineCap = 'round';
  context.lineJoin = 'miter';
  context.beginPath();
  if (mark.type === 'terminal' || mark.type === 'equipment') {
    context.rect(x - halfX, y - halfY, halfX * 2, halfY * 2);
    context.globalAlpha = 0.35;
    context.fill();
    context.globalAlpha = 1;
  } else if (mark.type === 'valve' || mark.type === 'fitting') {
    context.moveTo(x, y - half);
    context.lineTo(x + half, y);
    context.lineTo(x, y + half);
    context.lineTo(x - half, y);
    context.closePath();
    if (mark.type === 'valve') {
      context.globalAlpha = 0.35;
      context.fill();
      context.globalAlpha = 1;
    }
  } else {
    // Гильза: короткий штрих поперёк оси.
    context.moveTo(x - mark.dy * SLEEVE_HALF_PX, y + mark.dx * SLEEVE_HALF_PX);
    context.lineTo(x + mark.dy * SLEEVE_HALF_PX, y - mark.dx * SLEEVE_HALF_PX);
  }
  context.stroke();
  if (labels.has(mark) && mark.label !== null) {
    const [labelX, labelY] = markLabelAt(mark, placement, selected);
    drawLabel(context, mark.label, labelX, labelY, color, data.halo);
  }
};

const markBounds = (mark: ITenderMark): readonly [number, number, number, number] => {
  const [halfX, halfY] = mark.half ?? [0, 0];
  return [mark.x - halfX, mark.y - halfY, mark.x + halfX, mark.y + halfY];
};

/**
 * Рисовальщик слоя «Расчёты». `clear: true` - слой только с расчётами (чистит холст сам); `false` -
 * поверх других рисовальщиков того же слоя (см. `composePainters`). `repeatGapPx` - не повторять
 * одинаковую подпись ближе этого расстояния.
 */
export const createTenderPainter = (
  data: ITenderPaintData,
  options: { readonly clear: boolean; readonly repeatGapPx?: number },
): LayerPainter => {
  // Отбор подписей зависит только от размера листа на экране: считается раз на масштаб.
  let cached: { readonly key: string; readonly labels: ReadonlySet<Labeled> } | null = null;
  const labelsFor = (
    context: CanvasRenderingContext2D,
    placement: SheetPlacement,
  ): ReadonlySet<Labeled> => {
    if (placement.width < LABEL_MIN_SHEET_PX) return new Set<Labeled>();
    const key = `${placement.width}:${placement.height}`;
    if (cached?.key !== key) {
      const sheet = { ...placement, x: 0, y: 0 };
      cached = { key, labels: layoutLabels(context, data, sheet, options.repeatGapPx ?? 0) };
    }
    return cached.labels;
  };
  return {
    paint: (context, placement, ratio, area) => {
      const rects = options.clear
        ? beginLayerPaint(context, ratio, area, MARGIN)
        : beginOverPaint(context, ratio, area);
      const labels = labelsFor(context, placement);
      // Выбранный объект рисуется последним: он не прячется под соседями.
      const late: (() => void)[] = [];
      for (const path of data.paths) {
        if (!hitsBounds(path.bounds, placement, rects)) continue;
        if (sameObject(path.ref, data.selected))
          late.push(() => drawPath(context, path, placement, data, labels));
        else drawPath(context, path, placement, data, labels);
      }
      for (const mark of data.marks) {
        if (!hitsBounds(markBounds(mark), placement, rects)) continue;
        if (sameObject(mark.ref, data.selected))
          late.push(() => drawMark(context, mark, placement, data, labels));
        else drawMark(context, mark, placement, data, labels);
      }
      for (const draw of late) draw();
      context.restore();
    },

    touches: (placement, ratio, area) => {
      const rects = visibleRects(area, ratio, MARGIN);
      return (
        data.paths.some((path) => hitsBounds(path.bounds, placement, rects)) ||
        data.marks.some((mark) => hitsBounds(markBounds(mark), placement, rects))
      );
    },
  };
};

const segmentDistance = (
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number,
): number => {
  const abx = bx - ax;
  const aby = by - ay;
  const lengthSq = abx * abx + aby * aby;
  const t =
    lengthSq === 0 ? 0 : Math.max(0, Math.min(1, ((px - ax) * abx + (py - ay) * aby) / lengthSq));
  return Math.hypot(px - (ax + t * abx), py - (ay + t * aby));
};

/**
 * Объект расчёта под точкой листа (нормализованные координаты); допуск `tolerance` - в долях ширины
 * листа. Значок прибора и арматуры главнее линии под ним; из нескольких - ближайший. `null` - пусто.
 */
export const hitTender = (
  data: ITenderPaintData,
  point: { readonly x: number; readonly y: number },
  tolerance: number,
): ITenderRef | null => {
  const { aspect } = data;
  let best: ITenderRef | null = null;
  let bestDistance = tolerance;
  let bestCenter = Number.POSITIVE_INFINITY;
  for (const mark of data.marks) {
    // До корпуса прибора, а не до центра: внутри крупного щита расстояние нулевое.
    const [halfX, halfY] = mark.half ?? [0, 0];
    const dx = Math.abs(point.x - mark.x);
    const dy = Math.abs(point.y - mark.y);
    const distance = Math.hypot(Math.max(dx - halfX, 0), Math.max(dy - halfY, 0) * aspect);
    const center = Math.hypot(dx, dy * aspect);
    if (distance < bestDistance || (distance === bestDistance && center < bestCenter)) {
      bestDistance = distance;
      bestCenter = center;
      best = mark.ref;
    }
  }
  if (best !== null) return best;
  for (const path of data.paths) {
    const [minX, minY, maxX, maxY] = path.bounds;
    if (
      point.x < minX - tolerance ||
      point.x > maxX + tolerance ||
      point.y < minY - tolerance / aspect ||
      point.y > maxY + tolerance / aspect
    ) {
      continue;
    }
    const { points } = path;
    const count = points.length / 2;
    for (let index = 0; index < count; index += 1) {
      const ax = points[index * 2] ?? 0;
      const ay = (points[index * 2 + 1] ?? 0) * aspect;
      const next = Math.min(index + 1, count - 1);
      const bx = points[next * 2] ?? 0;
      const by = (points[next * 2 + 1] ?? 0) * aspect;
      const distance = segmentDistance(point.x, point.y * aspect, ax, ay, bx, by);
      if (distance <= bestDistance) {
        bestDistance = distance;
        best = path.ref;
      }
    }
  }
  return best;
};
