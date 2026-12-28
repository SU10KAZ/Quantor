import type { CadSlabFloorRead, CadSlabPreviewRead } from '@quantor/api-client';

import type { Point2 } from './building3d-geometry';
import { floorTone } from './building-viewer-colors';
import type { ScenePlan } from './building-viewer-geometry';
import { stairDirection, steps } from './stair-preview';

export type MaskLayer = 'both' | 'verticals' | 'slabs';

export const slabPlan = (
  data: CadSlabPreviewRead,
  rows: CadSlabFloorRead[],
  layer: MaskLayer | 'stairs' = 'both',
  /** Передать id вертикалей в сцену для выбора; «Здание» их не берёт: копии этажей общие. */
  withIds = false,
): ScenePlan => {
  const stairsOnly = layer === 'stairs';
  const stairs = (layer === 'both' || stairsOnly ? (data.stairs ?? []) : []).filter((s) =>
    rows.some(
      (r) =>
        r.grid === s.grid &&
        r.view === s.view &&
        r.floor === s.floor &&
        r.vertical_top_mm !== null &&
        !r.contact_hold &&
        s.top_mm > r.top_mm,
    ),
  );
  const focus = stairsOnly && stairs.length > 0;
  let left = Infinity,
    bottom = Infinity,
    right = -Infinity,
    top = -Infinity;
  const low = Math.min(...rows.map((row) => row.top_mm - row.thickness_mm));
  const high = Math.max(
    ...rows.map((row) => row.vertical_top_mm ?? row.top_mm),
    ...stairs.map((s) => s.top_mm),
  );
  const zCenterMm = (low + high) / 2;
  for (const key of new Set(rows.map((row) => row.view))) {
    const contours = focus
      ? stairs
          .filter((s) => s.view === key)
          .flatMap((s) => [[s.landing_m], [s.lower_m.flat()], [s.upper_m.flat()]])
      : [
          ...(data.shapes_m[key] ?? []),
          ...(data.verticals_m[key] ?? []).flatMap((element) => element.polygons_m),
        ];
    for (const [shell] of contours) {
      for (const [x, y] of shell ?? []) {
        left = Math.min(left, x);
        right = Math.max(right, x);
        bottom = Math.min(bottom, y);
        top = Math.max(top, y);
      }
    }
  }
  // В срезе кольца замкнуты, THREE получает открытые кольца без повторной вершины.
  const center = ([x, y]: Point2): Point2 => [x - (left + right) / 2, y - (bottom + top) / 2];
  const ring = (points: Point2[]) => points.slice(0, -1).map(center);
  return {
    zCenterMm,
    startDirection: focus && stairs[0] ? stairDirection(stairs[0]) : undefined,
    labels: [],
    size: { width: right - left, depth: top - bottom, height: (high - low) / 1000 },
    floors: rows.map((row) => {
      const slabTop = (row.top_mm - zCenterMm) / 1000;
      const wallTop = ((row.vertical_top_mm ?? row.top_mm) - zCenterMm) / 1000;
      const pairs = stairs.filter(
        (s) => s.floor === row.floor && s.grid === row.grid && s.view === row.view,
      );
      const stairLevels = pairs.flatMap((s) =>
        steps(s, slabTop, (s.top_mm - zCenterMm) / 1000, center),
      );
      const maskVerticals =
        layer === 'slabs' || stairsOnly
          ? []
          : (data.verticals_m[row.view] ?? []).flatMap((element) =>
              element.polygons_m.map(([shell, ...holes]) => ({
                ...(withIds && { id: element.id }),
                shell: ring(shell ?? []),
                holes: holes.map(ring),
                top: wallTop,
              })),
            );
      const levels = (data.shapes_m[row.view] ?? []).map(([shell, ...holes]) => ({
        shell: ring(shell ?? []),
        holes: holes.map(ring),
        top: slabTop,
      }));
      return {
        key: String(row.floor),
        tone: floorTone(row.grid, row.top_mm),
        floor: { base_z_mm: row.top_mm },
        slabTop,
        slabBottom: slabTop - row.thickness_mm / 1000,
        volumeTop: Math.max(wallTop, ...stairLevels.map((s) => s.top)),
        wallTop,
        maskVerticals,
        stairs: stairLevels,
        hideSlab: layer === 'verticals' || stairsOnly,
        walls: [],
        windows: [],
        levels,
        shell: levels[0]?.shell ?? [],
      };
    }),
  };
};

export const slabCsv = (data: CadSlabPreviewRead): string => {
  const decimal = (n: number) => n.toFixed(6).replace('.', ',');
  return (
    '\ufeff' +
    [
      'Статус;Корпус;Этаж;Страница;Вид;Разрез (стр.);Верх, мм;Толщина, мм;Нетто, м²;Базовая плита, м³;Внутренние кольца;Срез SHA-256',
      ...data.floors.map((row) =>
        [
          'Сценарий, не принято',
          row.grid,
          row.floor,
          ...row.view.split('.'),
          row.section_page,
          row.top_mm,
          row.thickness_mm,
          decimal(row.area_m2),
          decimal(row.volume_m3),
          row.holes,
          data.inputs_sha256,
        ].join(';'),
      ),
    ].join('\r\n')
  );
};
