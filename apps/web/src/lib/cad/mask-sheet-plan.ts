import type { CadMonolithSheetMasksRead } from '@quantor/api-client';

import type { Point2 } from './building3d-geometry';
import type { ScenePlan } from './building-viewer-geometry';
import {
  classifyMonolithLayer,
  normalizeMonolithPoint,
  type MonolithLayerKey,
} from './monolith-painter';

type Layers = Readonly<Record<MonolithLayerKey, boolean>>;

export function sheetViews(masks: CadMonolithSheetMasksRead): string[] {
  const views = new Set<string>();
  for (const element of masks.elements) {
    const view = element.details?.view;
    if (typeof view !== 'string' || !view.startsWith(`${masks.page_index}.`)) continue;
    if (
      ['slab', 'column', 'wall', 'vertical'].includes(classifyMonolithLayer(element.element_class))
    )
      views.add(view);
  }
  return [...views];
}

/**
 * Отдельный вид без проверенной пары отметок. Размеры по Z — пропорции иллюстрации,
 * не физические величины. Нет привязки между видами, корпусами или этажами.
 */
export function schematicPlan(
  masks: CadMonolithSheetMasksRead,
  view: string,
  layers: Layers,
): ScenePlan | null {
  const [width, height] = masks.page_size_pt;
  if (!width || !height || width < 0 || height < 0) return null;
  const slabs: { id: string; rings: Point2[][] }[] = [];
  const verticals: { id: string; rings: Point2[][] }[] = [];
  let left = Infinity,
    bottom = Infinity,
    right = -Infinity,
    top = -Infinity;
  for (const element of masks.elements) {
    if (element.details?.view !== view) continue;
    const key = classifyMonolithLayer(element.element_class);
    if (!layers[key] || !['slab', 'wall', 'column', 'vertical'].includes(key)) continue;
    // Вертикаль вне сетки осей в 3D не берём, как и в сборке корпуса; на плане листа она видна.
    if (key !== 'slab' && element.details?.outside_grid === true) continue;
    for (const poly of element.polygons_pt) {
      const rings: Point2[][] = [];
      for (const ring of poly) {
        const points: Point2[] = [];
        for (const [x, y] of ring.slice(0, -1)) {
          if (x === undefined || y === undefined) return null;
          const [u, v] = normalizeMonolithPoint(x, y, width, height, masks.rotation);
          const a = u * width,
            b = -v * height;
          left = Math.min(left, a);
          bottom = Math.min(bottom, b);
          right = Math.max(right, a);
          top = Math.max(top, b);
          points.push([a, b]);
        }
        if (points.length < 3) return null;
        rings.push(points);
      }
      if (rings.length) (key === 'slab' ? slabs : verticals).push({ id: element.id, rings });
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
  const profiles = (parts: typeof slabs, elevation: number) =>
    parts.map(({ id, rings: [shell, ...holes] }) => ({
      id,
      shell: ring(shell ?? []),
      holes: holes.map(ring),
      top: elevation,
    }));
  const wallTop = verticals.length ? span * 0.075 : 0;
  const slabBottom = slabs.length ? -span * 0.007 : 0;
  const levels = profiles(slabs, 0);
  return {
    zCenterMm: 0,
    labels: [],
    size: {
      width: (right - left) * scale,
      depth: (top - bottom) * scale,
      height: wallTop - slabBottom,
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
        hideSlab: !levels.length,
        shell: levels[0]?.shell ?? [],
        levels,
        walls: [],
        windows: [],
      },
    ],
  };
}
