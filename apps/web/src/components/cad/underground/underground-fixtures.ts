import type { CadWaterproofingTemplateRead } from '@quantor/api-client';

import type { Ledger, Part } from './types';

/** Вымышленные данные для тестов. */

export const SHA = 'a'.repeat(64);
const DATE = '2026-12-26T00:00:00Z';

export const undergroundPart = (patch: Partial<Part> = {}): Part => ({
  id: 'slab-1',
  kind: 'slab',
  name: 'Плита 1',
  source_note: 'Лист 7',
  assumption: false,
  assumed: false,
  decision: null,
  template_id: null,
  template_name: null,
  sheet: { revision_id: 'r1', page_index: 0 },
  points: [
    [0.1, 0.1],
    [0.5, 0.1],
    [0.5, 0.5],
  ],
  params: { kind: 'slab' },
  length_m: null,
  height_mean_m: null,
  height_min_m: null,
  height_max_m: null,
  doors_m2: null,
  raise_m2: null,
  rows_m2: [],
  area_m2: 1200.5,
  ground_gap_m: null,
  cut_m2: null,
  cut_m: null,
  reasons: [],
  overlaps_with: [],
  counted: false,
  created_at: DATE,
  updated_at: DATE,
  ...patch,
});

/** Стена с отметками земли: длина и высоты посчитаны. */
export const undergroundWall = (patch: Partial<Part> = {}): Part =>
  undergroundPart({
    id: 'wall-1',
    kind: 'wall',
    name: 'Стена по оси А',
    params: {
      kind: 'wall',
      location: 'facade',
      bottom_mm: null,
      ground: [
        { at_mm: 0, elevation_mm: 158400 },
        { at_mm: 12500, elevation_mm: 157900 },
      ],
    },
    points: [
      [0.1, 0.1],
      [0.5, 0.1],
    ],
    length_m: 12.5,
    height_mean_m: 5.1,
    height_min_m: 4.8,
    height_max_m: 5.4,
    area_m2: 63.75,
    ...patch,
  });

/** Место, где стены по проекту нет: есть длина, площади нет, и в итог оно не входит. */
export const undergroundAbsent = (patch: Partial<Part> = {}): Part =>
  undergroundPart({
    id: 'absent-1',
    kind: 'wall',
    name: 'Стена по оси В',
    source_note: 'Разрез 1-1',
    params: {
      kind: 'wall',
      location: 'facade',
      absent: true,
      bottom_mm: null,
      ground: [],
      top: [],
    },
    points: [
      [0.1, 0.5],
      [0.5, 0.5],
    ],
    length_m: 8.5,
    area_m2: 0,
    ...patch,
  });

export const undergroundLedger = (patch: Partial<Ledger> = {}): Ledger => ({
  project_id: 'p1',
  sha256: SHA,
  settings: { zero_abs_mm: 160000, raise_mm: 300, slab_top_mm: -7200, joints: [] },
  parts: [],
  totals: {
    accepted: null,
    assumption: null,
    no_template: null,
    unreviewed: null,
    excluded: null,
    left_out: 0,
    by_kind: [],
  },
  incomplete: true,
  warnings: [],
  ...patch,
});

export const undergroundTemplate = (
  patch: Partial<CadWaterproofingTemplateRead> = {},
): CadWaterproofingTemplateRead => ({
  id: 't1',
  project_id: 'p1',
  scope: 'underground',
  name: 'Рулонная',
  work: 'Оклеечная гидроизоляция',
  material: 'Рулонный материал',
  coats: 2,
  thickness_mm: null,
  upstand_mm: null,
  basis: 'requirement',
  room_classes: [],
  owners: [],
  created_at: DATE,
  updated_at: DATE,
  ...patch,
});
