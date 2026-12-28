import type { CadMonolithSheetMasksRead } from '@quantor/api-client';

import { MONOLITH_LAYERS, OPENING_REVIEW_LAYER, type MonolithLayerKey } from './monolith-painter';
import {
  drawStairCaption,
  STAIR_HOLE_CAPTION,
  STAIR_ZONE_CAPTION,
  stairHoleIds,
} from './stair-captions';

/** Рисунок контуров листа КР для предпросмотра в списке документа: слои, цвета, поворот страницы. */

export type MaskLayerKey =
  'slab' | 'slab_hole' | 'shaft_review' | 'wall' | 'column' | 'stair_review' | 'other';

interface IMaskLayerStyle {
  readonly key: MaskLayerKey;
  readonly label: string;
  readonly fill: string;
  readonly stroke: string;
  readonly swatch: string;
}

/** Цвет слоя - тот же, что на плане листа. */
const sheetStyle = (key: MonolithLayerKey) => {
  const style = MONOLITH_LAYERS.find((layer) => layer.key === key) ?? OPENING_REVIEW_LAYER;
  return { fill: style.fill, stroke: style.stroke, swatch: style.swatch };
};

export const MASK_LAYERS: readonly IMaskLayerStyle[] = [
  { ...sheetStyle('slab'), key: 'slab', label: 'Плиты / фундамент' },
  { ...sheetStyle('slab_hole'), key: 'slab_hole', label: 'Проёмы в плите' },
  OPENING_REVIEW_LAYER,
  { ...sheetStyle('wall'), key: 'wall', label: 'Стены / ядра' },
  { ...sheetStyle('column'), key: 'column', label: 'Колонны / пилоны' },
  ...MONOLITH_LAYERS.flatMap((layer) =>
    layer.key === 'stair_review' ? [{ ...layer, key: 'stair_review' as const }] : [],
  ),
  {
    key: 'other',
    label: 'Прочие элементы',
    fill: 'rgba(16, 185, 129, 0.40)',
    stroke: '#059669',
    swatch: '#059669',
  },
];

export const CANVAS_WIDTH = 640;
export const CANVAS_HEIGHT = 420;
const CANVAS_PADDING = 16;

export const classifyMaskLayer = (elementClass: string): MaskLayerKey => {
  const normalized = elementClass.trim().toLowerCase();
  if (normalized === 'shaft_review' || normalized === 'stair_review') return normalized;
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
 * Поворот координат точки страницы `(x, y)` в пунктах PDF с учётом `rotation` (`0/90/180/270`).
 */
export const rotateMaskPoint = (
  x: number,
  y: number,
  pageWidth: number,
  pageHeight: number,
  rotation: number,
): readonly [number, number] => {
  const normalized = ((rotation % 360) + 360) % 360;
  if (normalized === 90) return [pageHeight - y, x];
  if (normalized === 180) return [pageWidth - x, pageHeight - y];
  if (normalized === 270) return [y, pageWidth - x];
  return [x, y];
};

export const drawMasksToCanvas = (
  canvas: HTMLCanvasElement,
  masks: CadMonolithSheetMasksRead,
  visibleLayers: Readonly<Record<MaskLayerKey, boolean>>,
): void => {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  ctx.clearRect(0, 0, canvas.width, canvas.height);

  const pageWidth =
    masks.page_size_pt.length >= 2 && (masks.page_size_pt[0] ?? 0) > 0
      ? (masks.page_size_pt[0] ?? 842)
      : 842;
  const pageHeight =
    masks.page_size_pt.length >= 2 && (masks.page_size_pt[1] ?? 0) > 0
      ? (masks.page_size_pt[1] ?? 595)
      : 595;

  const normalizedRot = ((masks.rotation % 360) + 360) % 360;
  const rotWidth = normalizedRot === 90 || normalizedRot === 270 ? pageHeight : pageWidth;
  const rotHeight = normalizedRot === 90 || normalizedRot === 270 ? pageWidth : pageHeight;

  let minX = 0;
  let minY = 0;
  let maxX = rotWidth;
  let maxY = rotHeight;

  if (masks.window_pt && masks.window_pt.length === 4) {
    const [wx0, wy0, wx1, wy1] = masks.window_pt;
    if (
      wx0 !== undefined &&
      wy0 !== undefined &&
      wx1 !== undefined &&
      wy1 !== undefined &&
      wx1 > wx0 &&
      wy1 > wy0
    ) {
      const corners = [
        rotateMaskPoint(wx0, wy0, pageWidth, pageHeight, masks.rotation),
        rotateMaskPoint(wx1, wy0, pageWidth, pageHeight, masks.rotation),
        rotateMaskPoint(wx1, wy1, pageWidth, pageHeight, masks.rotation),
        rotateMaskPoint(wx0, wy1, pageWidth, pageHeight, masks.rotation),
      ];
      const xs = corners.map((pt) => pt[0]);
      const ys = corners.map((pt) => pt[1]);
      const cMinX = Math.min(...xs);
      const cMaxX = Math.max(...xs);
      const cMinY = Math.min(...ys);
      const cMaxY = Math.max(...ys);
      if (cMaxX > cMinX && cMaxY > cMinY) {
        minX = cMinX;
        minY = cMinY;
        maxX = cMaxX;
        maxY = cMaxY;
      }
    }
  }

  const boxW = Math.max(maxX - minX, 1);
  const boxH = Math.max(maxY - minY, 1);
  const availW = Math.max(canvas.width - CANVAS_PADDING * 2, 1);
  const availH = Math.max(canvas.height - CANVAS_PADDING * 2, 1);
  const scale = Math.min(availW / boxW, availH / boxH);
  const offsetX = CANVAS_PADDING + (availW - boxW * scale) / 2;
  const offsetY = CANVAS_PADDING + (availH - boxH * scale) / 2;

  const toCanvas = (x: number, y: number): readonly [number, number] => {
    const [rx, ry] = rotateMaskPoint(x, y, pageWidth, pageHeight, masks.rotation);
    return [offsetX + (rx - minX) * scale, offsetY + (ry - minY) * scale];
  };

  // Фон и рамка области листа.
  ctx.fillStyle = '#ffffff';
  ctx.strokeStyle = '#cbd5e1';
  ctx.lineWidth = 1;
  ctx.fillRect(offsetX, offsetY, boxW * scale, boxH * scale);
  ctx.strokeRect(offsetX, offsetY, boxW * scale, boxH * scale);

  // Отрисовываем по порядку слоёв: плиты снизу, затем проёмы, стены и колонны поверх.
  for (const layer of MASK_LAYERS) {
    if (!visibleLayers[layer.key]) continue;
    ctx.fillStyle = layer.fill;
    ctx.strokeStyle = layer.stroke;
    ctx.lineWidth = 1.25;
    // Зона поиска, а не бетон: пунктир, как на листе.
    ctx.setLineDash(layer.key === 'stair_review' ? [6, 3] : []);

    for (const element of masks.elements) {
      if (classifyMaskLayer(element.element_class) !== layer.key) continue;
      for (const polygon of element.polygons_pt) {
        ctx.beginPath();
        let hasGeometry = false;
        for (const ring of polygon) {
          if (ring.length < 2) continue;
          const first = ring[0];
          if (!first || first.length < 2) continue;
          const [startX, startY] = toCanvas(first[0] ?? 0, first[1] ?? 0);
          ctx.moveTo(startX, startY);
          for (let idx = 1; idx < ring.length; idx += 1) {
            const pt = ring[idx];
            if (!pt || pt.length < 2) continue;
            const [cxPt, cyPt] = toCanvas(pt[0] ?? 0, pt[1] ?? 0);
            ctx.lineTo(cxPt, cyPt);
          }
          ctx.closePath();
          hasGeometry = true;
        }
        if (hasGeometry) {
          ctx.fill('evenodd');
          ctx.stroke();
        }
      }
    }
  }
  ctx.setLineDash([]);

  const holes = stairHoleIds(
    masks.elements,
    (el) => classifyMaskLayer(el.element_class) === 'slab_hole',
  );
  for (const element of masks.elements) {
    const key = classifyMaskLayer(element.element_class);
    const zone = key === 'stair_review';
    if (!visibleLayers[key] || (!zone && !holes.has(element.id))) continue;
    const points = element.polygons_pt.flatMap((polygon) =>
      (polygon[0] ?? []).map(([x = 0, y = 0]) => toCanvas(x, y)),
    );
    if (points.length === 0) continue;
    const xs = points.map(([x]) => x);
    const ys = points.map(([, y]) => y);
    ctx.textBaseline = zone ? 'bottom' : 'middle';
    drawStairCaption(
      ctx,
      zone ? STAIR_ZONE_CAPTION : STAIR_HOLE_CAPTION,
      (Math.min(...xs) + Math.max(...xs)) / 2,
      zone ? Math.min(...ys) - 3 : (Math.min(...ys) + Math.max(...ys)) / 2,
    );
  }
};
