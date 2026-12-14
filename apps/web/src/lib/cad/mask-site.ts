import type { CadMaskSiteRead, CadSiteLevelRead } from '@quantor/api-client';

import type { Point2 } from './building3d-geometry';
import type { ScenePlan } from './building-viewer-geometry';
import type { MaskLayer } from './slab-preview';

export const siteKey = (row: CadSiteLevelRead) => `${row.slab_view}:${row.top_mm}`;
export const siteZones = {
  all: 'Весь объект',
  underground: 'Подземная часть',
  podium: 'Стилобат',
  tower: 'Корпуса',
};
export type SiteZone = keyof typeof siteZones;

export const inZone = (row: CadSiteLevelRead, zone: SiteZone) =>
  zone === 'all' || row.zone === zone || row.vertical_zone === zone;

export const sitePlan = (
  site: CadMaskSiteRead,
  zone: SiteZone,
  layer: MaskLayer,
  isolated: string | null,
): ScenePlan | null => {
  const rows = site.levels.flatMap((r) => {
    if (!inZone(r, zone) || (isolated ? siteKey(r) !== isolated : r.separate)) return [];
    const slabs =
      layer !== 'verticals' && (zone === 'all' || r.zone === zone)
        ? (site.views[r.slab_view]?.slabs_m ?? [])
        : [];
    const walls =
      layer !== 'slabs' &&
      r.vertical_view &&
      (zone === 'all' || (r.vertical_zone ?? r.zone) === zone)
        ? (site.views[r.vertical_view]?.verticals_m ?? [])
        : [];
    return slabs.length || walls.length ? [{ r, slabs, walls }] : [];
  });
  if (!rows.length) return null;
  let x0 = Infinity,
    x1 = -Infinity,
    y0 = Infinity,
    y1 = -Infinity;
  const low = Math.min(
    ...rows.map(({ r, slabs }) => r.top_mm - (slabs.length ? (r.thickness_mm ?? 0) : 0)),
  );
  const high = Math.max(
    ...rows.map(({ r, walls }) => (walls.length ? (r.vertical_top_mm ?? r.top_mm) : r.top_mm)),
  );
  const zCenterMm = (low + high) / 2;
  for (const { slabs, walls } of rows) {
    for (const [shell] of [...slabs, ...walls]) {
      for (const [x, y] of shell ?? []) {
        x0 = Math.min(x0, x);
        x1 = Math.max(x1, x);
        y0 = Math.min(y0, y);
        y1 = Math.max(y1, y);
      }
    }
  }
  const ring = (points: Point2[]) =>
    points.slice(0, -1).map(([x, y]): Point2 => [x - (x0 + x1) / 2, y - (y0 + y1) / 2]);
  const labels = new Map<string, ScenePlan['labels'][number]>();
  const floors = rows.map(({ r, slabs, walls }) => {
    const key = siteKey(r);
    const slabTop = (r.top_mm - zCenterMm) / 1000;
    const wallTop =
      walls.length && r.vertical_top_mm !== null ? (r.vertical_top_mm - zCenterMm) / 1000 : slabTop;
    const levels = slabs.map(([shell, ...holes]) => ({
      shell: ring(shell ?? []),
      holes: holes.map(ring),
      top: slabTop,
    }));
    const maskVerticals = walls.map(([shell, ...holes]) => ({
      shell: ring(shell ?? []),
      holes: holes.map(ring),
      top: wallTop,
    }));
    const title =
      r.zone === 'tower' && r.grid
        ? `К${r.grid}`
        : r.zone === 'underground' && slabs.length
          ? 'Подземная часть'
          : null;
    if (title && (!labels.has(title) || (labels.get(title)?.y ?? 0) < wallTop + 2)) {
      const points = (levels.length ? levels : maskVerticals).flatMap((p) => p.shell);
      const x = points.reduce((sum, p) => sum + p[0], 0) / points.length;
      const z =
        title === 'Подземная часть'
          ? (y1 - y0) / 2
          : -points.reduce((sum, p) => sum + p[1], 0) / points.length;
      labels.set(title, { text: title, key: title, floorKey: key, x, y: wallTop + 2, z });
    }
    return {
      key,
      floor: { base_z_mm: r.top_mm },
      slabTop,
      wallTop,
      volumeTop: wallTop,
      slabBottom: slabTop - (slabs.length ? (r.thickness_mm ?? 0) : 0) / 1000,
      surfaceOnly: r.thickness_mm === null,
      underground: r.zone === 'underground' && zone !== 'podium',
      levels,
      maskVerticals,
      hideSlab: !slabs.length,
      windows: [],
      walls: [],
      shell: levels[0]?.shell ?? [],
    };
  });
  return {
    floors,
    minExplodeGapM: zone === 'underground' ? Math.min(x1 - x0, y1 - y0) * 0.22 : 0,
    labels: isolated ? [] : [...labels.values()],
    zCenterMm,
    size: { width: x1 - x0, depth: y1 - y0, height: (high - low) / 1000 },
  };
};
