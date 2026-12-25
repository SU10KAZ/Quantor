/** Выбор элемента масок КР на плане: попадание по `polygons_pt` правилами конструкций АР. */

import type { CadMonolithMaskElementRead, CadMonolithSheetMasksRead } from '@quantor/api-client';

import type { NormalizedPoint } from '@/lib/viewer/coordinates';
import type { NormalizedBounds } from '@/lib/viewer/spatial-index';
import { boundsOfPoints } from '@/lib/viewer/shape-index';

import { buildConstructionIndex, type IConstructionIndex } from './constructions';
import { maskLayer, normalizeMonolithPoint, type MonolithLayerKey } from './monolith-painter';

/** Кольца частей элемента в долях листа; первое кольцо части - внешнее. */
const partsOf = (
  masks: CadMonolithSheetMasksRead,
  element: CadMonolithMaskElementRead,
): NormalizedPoint[][][] => {
  const [width, height] = masks.page_size_pt;
  if (!width || !height || width < 0 || height < 0) return [];
  return element.polygons_pt.flatMap((polygon) => {
    const rings = polygon.map((ring) =>
      ring.flatMap(([x, y]) => {
        if (x === undefined || y === undefined) return [];
        const [u, v] = normalizeMonolithPoint(x, y, width, height, masks.rotation);
        return [{ x: u, y: v }];
      }),
    );
    return (rings[0]?.length ?? 0) >= 3 ? [rings] : [];
  });
};

/** Место элемента на листе (доли листа); `null` - такого элемента или контура нет. */
export const maskElementBounds = (
  masks: CadMonolithSheetMasksRead,
  id: string,
): NormalizedBounds | null => {
  const element = masks.elements.find((item) => item.id === id);
  if (!element) return null;
  const points = partsOf(masks, element).flatMap(([shell]) => shell ?? []);
  return points.length ? boundsOfPoints(points) : null;
};

/**
 * Индекс видимых элементов (и выбранного `keepId`: он нарисован и при выключенном слое).
 * Плита, как у АР, уступает любому другому элементу под точкой; из вложенных - меньший.
 */
export const buildMaskPickIndex = (
  masks: CadMonolithSheetMasksRead,
  visibleLayers: Readonly<Record<MonolithLayerKey, boolean>>,
  keepId = '',
): IConstructionIndex => {
  const owners = new Map<string, string>();
  type Shape = Parameters<typeof buildConstructionIndex>[0][number];
  const front: Shape[] = [];
  const slabs: Shape[] = [];
  masks.elements.forEach((element, order) => {
    const layer = maskLayer(element);
    if (!visibleLayers[layer] && element.id !== keepId) return;
    partsOf(masks, element).forEach((rings, part) => {
      const id = `${order}:${part}`;
      owners.set(id, element.id);
      (layer === 'slab' ? slabs : front).push({
        id,
        // Плиты лежат отдельным индексом, поэтому особое правило вида здесь не нужно.
        kind: 'monolith_wall',
        rings,
        bounds: boundsOfPoints(rings[0] ?? []),
      });
    });
  });
  const upper = buildConstructionIndex(front);
  const lower = buildConstructionIndex(slabs);
  const owner = (key: string | null): string | null =>
    key === null ? null : (owners.get(key) ?? null);
  return {
    size: new Set(owners.values()).size,
    hit: (point, tolerance) => owner(upper.hit(point, tolerance) ?? lower.hit(point, 0)),
    search: (bounds) => [
      ...new Set(
        [...upper.search(bounds), ...lower.search(bounds)].flatMap((key) => owner(key) ?? []),
      ),
    ],
  };
};
