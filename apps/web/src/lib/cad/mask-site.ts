import type {
  CadDraftHeightsRead,
  CadDraftLevelHeightRead,
  CadMaskSiteRead,
  CadSiteLevelRead,
  CadSitePatchRead,
} from '@quantor/api-client';

import type { Point2 } from './building3d-geometry';
import { floorTone, type SlabTone } from './building-viewer-colors';
import type { ScenePlan } from './building-viewer-geometry';
import type { MaskLayer } from './slab-preview';

export const siteKey = (row: CadSiteLevelRead) => `${row.slab_view}:${row.top_mm}`;
export const siteLevelName = (row: CadSiteLevelRead, hasZones: boolean) =>
  row.separate && hasZones ? 'Техподполье' : row.label;
export const siteZones = {
  all: 'Весь объект',
  underground: 'Подземная часть',
  podium: 'Стилобат',
  tower: 'Корпуса',
};
export type SiteZone = keyof typeof siteZones;

export const inZone = (row: CadSiteLevelRead, zone: SiteZone) =>
  zone === 'all' || row.zone === zone || row.vertical_zone === zone;

/** Цвет определяет исходный план целиком, даже когда изолирована одна отметка. */
export const slabTone = (
  r: CadSiteLevelRead,
  patch?: CadSitePatchRead,
  tops: number[] = [],
): SlabTone => {
  if (patch?.source === 'frame') return 'thickening';
  if (patch?.source === 'surface') return 'surface';
  if (patch?.source === 'remainder_assumed') return 'assumed';
  if (patch?.source === 'opening') return 'opening';
  if (patch?.source === 'closed_fill') return 'lower';
  if (r.separate) return patch?.top_mm === r.top_mm ? 'lower' : 'step';
  if (r.zone === 'tower') return floorTone(r.grid, r.top_mm);
  if (r.zone === 'podium') {
    if (!patch || tops.length < 2) return 'podium';
    if (patch.top_mm === tops[0]) return 'lower';
    return patch.top_mm === tops.at(-1) ? 'upper' : 'step';
  }
  if (patch && tops.length > 1) {
    if (patch.top_mm === r.top_mm) return 'mezzanine';
    if (patch.top_mm > r.top_mm) return 'parking';
  }
  return 'underground';
};

/** Совместный просмотр только для связанных листов с общей отметкой заливки. */
export const sharedSlab = (site: CadMaskSiteRead, active: CadSiteLevelRead) => {
  const views = site.trial?.views;
  if (!views || active.zone !== 'underground' || active.separate) return;
  const here = views[active.slab_view];
  const tops = new Set(here?.patches?.filter((p) => p.source === 'fill').map((p) => p.top_mm));
  const peers = site.levels.filter((r) => {
    if (r.zone !== 'underground' || r.separate || r.slab_view === active.slab_view) return false;
    const other = views[r.slab_view];
    const lower = active.top_mm < r.top_mm ? here : other;
    const upper = active.top_mm < r.top_mm ? r : active;
    return (
      lower?.pages?.includes(Number(upper.slab_view.split('.')[0])) &&
      other?.patches?.some((p) => p.source === 'fill' && tops.has(p.top_mm))
    );
  });
  return peers.length === 1 ? peers[0] : undefined;
};

/** Общий план может повторяться, а поправки относятся к конкретной отметке. */
export const withDraftHeights = (
  site: CadMaskSiteRead,
  heights?: CadDraftHeightsRead,
): CadMaskSiteRead => {
  if (!heights) return site;
  return {
    ...site,
    levels: site.levels.map((row) => {
      const state = heights.levels[siteKey(row)];
      if (!state) return row;
      return {
        ...row,
        thickness_mm: state.thickness_mm,
        vertical_top_mm: state.height_mm === null ? null : row.top_mm + state.height_mm,
      };
    }),
  };
};

export const hasHeightEstimate = (state?: CadDraftLevelHeightRead) =>
  !!(state?.thickness_mm ?? state?.suggested_thickness_mm) &&
  state.height_mm === null &&
  !!state.suggested_mm;

/** Границы визуальной подсказки, без присвоения высоты стенам и колоннам. */
export const unconfirmedIntervals = (site: CadMaskSiteRead) => {
  const intervals = new Map<string, number>();
  site.levels.forEach((row, i) => {
    const next = site.levels[i + 1];
    if (
      !next ||
      row.separate ||
      next.separate ||
      row.zone !== 'tower' ||
      next.zone !== row.zone ||
      row.grid !== next.grid ||
      !row.vertical_view ||
      row.vertical_top_mm !== null ||
      !site.views[row.vertical_view]?.verticals_m.length
    )
      return;
    const end = next.top_mm - (next.thickness_mm ?? 0);
    if (end > row.top_mm) intervals.set(siteKey(row), end);
  });
  return intervals;
};

export const sitePlan = (
  site: CadMaskSiteRead,
  zone: SiteZone,
  layer: MaskLayer,
  isolated: string | readonly string[] | null,
  trial = false,
  unresolved = false,
  isolatedTop: number | null = null,
  intervals?: ReadonlyMap<string, number>,
  heights?: CadDraftHeightsRead,
  estimates = false,
): ScenePlan | null => {
  const probes = trial ? site.trial?.views : undefined;
  const rows = site.levels.flatMap((r) => {
    const patches = probes?.[r.slab_view]?.patches;
    const tops = [
      ...new Set(patches?.filter((p) => p.source === 'fill').map((p) => p.top_mm)),
    ].sort((a, b) => a - b);
    const supports = r.vertical_view ? probes?.[r.vertical_view] : undefined;
    const filterTop = isolated && patches?.length ? isolatedTop : null;
    const hidden =
      typeof isolated === 'string'
        ? siteKey(r) !== isolated
        : isolated
          ? !isolated.includes(siteKey(r))
          : r.separate && !patches?.length;
    if (!inZone(r, zone) || hidden) return [];
    const state = heights?.levels[siteKey(r)];
    const assumed =
      estimates && layer === 'both' && r.thickness_mm === null && !patches?.length
        ? state?.suggested_thickness_mm
        : null;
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
                tone: slabTone(r, p, tops),
              })),
            )
        : base.map((part) => ({
            part,
            top: r.top_mm,
            depth: assumed ?? r.thickness_mm,
            tone: assumed ? ('assumed' as const) : slabTone(r),
          }));
    const original =
      filterTop === null &&
      layer !== 'slabs' &&
      r.vertical_view &&
      (zone === 'all' || (r.vertical_zone ?? r.zone) === zone)
        ? (site.views[r.vertical_view]?.verticals_m ?? [])
        : [];
    const guess = estimates && hasHeightEstimate(state) ? state?.suggested_mm : null;
    const walls = original.map((part, i) => {
      const manual = state?.parts_mm[String(i)] ?? (state?.manual ? state.height_mm : null);
      const depth = manual ?? guess;
      const span: [number, number] | null | undefined = depth
        ? [r.top_mm, r.top_mm + depth]
        : supports?.spans_mm?.[i];
      return {
        part,
        span,
        probe: manual ? ('edited' as const) : guess ? ('estimate' as const) : undefined,
        extra: false,
        disputed: false,
      };
    });
    if (original.length)
      supports?.supports?.forEach((item, i) => {
        if (item.kind === 'unresolved' && !unresolved) return;
        for (const part of item.parts_m)
          walls.push({
            part,
            span: supports.spans_mm?.[original.length + i],
            probe: undefined,
            extra: true,
            disputed: item.kind === 'unresolved',
          });
      });
    return slabs.length || walls.length ? [{ r, slabs, walls, assumed }] : [];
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
  const explodedLabels: ScenePlan['labels'][number][] = [];
  const floors = rows.map(({ r, slabs, walls, assumed }) => {
    const key = siteKey(r);
    const intervalEnd = !isolated && layer === 'both' ? intervals?.get(key) : undefined;
    const slabTop = (r.top_mm - zCenterMm) / 1000;
    const wallTop =
      walls.length && r.vertical_top_mm !== null ? (r.vertical_top_mm - zCenterMm) / 1000 : slabTop;
    const levels = slabs.map(({ part: [shell, ...holes], top, depth, tone }) => ({
      shell: ring(shell ?? []),
      holes: holes.map(ring),
      top: (top - zCenterMm) / 1000,
      depth: depth === null ? null : depth / 1000,
      tone,
    }));
    const maskVerticals = walls.map(
      ({ part: [shell, ...holes], span, extra, disputed, probe }) => ({
        shell: ring(shell ?? []),
        holes: holes.map(ring),
        top: span ? (span[1] - zCenterMm) / 1000 : wallTop,
        ...(span ? { depth: (span[1] - span[0]) / 1000 } : {}),
        probe: extra ? (disputed ? ('disputed' as const) : ('addition' as const)) : probe,
      }),
    );
    const title =
      r.zone === 'tower' && r.grid
        ? `К${r.grid}`
        : r.zone === 'underground' && slabs.length
          ? 'Подземная часть'
          : null;
    if (zone === 'underground' && !isolated) {
      const name = siteLevelName(r, !!probes?.[r.slab_view]?.patches?.length).split(' · ')[0];
      explodedLabels.push({
        text: `${name} · ${r.slab_view}`,
        compactText: name,
        key,
        floorKey: key,
        x: -(x1 - x0) * 0.32,
        y: slabTop + 1,
        z: 0,
      });
    }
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
      ...(intervalEnd !== undefined ? { intervalTop: (intervalEnd - zCenterMm) / 1000 } : {}),
      wallTop,
      volumeTop: maskVerticals.reduce(
        (upper, p) => Math.max(upper, p.top),
        levels.reduce((upper, p) => Math.max(upper, p.top), wallTop),
      ),
      slabBottom: levels.reduce((bottom, p) => Math.min(bottom, p.top - (p.depth ?? 0)), slabTop),
      surfaceOnly: (r.thickness_mm === null && !assumed) || levels.some((p) => p.depth === null),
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
    siteModel: true,
    minExplodeGapM: zone === 'underground' ? Math.min(x1 - x0, y1 - y0) * 0.22 : 0,
    labels: isolated ? [] : [...labels.values()],
    ...(explodedLabels.length ? { explodedLabels } : {}),
    zCenterMm,
    size: { width: x1 - x0, depth: y1 - y0, height: (high - low) / 1000 },
  };
};
