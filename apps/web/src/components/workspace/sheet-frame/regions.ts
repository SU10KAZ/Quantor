import type { RegionRead } from '@quantor/api-client';

import type { OverlayRegion } from '@/lib/viewer/overlay';

export const viewportSize = () => {
  const element = document.querySelector('[data-testid="viewport"]');
  return element
    ? { width: element.clientWidth, height: element.clientHeight }
    : { width: 1200, height: 800 };
};

export const sheetLabel = (
  sheet: { page_index: number; page_label: string | null } | null,
  total: number,
): string => (sheet ? `${sheet.page_label ?? sheet.page_index + 1} из ${total}` : '—');

export const toOverlayRegions = (regions: readonly RegionRead[]): OverlayRegion[] =>
  regions
    .filter((region) => region.coords_norm.length === 4)
    .map((region) => ({
      id: region.id,
      blockType: region.block_type,
      shapeType: region.shape_type,
      coords: [
        region.coords_norm[0] ?? 0,
        region.coords_norm[1] ?? 0,
        region.coords_norm[2] ?? 0,
        region.coords_norm[3] ?? 0,
      ] as const,
      polygon:
        region.polygon_points?.map(
          (point) => [point[0] ?? 0, point[1] ?? 0] as readonly [number, number],
        ) ?? null,
    }));

export const countByType = (regions: readonly RegionRead[]): Record<string, number> => {
  const counts: Record<string, number> = {};
  for (const region of regions) {
    counts[region.block_type] = (counts[region.block_type] ?? 0) + 1;
  }
  return counts;
};
