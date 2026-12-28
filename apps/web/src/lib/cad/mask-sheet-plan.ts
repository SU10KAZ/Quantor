import type { CadMonolithMaskElementRead, CadMonolithSheetMasksRead } from '@quantor/api-client';

import type { Point2 } from './building3d-geometry';
import type { ScenePlan } from './building-viewer-geometry';
import {
  classifyMonolithLayer,
  normalizeMonolithPoint,
  type MonolithLayerKey,
} from './monolith-painter';

type Layers = Readonly<Record<MonolithLayerKey, boolean>>;
type Part = { id: string; rings: Point2[][] };
const STRUCTURES = new Set<MonolithLayerKey>(['slab', 'column', 'wall', 'vertical', 'beam']);
export const SHEET_WITH_BEAMS = 'Лист с балками';
export const UNASSIGNED_BEAMS = 'Балки без привязки';

export function maskView(masks: CadMonolithSheetMasksRead, element: CadMonolithMaskElementRead) {
  const view = element.details?.view;
  // У балки без roi может не быть view. Не приписываем её первому виду или этажу.
  if (view == null && classifyMonolithLayer(element.element_class) === 'beam')
    return UNASSIGNED_BEAMS;
  return typeof view === 'string' && view.startsWith(`${masks.page_index}.`) ? view : undefined;
}

export function sheetViews(masks: CadMonolithSheetMasksRead): string[] {
  const views = new Set<string>();
  for (const element of masks.elements) {
    const view = maskView(masks, element);
    if (view && STRUCTURES.has(classifyMonolithLayer(element.element_class))) views.add(view);
  }
  // Старые публикации: плита с номером вида, балки только в координатах PDF.
  // Совмещаем их на схеме всего листа, не приписывая балки этажу или виду сборки.
  if (views.size === 2 && views.has(UNASSIGNED_BEAMS)) return [SHEET_WITH_BEAMS, ...views];
  return [...views];
}

// В выдаче встречаются как замкнутые кольца, так и открытые. Неверный полигон
// пропускаем целиком вместе с отверстиями, сохраняя остальные части маски.
function polygonRings(poly: number[][][], width: number, height: number, rotation: number) {
  const rings: Point2[][] = [];
  for (const ring of poly) {
    const points: Point2[] = [];
    for (const [x, y] of ring) {
      if (x === undefined || y === undefined || !Number.isFinite(x + y)) return null;
      const [u, v] = normalizeMonolithPoint(x, y, width, height, rotation);
      points.push([u * width, -v * height]);
    }
    const first = points[0];
    const last = points.at(-1);
    if (!first || !last) return null;
    if (first[0] === last[0] && first[1] === last[1]) points.pop();
    if (points.length < 3) return null;
    const area = points.reduce((sum, [x, y], i) => {
      const [a, b] = points[(i + 1) % points.length]!;
      return sum + x * b - y * a;
    }, 0);
    if (!area || !Number.isFinite(area)) return null;
    rings.push(points);
  }
  return rings;
}

/**
 * Отдельный вид в координатах PDF. Размеры по Z — пропорции иллюстрации,
 * не физические величины. Нет привязки между видами, корпусами или этажами.
 */
export function schematicPlan(
  masks: CadMonolithSheetMasksRead,
  view: string,
  layers: Layers,
  beamsOnly = false,
): ScenePlan | null {
  const [width, height] = masks.page_size_pt;
  if (!width || !height || width < 0 || height < 0 || !Number.isFinite(width + height)) return null;
  const slabs: Part[] = [];
  const verticals: Part[] = [];
  const beams: Part[] = [];
  let left = Infinity,
    bottom = Infinity,
    right = -Infinity,
    top = -Infinity;
  const whole = view === SHEET_WITH_BEAMS && sheetViews(masks).includes(view);
  for (const element of masks.elements) {
    const source = maskView(masks, element);
    if (!source || (!whole && source !== view)) continue;
    const key = classifyMonolithLayer(element.element_class);
    if (!layers[key] || !STRUCTURES.has(key) || (beamsOnly && key !== 'beam')) continue;
    const parts = key === 'slab' ? slabs : key === 'beam' ? beams : verticals;
    // Вертикаль вне сетки осей в 3D не берём, как и в сборке корпуса.
    if (parts === verticals && element.details?.outside_grid === true) continue;
    for (const poly of element.polygons_pt) {
      const rings = polygonRings(poly, width, height, masks.rotation);
      if (!rings?.[0]) continue;
      for (const [a, b] of rings[0]) {
        left = Math.min(left, a);
        bottom = Math.min(bottom, b);
        right = Math.max(right, a);
        top = Math.max(top, b);
      }
      parts.push({ id: element.id, rings });
    }
  }
  if (!(left < right && bottom < top)) return null;
  const span = 50;
  const scale = span / Math.max(right - left, top - bottom);
  const ring = (points: Point2[]) =>
    points.map(([x, y]): Point2 => [
      (x - (left + right) / 2) * scale,
      (y - (bottom + top) / 2) * scale,
    ]);
  const profiles = (parts: Part[], elevation: number) =>
    parts.map(({ id, rings: [shell, ...holes] }) => ({
      id,
      shell: ring(shell ?? []),
      holes: holes.map(ring),
      top: elevation,
    }));
  const wallTop = verticals.length ? span * 0.075 : 0;
  const slabBottom = slabs.length ? -span * 0.007 : 0;
  // Условный выступ под плитой нужен только для различимости в 3D.
  const beamDepth = beams.length ? span * 0.015 : 0;
  const levels = profiles(slabs, 0);
  return {
    zCenterMm: 0,
    cameraKey: `masks:${view}:${beamsOnly ? 'beams' : 'all'}`,
    labels: [],
    size: {
      width: (right - left) * scale,
      depth: (top - bottom) * scale,
      height: wallTop - slabBottom + beamDepth,
    },
    floors: [
      {
        key: view,
        floor: { base_z_mm: 0 },
        slabTop: 0,
        slabBottom,
        wallTop,
        volumeTop: wallTop,
        maskVerticals: profiles(verticals, wallTop),
        maskBeams: profiles(beams, slabBottom).map((beam) => ({ ...beam, depth: beamDepth })),
        hideSlab: !levels.length,
        shell: levels[0]?.shell ?? [],
        levels,
        walls: [],
        windows: [],
      },
    ],
  };
}
