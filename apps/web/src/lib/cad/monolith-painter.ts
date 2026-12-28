/**
 * Рисовальщик полистовых масок монолита КР (`cad_monolith_sheets`) для просмотрщика
 * (Canvas2D, ADR-0015).
 *
 * Маски накладываются поверх открытого листа PDF в нормализованных координатах `0..1`
 * визуально повёрнутой страницы. Поддерживает протокол полос панорамирования (ADR-0025):
 * отсечение по охвату полигона и `touches` не строже `paint`.
 *
 * Многоугольники с внутренними кольцами (`polygon[0]` — внешний контур, `polygon[1:]` — отверстия)
 * заливаются с правилом `evenodd`, чтобы проёмы вырезались из заливки плиты, а сами проёмы
 * (`slab_hole`) рисуются поверх фиолетовым контуром и заливкой.
 */

import type { CadMonolithMaskElementRead, CadMonolithSheetMasksRead } from '@quantor/api-client';

import type { SheetPlacement } from '@/lib/viewer/coordinates';
import { beginLayerPaint, boundsIntersectAny, visibleRects } from '@/lib/viewer/layer-paint';
import type { PixelRect } from '@/lib/viewer/layer-paint';
import { maskReview } from '@/lib/viewer/mask-review';
import { GridIndex } from '@/lib/viewer/spatial-index';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

import { beginOverPaint } from './remarks-painter';
import {
  drawStairCaption,
  STAIR_HOLE_CAPTION,
  STAIR_ZONE_CAPTION,
  stairHoleIds,
} from './stair-captions';

export type MonolithLayerKey =
  | 'axes'
  | 'plan_roi'
  | 'slab'
  | 'slab_hole'
  | 'shaft_review'
  | 'wall'
  | 'column'
  | 'beam'
  | 'other'
  | 'zone'
  | 'capital'
  | 'review'
  | 'vertical_review'
  | 'stair_review'
  | 'unresolved_zone'
  | 'depth_label'
  | 'vertical';

export interface IMonolithLayerStyle {
  readonly key: MonolithLayerKey;
  readonly label: string;
  readonly fill: string;
  readonly stroke: string;
  readonly swatch: string;
}

export const OPENING_REVIEW_LAYER = {
  key: 'shaft_review',
  label: 'Возможные проёмы',
  fill: 'rgba(255, 202, 40, 0.55)',
  stroke: '#a16207',
  swatch: '#d99a00',
} as const;

/**
 * Плиты, стены и вертикали - цвета материалов `--cad-construction-*`, как у контуров листа: холст рисует по бумаге
 * листа, поэтому значения записаны здесь, а их совпадение с токенами проверяет тест.
 * Заливка плиты на белой бумаге даёт ровно цвет плиты в 3D (`--site-tower`); стены, колонны и вертикали одного цвета,
 * как в 3D, от плиты их отделяет тёмный контур монолита.
 *
 * Порядок отрисовки слоёв: координатная база и область плана, затем плиты снизу, проёмы, стены и колонны поверх.
 */
export const MONOLITH_LAYERS: readonly IMonolithLayerStyle[] = [
  {
    key: 'axes',
    label: 'Оси',
    fill: 'rgba(14, 165, 233, 0.14)',
    stroke: '#0284c7',
    swatch: '#0284c7',
  },
  {
    key: 'plan_roi',
    label: 'Область плана',
    fill: 'rgba(16, 185, 129, 0.06)',
    stroke: '#0d9488',
    swatch: '#0d9488',
  },
  {
    key: 'slab',
    label: 'Плиты',
    fill: 'rgba(91, 131, 167, 0.42)',
    stroke: '#5b83a7',
    swatch: '#bacbda',
  },
  {
    key: 'slab_hole',
    label: 'Проёмы',
    fill: 'rgba(101, 89, 199, 0.65)',
    stroke: '#6559c7',
    swatch: '#6559c7',
  },
  OPENING_REVIEW_LAYER,
  {
    key: 'wall',
    label: 'Стены',
    fill: 'rgba(105, 127, 145, 0.70)',
    stroke: '#1f4e73',
    swatch: '#697f91',
  },
  {
    key: 'column',
    label: 'Колонны',
    fill: 'rgba(105, 127, 145, 0.70)',
    stroke: '#1f4e73',
    swatch: '#697f91',
  },
  {
    key: 'beam',
    label: 'Балки',
    fill: 'rgba(77, 124, 15, 0.40)',
    stroke: '#4d7c0f',
    swatch: '#4d7c0f',
  },
  {
    key: 'zone',
    label: 'Зоны толщины',
    fill: 'rgba(8,145,178,0.28)',
    stroke: '#0891b2',
    swatch: '#0891b2',
  },
  {
    key: 'capital',
    label: 'Капители',
    fill: 'rgba(219,39,119,0.25)',
    stroke: '#db2777',
    swatch: '#db2777',
  },
  {
    key: 'vertical',
    label: 'Стены и колонны',
    fill: 'rgba(105, 127, 145, 0.70)',
    stroke: '#1f4e73',
    swatch: '#697f91',
  },
  {
    key: 'vertical_review',
    label: 'Стены и колонны на проверку',
    fill: 'rgba(105, 127, 145, 0.25)',
    stroke: '#b45309',
    swatch: '#b45309',
  },
  {
    key: 'stair_review',
    label: 'Лестницы на проверку',
    fill: 'rgba(20,184,166,0.28)',
    stroke: '#00796b',
    swatch: '#00796b',
  },
  {
    key: 'review',
    label: 'Спорные фрагменты',
    fill: 'rgba(245,158,11,0.36)',
    stroke: '#b45309',
    swatch: '#b45309',
  },
  {
    key: 'unresolved_zone',
    label: 'Зоны на проверку',
    fill: 'rgba(244,63,94,0.25)',
    stroke: '#e11d48',
    swatch: '#e11d48',
  },
  {
    key: 'depth_label',
    label: 'Марки толщины',
    fill: 'rgba(6,182,212,0.12)',
    stroke: '#0e7490',
    swatch: '#0e7490',
  },
  {
    key: 'other',
    label: 'Прочие',
    fill: 'rgba(16, 185, 129, 0.40)',
    stroke: '#059669',
    swatch: '#059669',
  },
];

export const DEFAULT_MONOLITH_VISIBLE_LAYERS: Readonly<Record<MonolithLayerKey, boolean>> = {
  axes: true,
  plan_roi: true,
  slab: true,
  slab_hole: true,
  shaft_review: true,
  wall: true,
  column: true,
  beam: true,
  vertical: true,
  vertical_review: true,
  stair_review: true,
  zone: false,
  capital: true,
  review: false,
  unresolved_zone: false,
  depth_label: false,
  other: true,
};

export interface IMonolithPaintData {
  readonly masks: CadMonolithSheetMasksRead;
  readonly visibleLayers: Readonly<Record<MonolithLayerKey, boolean>>;
}

const LINE_WIDTH = 1.5;
/** Запас отсечения на толщину штриха. */
const MARGIN = 4;
/** Вылет линий осей за область окна плана в пунктах MediaBox. */
const AXIS_EXTEND_PT = 18;
/** Максимальный радиус кружка подписи оси (px). */
const AXIS_BUBBLE_MAX_RADIUS = 10;
/** Минимальная ширина листа на экране для отрисовки кружков подписей осей. */
const AXIS_LABEL_MIN_WIDTH = 200;

/** Слой проверки PDF. Сам элемент остаётся review, в геометрию 3D не переходит. */
export const maskLayer = (el: CadMonolithMaskElementRead): MonolithLayerKey =>
  el.element_class === 'review' &&
  el.details?.origin === 'vertical' &&
  el.details.reason === 'outside_grid'
    ? 'vertical_review'
    : classifyMonolithLayer(el.element_class);

export const classifyMonolithLayer = (elementClass: string): MonolithLayerKey => {
  const normalized = elementClass.trim().toLowerCase();
  switch (normalized) {
    case 'vertical':
    case 'shaft_review':
    case 'stair_review':
    case 'zone':
    case 'unresolved_zone':
    case 'capital':
    case 'beam':
    case 'depth_label':
      return normalized;
    case 'core_candidate':
      return 'wall';
    case 'frame':
    case 'stairs':
    case 'perimeter_review':
    case 'review':
      return 'review';
  }
  if (normalized === 'slab_hole' || normalized.includes('hole') || normalized.includes('opening')) {
    return 'slab_hole';
  }
  if (normalized === 'slab' || normalized === 'foundation' || normalized.includes('slab')) {
    return 'slab';
  }
  if (normalized === 'column' || normalized === 'pillar' || normalized.includes('column')) {
    return 'column';
  }
  if (normalized === 'wall' || normalized === 'core' || normalized.includes('wall')) {
    return 'wall';
  }
  return 'other';
};

/**
 * Переводит точку `(x, y)` из MediaBox (`polygons_pt`) в нормализованные координаты `(u, v)`
 * в `[0, 1] x [0, 1]` визуально повёрнутой страницы PDF размером `page_size_pt = [W, H]`.
 */
export const normalizeMonolithPoint = (
  x: number,
  y: number,
  pageWidth: number,
  pageHeight: number,
  rotation: number,
): readonly [number, number] => {
  const normalizedRot = ((rotation % 360) + 360) % 360;
  if (normalizedRot === 90) {
    return [(pageWidth - y) / pageWidth, x / pageHeight];
  }
  if (normalizedRot === 180) {
    return [(pageWidth - x) / pageWidth, (pageHeight - y) / pageHeight];
  }
  if (normalizedRot === 270) {
    return [y / pageWidth, (pageHeight - x) / pageHeight];
  }
  return [x / pageWidth, y / pageHeight];
};

type NormBounds = readonly [number, number, number, number];

export interface INormalizedPolygon {
  /** Кольца многоугольника в нормализованных координатах: `[u0, v0, u1, v1, ...]`. */
  readonly rings: readonly (readonly number[])[];
  /** Охват `[minU, minV, maxU, maxV]`. */
  readonly bounds: NormBounds;
}

interface IPreparedLayer {
  readonly kind?: string;
  readonly dashed?: boolean;
  readonly style: Pick<IMonolithLayerStyle, 'fill' | 'stroke'>;
  readonly polygons: readonly INormalizedPolygon[];
}

interface IPreparedPlanRoi {
  /** Прямоугольник области плана в нормализованных координатах повёрнутой страницы `[u0, v0, u1, v1]`. */
  readonly bounds: NormBounds;
}

interface IPreparedAxisLine {
  readonly label: string;
  readonly paired?: boolean;
  readonly u0: number;
  readonly v0: number;
  readonly u1: number;
  readonly v1: number;
  readonly bounds: NormBounds;
}

interface IPreparedDepthBox {
  readonly bounds: NormBounds;
  readonly dashed?: boolean;
}

interface IPreparedDepthGroup {
  readonly index: number;
  readonly label: string;
  readonly color: string;
  readonly bounds: NormBounds;
  readonly boxes: readonly IPreparedDepthBox[];
}

const DEPTH_GROUP_COLORS = ['#0e7490', '#c2410c', '#6d28d9', '#047857'] as const;

const prepareLayers = (data: IMonolithPaintData): readonly IPreparedLayer[] => {
  const { masks, visibleLayers } = data;
  const pageWidth = masks.page_size_pt[0] ?? 0;
  const pageHeight = masks.page_size_pt[1] ?? 0;
  if (pageWidth <= 0 || pageHeight <= 0) return [];

  const buckets: Record<MonolithLayerKey, INormalizedPolygon[]> = {
    axes: [],
    plan_roi: [],
    slab: [],
    slab_hole: [],
    shaft_review: [],
    wall: [],
    column: [],
    beam: [],
    vertical: [],
    vertical_review: [],
    stair_review: [],
    zone: [],
    capital: [],
    review: [],
    unresolved_zone: [],
    depth_label: [],
    other: [],
  };

  const mixed: INormalizedPolygon[] = [];
  const partial: INormalizedPolygon[] = [];
  const flights: INormalizedPolygon[] = [];
  for (const element of masks.elements) {
    const layerKey = maskLayer(element);
    if (!visibleLayers[layerKey]) continue;

    for (const polygon of element.polygons_pt) {
      const rings: number[][] = [];
      let minU = Infinity;
      let minV = Infinity;
      let maxU = -Infinity;
      let maxV = -Infinity;

      for (const ring of polygon) {
        if (ring.length < 2) continue;
        const coords: number[] = [];
        for (const pt of ring) {
          if (pt.length < 2) continue;
          const [u, v] = normalizeMonolithPoint(
            pt[0] ?? 0,
            pt[1] ?? 0,
            pageWidth,
            pageHeight,
            masks.rotation,
          );
          coords.push(u, v);
          if (u < minU) minU = u;
          if (v < minV) minV = v;
          if (u > maxU) maxU = u;
          if (v > maxV) maxV = v;
        }
        if (coords.length >= 4) {
          rings.push(coords);
        }
      }

      if (rings.length > 0 && Number.isFinite(minU)) {
        const reason = element.details?.reason;
        const opening = layerKey === 'shaft_review' && element.details?.opening_review;
        let bucket = buckets[layerKey];
        if (opening === 'partial') bucket = partial;
        else if (opening === 'stairs') bucket = flights;
        else if (reason === 'mixed_overlay' || reason === 'missing_opening') bucket = mixed;
        bucket.push({
          rings,
          bounds: [minU, minV, maxU, maxV],
        });
      }
    }
  }

  const prepared: IPreparedLayer[] = [];
  for (const style of MONOLITH_LAYERS) {
    if (style.key === 'review' && mixed.length) {
      prepared.push({ style, kind: 'mixed_overlay', polygons: mixed });
    }
    if (style.key === 'shaft_review') {
      if (partial.length)
        prepared.push({
          kind: style.key,
          dashed: true,
          style: { fill: 'rgba(255, 202, 40, 0.30)', stroke: '#92400e' },
          polygons: partial,
        });
      if (flights.length)
        prepared.push({
          kind: style.key,
          dashed: true,
          style: { fill: 'rgba(20, 184, 166, 0.30)', stroke: '#00796b' },
          polygons: flights,
        });
    }
    const polygons = buckets[style.key];
    if (polygons.length > 0) {
      prepared.push({
        style,
        polygons,
        kind: style.key,
        dashed: style.key === 'vertical_review' || style.key === 'stair_review',
      });
    }
  }
  return prepared;
};

const preparePlanRois = (data: IMonolithPaintData): readonly IPreparedPlanRoi[] => {
  const { masks, visibleLayers } = data;
  if (!visibleLayers.plan_roi) return [];
  const regions = masks.plan_regions_norm;
  if (!regions || regions.length === 0) return [];

  const result: IPreparedPlanRoi[] = [];
  for (const region of regions) {
    if (region.length < 4) continue;
    const rawU0 = region[0];
    const rawV0 = region[1];
    const rawU1 = region[2];
    const rawV1 = region[3];
    if (
      rawU0 === undefined ||
      rawV0 === undefined ||
      rawU1 === undefined ||
      rawV1 === undefined ||
      !Number.isFinite(rawU0) ||
      !Number.isFinite(rawV0) ||
      !Number.isFinite(rawU1) ||
      !Number.isFinite(rawV1)
    ) {
      continue;
    }
    const minU = Math.min(rawU0, rawU1);
    const maxU = Math.max(rawU0, rawU1);
    const minV = Math.min(rawV0, rawV1);
    const maxV = Math.max(rawV0, rawV1);
    if (maxU <= minU || maxV <= minV) continue;
    result.push({ bounds: [minU, minV, maxU, maxV] });
  }
  return result;
};

const clamp = (value: number, min: number, max: number): number =>
  Math.min(max, Math.max(min, value));

const finiteValues = (record: Readonly<Record<string, number>> | undefined): readonly number[] => {
  if (!record) return [];
  return Object.values(record).filter((value) => Number.isFinite(value));
};

const axisReach = (entries: readonly (readonly [string, number])[]): [number, number] => {
  const values = entries.map(([, value]) => value);
  return [Math.min(...values) - AXIS_EXTEND_PT, Math.max(...values) + AXIS_EXTEND_PT];
};

/** Пункты листа → оси сетки с наклоном tiltDeg, как `ray_grid.turn` в движке. */
export const pageToTiltedPoint = (x: number, y: number, tiltDeg: number): [number, number] => {
  if (!tiltDeg) return [x, y];
  const angle = (tiltDeg * Math.PI) / 180;
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return [x * cos + y * sin, y * cos - x * sin];
};

/** Точка в осях наклонной сетки → пункты листа. */
const tiltedToPagePoint = (x: number, y: number, tiltDeg: number): [number, number] =>
  pageToTiltedPoint(x, y, -tiltDeg);

/** Часть наклонного отрезка внутри рамки вида. */
const clipSegment = (
  [x0, y0, x1, y1]: readonly [number, number, number, number],
  [left, top, right, bottom]: NormBounds,
): [number, number, number, number] | null => {
  let from = 0;
  let to = 1;
  const dx = x1 - x0;
  const dy = y1 - y0;
  for (const [step, room] of [
    [-dx, x0 - left],
    [dx, right - x0],
    [-dy, y0 - top],
    [dy, bottom - y0],
  ] as const) {
    if (step === 0) {
      if (room < 0) return null;
    } else if (step < 0) from = Math.max(from, room / step);
    else to = Math.min(to, room / step);
  }
  return from < to ? [x0 + from * dx, y0 + from * dy, x0 + to * dx, y0 + to * dy] : null;
};

const prepareGrid = (
  masks: CadMonolithSheetMasksRead,
  roi?: NormBounds,
): readonly IPreparedAxisLine[] => {
  if (!masks.axes) return [];

  const pageWidth = masks.page_size_pt[0] ?? 0;
  const pageHeight = masks.page_size_pt[1] ?? 0;
  if (pageWidth <= 0 || pageHeight <= 0) return [];

  const xEntries = Object.entries(masks.axes.x_pt ?? {}).filter(([, val]) => Number.isFinite(val));
  const yEntries = Object.entries(masks.axes.y_pt ?? {}).filter(([, val]) => Number.isFinite(val));
  if (xEntries.length === 0 && yEntries.length === 0) return [];

  const normalizedRot = ((masks.rotation % 360) + 360) % 360;
  const mediaW = normalizedRot === 90 || normalizedRot === 270 ? pageHeight : pageWidth;
  const mediaH = normalizedRot === 90 || normalizedRot === 270 ? pageWidth : pageHeight;

  const axesRot = (((masks.axes.rotation_deg ?? 0) % 360) + 360) % 360;
  const isAxesRot90 = axesRot === 90 || axesRot === 270;

  const tilt = masks.axes.tilt_deg ?? 0;
  if (tilt && (xEntries.length === 0 || yEntries.length === 0)) return [];

  let wx0 = 0;
  let wy0 = 0;
  let wx1 = mediaW;
  let wy1 = mediaH;

  const win = roi ? null : masks.window_pt;
  const hasValidWindow =
    win !== null &&
    win.length === 4 &&
    win[0] !== undefined &&
    win[1] !== undefined &&
    win[2] !== undefined &&
    win[3] !== undefined &&
    Number.isFinite(win[0]) &&
    Number.isFinite(win[1]) &&
    Number.isFinite(win[2]) &&
    Number.isFinite(win[3]) &&
    win[2] > win[0] &&
    win[3] > win[1];

  if (hasValidWindow && win) {
    wx0 = clamp((win[0] ?? 0) - AXIS_EXTEND_PT, 0, mediaW);
    wy0 = clamp((win[1] ?? 0) - AXIS_EXTEND_PT, 0, mediaH);
    wx1 = clamp((win[2] ?? mediaW) + AXIS_EXTEND_PT, 0, mediaW);
    wy1 = clamp((win[3] ?? mediaH) + AXIS_EXTEND_PT, 0, mediaH);
  } else {
    const mediaXValues = isAxesRot90
      ? finiteValues(masks.axes.y_pt)
      : finiteValues(masks.axes.x_pt);
    const mediaYValues = isAxesRot90
      ? finiteValues(masks.axes.x_pt)
      : finiteValues(masks.axes.y_pt);

    if (mediaXValues.length >= 2) {
      const minX = Math.min(...mediaXValues);
      const maxX = Math.max(...mediaXValues);
      if (maxX > minX) {
        wx0 = clamp(minX - AXIS_EXTEND_PT, 0, mediaW);
        wx1 = clamp(maxX + AXIS_EXTEND_PT, 0, mediaW);
      }
    }
    if (mediaYValues.length >= 2) {
      const minY = Math.min(...mediaYValues);
      const maxY = Math.max(...mediaYValues);
      if (maxY > minY) {
        wy0 = clamp(minY - AXIS_EXTEND_PT, 0, mediaH);
        wy1 = clamp(maxY + AXIS_EXTEND_PT, 0, mediaH);
      }
    }
  }

  if (tilt) {
    // Границы листа в повёрнутых осях не действуют: линия идёт от крайней до крайней оси.
    [wx0, wx1] = axisReach(xEntries);
    [wy0, wy1] = axisReach(yEntries);
  }

  const lines: IPreparedAxisLine[] = [];
  const pushSegment = (label: string, x0: number, y0: number, x1: number, y1: number): void => {
    const start = tiltedToPagePoint(x0, y0, tilt);
    const end = tiltedToPagePoint(x1, y1, tilt);
    let [u0, v0] = normalizeMonolithPoint(...start, pageWidth, pageHeight, masks.rotation);
    let [u1, v1] = normalizeMonolithPoint(...end, pageWidth, pageHeight, masks.rotation);
    if (roi && tilt) {
      const clipped = clipSegment([u0, v0, u1, v1], roi);
      if (!clipped) return;
      [u0, v0, u1, v1] = clipped;
    } else if (roi) {
      const [left, top, right, bottom] = roi;
      if (
        Math.max(u0, u1) < left ||
        Math.min(u0, u1) > right ||
        Math.max(v0, v1) < top ||
        Math.min(v0, v1) > bottom
      )
        return;
      u0 = clamp(u0, left, right);
      u1 = clamp(u1, left, right);
      v0 = clamp(v0, top, bottom);
      v1 = clamp(v1, top, bottom);
      if (u0 === u1 && v0 === v1) return;
    }
    lines.push({
      label,
      u0,
      v0,
      u1,
      v1,
      bounds: [Math.min(u0, u1), Math.min(v0, v1), Math.max(u0, u1), Math.max(v0, v1)],
    });
  };

  // Ориентация осей по cad_monolith/axes.py:
  // при rotation_deg=90 x_pt — горизонтальные линии MediaBox (y = val), y_pt — вертикальные (x = val);
  // при rotation_deg=0 x_pt — вертикальные линии MediaBox (x = val), y_pt — горизонтальные (y = val).
  for (const [label, val] of xEntries) {
    if (isAxesRot90) {
      pushSegment(label, wx0, val, wx1, val);
    } else {
      pushSegment(label, val, wy0, val, wy1);
    }
  }
  for (const [label, val] of yEntries) {
    if (isAxesRot90) {
      pushSegment(label, val, wy0, val, wy1);
    } else {
      pushSegment(label, wx0, val, wx1, val);
    }
  }

  return lines;
};

/**
 * Сетки видов для показа. Единственный вид, чья сетка не имеет ни одной общей оси
 * с подтверждённой сеткой листа, прочитан по схеме-ключу: берётся сетка листа.
 */
export const viewGrids = (
  masks: CadMonolithSheetMasksRead,
): NonNullable<CadMonolithSheetMasksRead['region_grids']> => {
  const grids = masks.region_grids ?? [];
  const sheet = masks.axes;
  const view = grids.length === 1 ? grids[0]?.axes : null;
  if (!sheet || !view || !masks.scale_confirmed) return grids;
  const own = new Set([...Object.keys(sheet.x_pt ?? {}), ...Object.keys(sheet.y_pt ?? {})]);
  const labels = [...Object.keys(view.x_pt ?? {}), ...Object.keys(view.y_pt ?? {})];
  return own.size > 0 && !labels.some((label) => own.has(label)) ? [] : grids;
};

export const pdfAxisSpans = (masks: CadMonolithSheetMasksRead) => {
  // Выносы из исходного PDF уже в координатах видимой страницы. Они заменяют
  // короткую линию только в своём виде, не объединяя координаты корпусов.
  const spans = new Map<number, Map<string, IPreparedAxisLine>>();
  const grids = viewGrids(masks);
  if (!grids.length) return spans;
  for (const { roi, label, start, end, paired } of masks.axis_spans ?? []) {
    const bounds = masks.plan_regions_norm?.[roi - 1];
    if (!bounds || !grids.some((g) => g.roi === roi && g.axes)) continue;
    const [left, top, right, bottom] = bounds;
    if (
      left === undefined ||
      top === undefined ||
      right === undefined ||
      bottom === undefined ||
      ![start, end].every(([x, y]) => left <= x && x <= right && top <= y && y <= bottom)
    )
      continue;
    const [u0, v0] = start;
    const [u1, v1] = end;
    const lines = spans.get(roi) ?? new Map<string, IPreparedAxisLine>();
    lines.set(label, {
      label,
      paired,
      u0,
      v0,
      u1,
      v1,
      bounds: [Math.min(u0, u1), Math.min(v0, v1), Math.max(u0, u1), Math.max(v0, v1)],
    });
    spans.set(roi, lines);
  }
  return spans;
};

export const monolithAxisLines = (
  masks: CadMonolithSheetMasksRead,
): readonly IPreparedAxisLine[] => {
  const grids = viewGrids(masks);
  if (!grids.length) return prepareGrid(masks);
  const spans = pdfAxisSpans(masks);
  const local = grids.flatMap(({ roi, axes }) => {
    const bounds = masks.plan_regions_norm?.[roi - 1];
    if (!axes || !bounds || bounds.length !== 4 || !bounds.every(Number.isFinite)) return [];
    const [left = 0, top = 0, right = 0, bottom = 0] = bounds;
    if (left < 0 || top < 0 || right > 1 || bottom > 1 || right <= left || bottom <= top) return [];
    return prepareGrid({ ...masks, axes }, [left, top, right, bottom]).filter(
      (line) => !spans.get(roi)?.has(line.label),
    );
  });
  return [...local, ...Array.from(spans.values()).flatMap((lines) => [...lines.values()])];
};

const prepareAxesLines = ({ masks, visibleLayers }: IMonolithPaintData) =>
  visibleLayers.axes ? monolithAxisLines(masks) : [];

const prepareDepthGroups = (masks: CadMonolithSheetMasksRead): readonly IPreparedDepthGroup[] => {
  const groups = masks.depth_groups;
  if (!groups || groups.length === 0) return [];
  const pageWidth = masks.page_size_pt[0] ?? 0;
  const pageHeight = masks.page_size_pt[1] ?? 0;
  if (!Number.isFinite(pageWidth + pageHeight) || pageWidth <= 0 || pageHeight <= 0) return [];

  const normBox = (raw: readonly [number, number, number, number]): NormBounds | null => {
    const [x0, y0, x1, y1] = raw;
    if (
      !Number.isFinite(x0) ||
      !Number.isFinite(y0) ||
      !Number.isFinite(x1) ||
      !Number.isFinite(y1) ||
      x0 < 0 ||
      y0 < 0 ||
      x1 <= x0 ||
      y1 <= y0 ||
      x1 > pageWidth ||
      y1 > pageHeight
    ) {
      return null;
    }
    return [x0 / pageWidth, y0 / pageHeight, x1 / pageWidth, y1 / pageHeight];
  };

  const prepared: IPreparedDepthGroup[] = [];
  for (let i = 0; i < groups.length; i++) {
    const group = groups[i];
    if (!group) continue;
    const anchor = normBox(group.bounds_pt);
    if (!anchor) continue;
    const boxes: IPreparedDepthBox[] = [{ bounds: anchor }];
    const rowKeys = new Set<string>();
    for (const row of group.rows) {
      rowKeys.add(row.bounds_pt.join(','));
      const rowBounds = normBox(row.bounds_pt);
      if (rowBounds) boxes.push({ bounds: rowBounds });
      for (const [, labelBox] of row.labels) {
        const normalized = normBox(labelBox);
        if (normalized) boxes.push({ bounds: normalized });
      }
    }
    for (const mark of group.nearby) {
      if (rowKeys.has(mark.bounds_pt.join(','))) continue;
      const markBounds = normBox(mark.bounds_pt);
      if (markBounds) boxes.push({ bounds: markBounds, dashed: true });
    }
    const color = DEPTH_GROUP_COLORS[i % DEPTH_GROUP_COLORS.length] ?? '#0e7490';
    prepared.push({
      index: i,
      label: `№${i + 1} · t=${group.thickness_mm}`,
      color,
      bounds: boxes.reduce<NormBounds>(
        ([x, y, u, v], { bounds: [left, top, right, bottom] }) => [
          Math.min(x, left),
          Math.min(y, top),
          Math.max(u, right),
          Math.max(v, bottom),
        ],
        anchor,
      ),
      boxes,
    });
  }
  return prepared;
};

interface IPreparedCaption {
  readonly text: string;
  /** Точка привязки в нормализованных координатах повёрнутой страницы. */
  readonly u: number;
  readonly v: number;
  /** Над фигурой, а не в её середине. */
  readonly above: boolean;
  /** Остаётся в режиме «только расхождения». */
  readonly difference: boolean;
}

/** Подписи зон лестниц и проёмов, лежащих в них. Геометрию и слои не меняют. */
const prepareCaptions = ({
  masks,
  visibleLayers,
}: IMonolithPaintData): readonly IPreparedCaption[] => {
  const pageWidth = masks.page_size_pt[0] ?? 0;
  const pageHeight = masks.page_size_pt[1] ?? 0;
  if (pageWidth <= 0 || pageHeight <= 0) return [];
  const holes = stairHoleIds(masks.elements, (el) => maskLayer(el) === 'slab_hole');
  return masks.elements.flatMap((element) => {
    const key = maskLayer(element);
    const zone = key === 'stair_review';
    if (!visibleLayers[key] || (!zone && !holes.has(element.id))) return [];
    const points = element.polygons_pt.flatMap((polygon) =>
      (polygon[0] ?? []).map(([x = 0, y = 0]) =>
        normalizeMonolithPoint(x, y, pageWidth, pageHeight, masks.rotation),
      ),
    );
    if (points.length === 0) return [];
    const us = points.map(([u]) => u);
    const vs = points.map(([, v]) => v);
    return [
      {
        text: zone ? STAIR_ZONE_CAPTION : STAIR_HOLE_CAPTION,
        u: (Math.min(...us) + Math.max(...us)) / 2,
        v: zone ? Math.min(...vs) : (Math.min(...vs) + Math.max(...vs)) / 2,
        above: zone,
        difference: zone,
      },
    ];
  });
};

const captionPos = (caption: IPreparedCaption, placement: SheetPlacement) => ({
  x: placement.x + caption.u * placement.width,
  y: placement.y + caption.v * placement.height - (caption.above ? 3 : 0),
});

const captionHits = (
  caption: IPreparedCaption,
  placement: SheetPlacement,
  rects: ScreenRects,
): boolean => {
  if (placement.width < AXIS_LABEL_MIN_WIDTH) return false;
  const { x, y } = captionPos(caption, placement);
  const half = caption.text.length * 3.5;
  return boundsIntersectAny(x - half, y - 12, x + half, y + 6, rects);
};

/** Весь столбец марки уже задан в видимых координатах PDF, включая номера этажей. */
export function depthGroupBounds(
  masks: CadMonolithSheetMasksRead,
  index: number,
): NormBounds | null {
  return prepareDepthGroups(masks).find((g) => g.index === index)?.bounds ?? null;
}

type ScreenRects = readonly { x: number; y: number; width: number; height: number }[];

const polygonHits = (bounds: NormBounds, placement: SheetPlacement, rects: ScreenRects): boolean =>
  boundsIntersectAny(
    placement.x + bounds[0] * placement.width,
    placement.y + bounds[1] * placement.height,
    placement.x + bounds[2] * placement.width,
    placement.y + bounds[3] * placement.height,
    rects,
  );

const depthLabelPos = (group: IPreparedDepthGroup, placement: SheetPlacement) => {
  const [left, top, , bottom] = group.bounds;
  // Подпись над всем столбцом, чтобы не перекрывать отметку над толщиной.
  const above = top * placement.height - 3;
  return {
    x: placement.x + left * placement.width,
    y: placement.y + (above >= 12 ? above : bottom * placement.height + 15),
  };
};

const depthLabelHits = (
  group: IPreparedDepthGroup,
  placement: SheetPlacement,
  rects: ScreenRects,
): boolean => {
  if (placement.width < AXIS_LABEL_MIN_WIDTH) return false;
  const { x, y } = depthLabelPos(group, placement);
  if (y > placement.y + placement.height) return false;
  const width = Math.max(80, group.label.length * 7);
  return boundsIntersectAny(x, y - 12, x + width, y, rects);
};

/**
 * Создаёт Canvas2D-рисовальщик масок монолита КР (полигоны, область плана `plan_roi` и оси `axes`).
 * `clear: true` — слой рисует первым (сам очищает холст); `false` — поверх предыдущих слоёв.
 */
export const createMonolithPainter = (
  data: IMonolithPaintData,
  options: { readonly clear: boolean },
): LayerPainter =>
  createPlanPainter(
    prepareLayers(data),
    options,
    preparePlanRois(data),
    prepareAxesLines(data),
    data.visibleLayers.depth_label ? prepareDepthGroups(data.masks) : [],
    prepareCaptions(data),
  );

const differenceKinds = new Set([
  'slab_delta',
  'only_here',
  'only_there',
  'outside',
  'duplicate',
  'mixed_overlay',
  'shaft_review',
  'vertical_review',
  'stair_review',
]);

const indexLayer = (layer: IPreparedLayer) => {
  const { polygons } = layer;
  const index = polygons.length >= 128 ? new GridIndex<number>() : null;
  if (index) {
    polygons.forEach(({ bounds: [minX, minY, maxX, maxY] }, id) => {
      index.set(id, { minX, minY, maxX, maxY });
    });
  }
  return {
    ...layer,
    difference: !!layer.kind && differenceKinds.has(layer.kind),
    candidates(placement: SheetPlacement, rects: ScreenRects) {
      if (!index) return polygons;
      const { x, y, width, height } = placement;
      const ids = new Set<number>();
      for (const rect of rects) {
        // На общем виде линейный проход дешевле сортировки почти всего слоя.
        if (rect.width * rect.height > width * height * 0.25) return polygons;
        const hits = index.search({
          minX: (rect.x - x) / width - 1e-10,
          minY: (rect.y - y) / height - 1e-10,
          maxX: (rect.x + rect.width - x) / width + 1e-10,
          maxY: (rect.y + rect.height - y) / height + 1e-10,
        });
        for (const id of hits) ids.add(id);
      }
      // Полосы могут пересекаться. Сохраняем исходный порядок прозрачных заливок.
      const visible: INormalizedPolygon[] = [];
      for (const id of [...ids].sort((a, b) => a - b)) {
        const polygon = polygons[id];
        if (polygon) visible.push(polygon);
      }
      return visible;
    },
  };
};

const traceRings = (
  path: CanvasPath,
  polygon: INormalizedPolygon,
  { width, height }: SheetPlacement,
  x: number,
  y: number,
) => {
  for (const ring of polygon.rings) {
    path.moveTo(x + (ring[0] ?? 0) * width, y + (ring[1] ?? 0) * height);
    for (let i = 2; i + 1 < ring.length; i += 2) {
      path.lineTo(x + (ring[i] ?? 0) * width, y + (ring[i + 1] ?? 0) * height);
    }
    path.closePath();
  }
};

export const createPlanPainter = (
  layers: readonly IPreparedLayer[],
  options: { readonly clear: boolean },
  planRois: readonly IPreparedPlanRoi[] = [],
  axesLines: readonly IPreparedAxisLine[] = [],
  depthGroups: readonly IPreparedDepthGroup[] = [],
  captions: readonly IPreparedCaption[] = [],
): LayerPainter => {
  const indexed = layers.map(indexLayer);
  // Координаты в CSS-пикселях листа. Панорама меняет только перенос, зум сбрасывает кеш.
  const paths = new Map<INormalizedPolygon, Path2D>();
  let pathWidth = 0;
  let pathHeight = 0;
  let vertices = 0;
  const hasDifferences = indexed.some((layer) => layer.difference && layer.polygons.length > 0);
  const hasAnything =
    layers.length > 0 || planRois.length > 0 || axesLines.length > 0 || depthGroups.length > 0;
  const effectiveMargin =
    axesLines.length > 0 ? Math.max(MARGIN, AXIS_BUBBLE_MAX_RADIUS + 2) : MARGIN;

  return {
    hasDifferences,
    paint: (context, placement, ratio, area) => {
      const review = maskReview(context);
      const lineWidth = review?.thin && ratio > 0 ? 1 / ratio : LINE_WIDTH;
      const fill = review?.mode !== 'outline';
      const rects = options.clear
        ? beginLayerPaint(context, ratio, area, effectiveMargin)
        : beginOverPaint(context, ratio, area);

      if (hasAnything && placement.width > 0 && placement.height > 0) {
        context.lineJoin = 'round';
        context.globalAlpha = 1;

        if (planRois.length > 0) {
          context.fillStyle = 'rgba(16, 185, 129, 0.05)';
          context.strokeStyle = '#0d9488';
          context.lineWidth = lineWidth;
          context.setLineDash([6, 4]);

          for (const roi of planRois) {
            if (!polygonHits(roi.bounds, placement, rects)) continue;
            const x = placement.x + roi.bounds[0] * placement.width;
            const y = placement.y + roi.bounds[1] * placement.height;
            const width = (roi.bounds[2] - roi.bounds[0]) * placement.width;
            const height = (roi.bounds[3] - roi.bounds[1]) * placement.height;
            context.beginPath();
            context.rect(x, y, width, height);
            if (fill) context.fill();
            context.stroke();
          }

          context.setLineDash([]);
        }

        if (layers.length > 0) {
          context.lineWidth = lineWidth;
          const cache = typeof Path2D !== 'undefined';
          if (cache) {
            if (placement.width !== pathWidth || placement.height !== pathHeight) {
              paths.clear();
              pathWidth = placement.width;
              pathHeight = placement.height;
              vertices = 0;
            }
            context.save();
            context.translate(placement.x, placement.y);
          }

          for (const layer of indexed) {
            if (review?.mode === 'differences' && hasDifferences && !layer.difference) continue;
            context.fillStyle = layer.style.fill;
            context.strokeStyle = layer.style.stroke;
            if (layer.dashed) context.setLineDash([6, 3]);

            for (const polygon of layer.candidates(placement, rects)) {
              if (!polygonHits(polygon.bounds, placement, rects)) continue;
              let path = paths.get(polygon);
              if (!path && cache && paths.size < 10000 && vertices < 250000) {
                const count = polygon.rings.reduce((n, r) => n + r.length / 2, 0);
                if (vertices + count <= 250000) {
                  path = new Path2D();
                  traceRings(path, polygon, placement, 0, 0);
                  paths.set(polygon, path);
                  vertices += count;
                }
              }
              if (path) {
                if (fill) context.fill(path, 'evenodd');
                context.stroke(path);
              } else {
                context.beginPath();
                traceRings(
                  context,
                  polygon,
                  placement,
                  cache ? 0 : placement.x,
                  cache ? 0 : placement.y,
                );
                if (fill) context.fill('evenodd');
                context.stroke();
              }
            }
            if (layer.dashed) context.setLineDash([]);
          }
          if (cache) context.restore();
        }

        if (axesLines.length > 0) {
          const drawLabels = placement.width >= AXIS_LABEL_MIN_WIDTH;

          for (const axis of axesLines) {
            if (!polygonHits(axis.bounds, placement, rects)) continue;
            const x0 = placement.x + axis.u0 * placement.width;
            const y0 = placement.y + axis.v0 * placement.height;
            const x1 = placement.x + axis.u1 * placement.width;
            const y1 = placement.y + axis.v1 * placement.height;

            context.strokeStyle = 'rgba(2, 132, 199, 0.75)';
            context.lineWidth = review?.thin ? lineWidth : 1;
            context.setLineDash([8, 4, 2, 4]);
            context.beginPath();
            context.moveTo(x0, y0);
            context.lineTo(x1, y1);
            context.stroke();
            context.setLineDash([]);

            if (!drawLabels) continue;
            for (const [x, y] of axis.paired
              ? ([
                  [x0, y0],
                  [x1, y1],
                ] as const)
              : ([[x0, y0]] as const)) {
              const radius = axis.label.length > 2 ? AXIS_BUBBLE_MAX_RADIUS : 8;
              context.beginPath();
              context.arc(x, y, radius, 0, Math.PI * 2);
              context.fillStyle = '#ffffff';
              context.fill();
              context.strokeStyle = '#0284c7';
              context.lineWidth = review?.thin ? lineWidth : 1;
              context.stroke();

              context.fillStyle = '#0284c7';
              context.font = '10px sans-serif';
              context.textAlign = 'center';
              context.textBaseline = 'middle';
              context.fillText(axis.label, x, y);
            }
          }

          context.setLineDash([]);
        }

        if (depthGroups.length > 0) {
          context.lineWidth = lineWidth;

          for (const group of depthGroups) {
            context.strokeStyle = group.color;
            for (const box of group.boxes) {
              if (!polygonHits(box.bounds, placement, rects)) continue;
              context.setLineDash(box.dashed ? [4, 3] : []);
              const x = placement.x + box.bounds[0] * placement.width;
              const y = placement.y + box.bounds[1] * placement.height;
              const width = (box.bounds[2] - box.bounds[0]) * placement.width;
              const height = (box.bounds[3] - box.bounds[1]) * placement.height;
              context.beginPath();
              context.rect(x, y, width, height);
              context.stroke();
            }
            context.setLineDash([]);
            if (depthLabelHits(group, placement, rects)) {
              const { x, y } = depthLabelPos(group, placement);
              context.fillStyle = group.color;
              context.font = '10px sans-serif';
              context.textAlign = 'left';
              context.textBaseline = 'bottom';
              context.fillText(group.label, x, y);
            }
          }
        }

        for (const caption of captions) {
          if (review?.mode === 'differences' && hasDifferences && !caption.difference) continue;
          if (!captionHits(caption, placement, rects)) continue;
          const { x, y } = captionPos(caption, placement);
          context.textBaseline = caption.above ? 'bottom' : 'middle';
          drawStairCaption(context, caption.text, x, y);
        }
      }

      context.restore();
    },

    touches: (placement, ratio, area: readonly PixelRect[]) => {
      if (!hasAnything || placement.width <= 0 || placement.height <= 0) return false;
      const rects = visibleRects(area, ratio, effectiveMargin);
      if (
        planRois.some((roi) => polygonHits(roi.bounds, placement, rects)) ||
        axesLines.some((axis) => polygonHits(axis.bounds, placement, rects)) ||
        captions.some((caption) => captionHits(caption, placement, rects)) ||
        depthGroups.some(
          (group) =>
            group.boxes.some((box) => polygonHits(box.bounds, placement, rects)) ||
            depthLabelHits(group, placement, rects),
        )
      ) {
        return true;
      }
      return indexed.some((layer) =>
        layer
          .candidates(placement, rects)
          .some((polygon) => polygonHits(polygon.bounds, placement, rects)),
      );
    },
  };
};
