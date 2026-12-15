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
  trial = false,
  unresolved = false,
  isolatedTop: number | null = null,
): ScenePlan | null => {
  const probes = trial ? site.trial?.views : undefined;
  const rows = site.levels.flatMap((r) => {
    const patches = probes?.[r.slab_view]?.patches;
    const supports = r.vertical_view ? probes?.[r.vertical_view] : undefined;
    const filterTop = isolated && patches?.length ? isolatedTop : null;
    if (!inZone(r, zone) || (isolated ? siteKey(r) !== isolated : r.separate && !patches?.length))
      return [];
    const base =
      layer !== 'verticals' && (zone === 'all' || r.zone === zone)
        ? (site.views[r.slab_view]?.slabs_m ?? [])
        : [];
    const slabs =
      base.length && patches?.length
        ? patches
            .filter(
              (p) => filterTop === null || (p.top_mm === filterTop && p.thickness_mm !== null),
            )
            .flatMap((p) =>
              p.parts_m.map((part) => ({
                part,
                top: p.top_mm,
                depth: p.thickness_mm,
                cap: p.source === 'frame',
              })),
            )
        : base.map((part) => ({ part, top: r.top_mm, depth: r.thickness_mm, cap: false }));
    const original =
      filterTop === null &&
      layer !== 'slabs' &&
      r.vertical_view &&
      (zone === 'all' || (r.vertical_zone ?? r.zone) === zone)
        ? (site.views[r.vertical_view]?.verticals_m ?? [])
        : [];
    const walls = original.map((part, i) => ({
      part,
      span: supports?.spans_mm?.[i],
      extra: false,
      disputed: false,
    }));
    if (original.length)
      supports?.supports?.forEach((item, i) => {
        if (item.kind === 'unresolved' && !unresolved) return;
        for (const part of item.parts_m)
          walls.push({
            part,
            span: supports.spans_mm?.[original.length + i],
            extra: true,
            disputed: item.kind === 'unresolved',
          });
      });
    return slabs.length || walls.length ? [{ r, slabs, walls }] : [];
  });
  if (!rows.length) return null;
  let x0 = Infinity,
    x1 = -Infinity,
    y0 = Infinity,
    y1 = -Infinity;
  let low = Infinity,
    high = -Infinity;
  for (const { r, slabs, walls } of rows) {
    for (const { top, depth } of slabs) {
      low = Math.min(low, top - (depth ?? 0));
      high = Math.max(high, top);
    }
    for (const { span } of walls) {
      low = Math.min(low, span?.[0] ?? r.top_mm);
      high = Math.max(high, span?.[1] ?? r.vertical_top_mm ?? r.top_mm);
    }
    for (const {
      part: [shell],
    } of [...slabs, ...walls]) {
      for (const [x, y] of shell ?? []) {
        x0 = Math.min(x0, x);
        x1 = Math.max(x1, x);
        y0 = Math.min(y0, y);
        y1 = Math.max(y1, y);
      }
    }
  }
  const zCenterMm = (low + high) / 2;
  const ring = (points: Point2[]) =>
    points.slice(0, -1).map(([x, y]): Point2 => [x - (x0 + x1) / 2, y - (y0 + y1) / 2]);
  const labels = new Map<string, ScenePlan['labels'][number]>();
  const floors = rows.map(({ r, slabs, walls }) => {
    const key = siteKey(r);
    const slabTop = (r.top_mm - zCenterMm) / 1000;
    const wallTop =
      walls.length && r.vertical_top_mm !== null ? (r.vertical_top_mm - zCenterMm) / 1000 : slabTop;
    const levels = slabs.map(({ part: [shell, ...holes], top, depth, cap }) => ({
      shell: ring(shell ?? []),
      holes: holes.map(ring),
      top: (top - zCenterMm) / 1000,
      depth: depth === null ? null : depth / 1000,
      ...(cap ? { probe: 'thickening' as const } : {}),
    }));
    const maskVerticals = walls.map(({ part: [shell, ...holes], span, extra, disputed }) => ({
      shell: ring(shell ?? []),
      holes: holes.map(ring),
      top: span ? (span[1] - zCenterMm) / 1000 : wallTop,
      ...(span ? { depth: (span[1] - span[0]) / 1000 } : {}),
      ...(extra ? { probe: disputed ? ('disputed' as const) : ('addition' as const) } : {}),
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
      slabBottom: levels.reduce((bottom, p) => Math.min(bottom, p.top - (p.depth ?? 0)), slabTop),
      surfaceOnly: r.thickness_mm === null || levels.some((p) => p.depth === null),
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
