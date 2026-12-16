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
 * (`slab_hole`) рисуются поверх оранжевым контуром и заливкой.
 */

import type { CadMonolithSheetMasksRead } from '@quantor/api-client';

import type { SheetPlacement } from '@/lib/viewer/coordinates';
import { beginLayerPaint, boundsIntersectAny, visibleRects } from '@/lib/viewer/layer-paint';
import type { PixelRect } from '@/lib/viewer/layer-paint';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

import { beginOverPaint } from './remarks-painter';

export type MonolithLayerKey =
  | 'axes'
  | 'plan_roi'
  | 'slab'
  | 'slab_hole'
  | 'shaft_review'
  | 'wall'
  | 'column'
  | 'other'
  | 'zone'
  | 'capital'
  | 'review'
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
    fill: 'rgba(37, 99, 235, 0.30)',
    stroke: '#2563eb',
    swatch: '#2563eb',
  },
  {
    key: 'slab_hole',
    label: 'Проёмы',
    fill: 'rgba(234, 88, 12, 0.45)',
    stroke: '#ea580c',
    swatch: '#ea580c',
  },
  OPENING_REVIEW_LAYER,
  {
    key: 'wall',
    label: 'Стены',
    fill: 'rgba(124, 58, 237, 0.42)',
    stroke: '#7c3aed',
    swatch: '#7c3aed',
  },
  {
    key: 'column',
    label: 'Колонны',
    fill: 'rgba(220, 38, 38, 0.55)',
    stroke: '#dc2626',
    swatch: '#dc2626',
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
    label: 'Вертикали',
    fill: 'rgba(126,34,206,0.45)',
    stroke: '#7e22ce',
    swatch: '#7e22ce',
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
  vertical: true,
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

export const classifyMonolithLayer = (elementClass: string): MonolithLayerKey => {
  const normalized = elementClass.trim().toLowerCase();
  switch (normalized) {
    case 'vertical':
    case 'shaft_review':
    case 'zone':
    case 'unresolved_zone':
    case 'capital':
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
  readonly style: Pick<IMonolithLayerStyle, 'fill' | 'stroke'>;
  readonly polygons: readonly INormalizedPolygon[];
}

interface IPreparedPlanRoi {
  /** Прямоугольник области плана в нормализованных координатах повёрнутой страницы `[u0, v0, u1, v1]`. */
  readonly bounds: NormBounds;
}

interface IPreparedAxisLine {
  readonly label: string;
  readonly u0: number;
  readonly v0: number;
  readonly u1: number;
  readonly v1: number;
  readonly bounds: NormBounds;
}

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
    vertical: [],
    zone: [],
    capital: [],
    review: [],
    unresolved_zone: [],
    depth_label: [],
    other: [],
  };

  for (const element of masks.elements) {
    const layerKey = classifyMonolithLayer(element.element_class);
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
        buckets[layerKey].push({
          rings,
          bounds: [minU, minV, maxU, maxV],
        });
      }
    }
  }

  const prepared: IPreparedLayer[] = [];
  for (const style of MONOLITH_LAYERS) {
    const polygons = buckets[style.key];
    if (polygons.length > 0) {
      prepared.push({ style, polygons });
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

  const lines: IPreparedAxisLine[] = [];
  const pushSegment = (label: string, x0: number, y0: number, x1: number, y1: number): void => {
    let [u0, v0] = normalizeMonolithPoint(x0, y0, pageWidth, pageHeight, masks.rotation);
    let [u1, v1] = normalizeMonolithPoint(x1, y1, pageWidth, pageHeight, masks.rotation);
    if (roi) {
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

export const monolithAxisLines = (
  masks: CadMonolithSheetMasksRead,
): readonly IPreparedAxisLine[] => {
  if (!masks.region_grids?.length) return prepareGrid(masks);
  return masks.region_grids.flatMap(({ roi, axes }) => {
    const bounds = masks.plan_regions_norm?.[roi - 1];
    if (!axes || !bounds || bounds.length !== 4 || !bounds.every(Number.isFinite)) return [];
    const [left = 0, top = 0, right = 0, bottom = 0] = bounds;
    if (left < 0 || top < 0 || right > 1 || bottom > 1 || right <= left || bottom <= top) return [];
    return prepareGrid({ ...masks, axes }, [left, top, right, bottom]);
  });
};

const prepareAxesLines = ({ masks, visibleLayers }: IMonolithPaintData) =>
  visibleLayers.axes ? monolithAxisLines(masks) : [];

type ScreenRects = readonly { x: number; y: number; width: number; height: number }[];

const polygonHits = (bounds: NormBounds, placement: SheetPlacement, rects: ScreenRects): boolean =>
  boundsIntersectAny(
    placement.x + bounds[0] * placement.width,
    placement.y + bounds[1] * placement.height,
    placement.x + bounds[2] * placement.width,
    placement.y + bounds[3] * placement.height,
    rects,
  );

/**
 * Создаёт Canvas2D-рисовальщик масок монолита КР (полигоны, область плана `plan_roi` и оси `axes`).
 * `clear: true` — слой рисует первым (сам очищает холст); `false` — поверх предыдущих слоёв.
 */
export const createMonolithPainter = (
  data: IMonolithPaintData,
  options: { readonly clear: boolean },
): LayerPainter =>
  createPlanPainter(prepareLayers(data), options, preparePlanRois(data), prepareAxesLines(data));

export const createPlanPainter = (
  layers: readonly IPreparedLayer[],
  options: { readonly clear: boolean },
  planRois: readonly IPreparedPlanRoi[] = [],
  axesLines: readonly IPreparedAxisLine[] = [],
): LayerPainter => {
  const hasAnything = layers.length > 0 || planRois.length > 0 || axesLines.length > 0;
  const effectiveMargin =
    axesLines.length > 0 ? Math.max(MARGIN, AXIS_BUBBLE_MAX_RADIUS + 2) : MARGIN;

  return {
    paint: (context, placement, ratio, area) => {
      const rects = options.clear
        ? beginLayerPaint(context, ratio, area, effectiveMargin)
        : beginOverPaint(context, ratio, area);

      if (hasAnything && placement.width > 0 && placement.height > 0) {
        context.lineJoin = 'round';
        context.globalAlpha = 1;

        if (planRois.length > 0) {
          context.fillStyle = 'rgba(16, 185, 129, 0.05)';
          context.strokeStyle = '#0d9488';
          context.lineWidth = LINE_WIDTH;
          context.setLineDash([6, 4]);

          for (const roi of planRois) {
            if (!polygonHits(roi.bounds, placement, rects)) continue;
            const x = placement.x + roi.bounds[0] * placement.width;
            const y = placement.y + roi.bounds[1] * placement.height;
            const width = (roi.bounds[2] - roi.bounds[0]) * placement.width;
            const height = (roi.bounds[3] - roi.bounds[1]) * placement.height;
            context.beginPath();
            context.rect(x, y, width, height);
            context.fill();
            context.stroke();
          }

          context.setLineDash([]);
        }

        if (layers.length > 0) {
          context.lineWidth = LINE_WIDTH;

          for (const layer of layers) {
            context.fillStyle = layer.style.fill;
            context.strokeStyle = layer.style.stroke;

            for (const polygon of layer.polygons) {
              if (!polygonHits(polygon.bounds, placement, rects)) continue;
              context.beginPath();
              for (const ring of polygon.rings) {
                const x0 = placement.x + (ring[0] ?? 0) * placement.width;
                const y0 = placement.y + (ring[1] ?? 0) * placement.height;
                context.moveTo(x0, y0);
                for (let idx = 2; idx + 1 < ring.length; idx += 2) {
                  context.lineTo(
                    placement.x + (ring[idx] ?? 0) * placement.width,
                    placement.y + (ring[idx + 1] ?? 0) * placement.height,
                  );
                }
                context.closePath();
              }
              context.fill('evenodd');
              context.stroke();
            }
          }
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
            context.lineWidth = 1;
            context.setLineDash([8, 4, 2, 4]);
            context.beginPath();
            context.moveTo(x0, y0);
            context.lineTo(x1, y1);
            context.stroke();
            context.setLineDash([]);

            if (drawLabels) {
              const radius = axis.label.length > 2 ? AXIS_BUBBLE_MAX_RADIUS : 8;
              context.beginPath();
              context.arc(x0, y0, radius, 0, Math.PI * 2);
              context.fillStyle = '#ffffff';
              context.fill();
              context.strokeStyle = '#0284c7';
              context.lineWidth = 1;
              context.stroke();

              context.fillStyle = '#0284c7';
              context.font = '10px sans-serif';
              context.textAlign = 'center';
              context.textBaseline = 'middle';
              context.fillText(axis.label, x0, y0);
            }
          }

          context.setLineDash([]);
        }
      }

      context.restore();
    },

    touches: (placement, ratio, area: readonly PixelRect[]) => {
      if (!hasAnything || placement.width <= 0 || placement.height <= 0) return false;
      const rects = visibleRects(area, ratio, effectiveMargin);
      if (
        planRois.some((roi) => polygonHits(roi.bounds, placement, rects)) ||
        axesLines.some((axis) => polygonHits(axis.bounds, placement, rects))
      ) {
        return true;
      }
      return layers.some((layer) =>
        layer.polygons.some((polygon) => polygonHits(polygon.bounds, placement, rects)),
      );
    },
  };
};
