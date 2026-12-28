import type {
  CadWaterproofingTemplateRead,
  CadWetExplRead,
  CadWetRoomRead,
  CadWetSheetRead,
  CadWetSumRead,
  CadWetTotalsRead,
  CadWetUnplacedRead,
} from '@quantor/api-client';

import type { IWetManual } from './types';

/** Вымышленные данные раздела «Мокрые помещения» для тестов. */

export const WET_PARAMS = {
  projectId: 'p1',
  revisionId: 'rev1',
  jobId: 'j1',
  pageIndex: 0,
  view: 1,
  attempt: 1,
};

/** Санузел 2 × 2 м с дверью 0,8 м на нижней стороне. */
export const wetRoom = (patch: Partial<CadWetRoomRead> = {}): CadWetRoomRead => ({
  id: 'r1',
  kind: 'room',
  mark: '101',
  name: 'С/у',
  section_title: '',
  mark_mm: [1000, 1000],
  room_class: 'bathroom',
  auto_class: 'bathroom',
  owner: 'apartment',
  auto_owner: 'apartment',
  area_m2: 4,
  expl_area_m2: 4.1,
  zone_label_m2: null,
  perimeter_m: 8,
  upstand_length_m: 7.2,
  upstand_mm: null,
  upstand_m2: null,
  total_m2: null,
  shell: [
    [0, 0],
    [2000, 0],
    [2000, 2000],
    [0, 2000],
  ],
  holes: [],
  openings: [
    {
      kind: 'door',
      width_mm: 800,
      line: [
        [600, 0],
        [1400, 0],
      ],
      opening_id: 'd1',
    },
  ],
  open_edges: [],
  wall_ids: [],
  overlaps_with: [],
  overlaps_views: [],
  linked_mark_id: null,
  status: 'ok',
  reasons: [],
  decision: null,
  counted: false,
  conflict: false,
  basis: null,
  template_id: null,
  template_name: null,
  suggested_template_id: null,
  previous: null,
  ...patch,
});

export const wetSum = (rooms: number, floor = 0, upstand: number | null = 0): CadWetSumRead => ({
  rooms,
  floor_m2: floor,
  upstand_m2: upstand,
  total_m2: upstand === null ? null : floor + upstand,
});

export const wetTotals = (patch: Partial<CadWetTotalsRead> = {}): CadWetTotalsRead => ({
  accepted: wetSum(0),
  requirement: wetSum(0),
  assumption: wetSum(0),
  owner: wetSum(0),
  unreviewed: wetSum(0),
  no_template: wetSum(0),
  disputed: wetSum(0),
  unknown: wetSum(0),
  excluded: wetSum(0),
  ...patch,
});

export const wetMark = (patch: Partial<CadWetUnplacedRead> = {}): CadWetUnplacedRead => ({
  id: 'mark-001',
  mark: '109',
  name: 'Постирочная',
  section_title: '',
  room_class: 'laundry',
  owner: 'mop',
  reason: 'not_closed',
  mark_mm: [6000, 1000],
  expl_area_m2: 6.5,
  whole_kitchen: false,
  covered_by: null,
  decision: null,
  unresolved: true,
  ...patch,
});

/** Санузел из экспликации, которого на плане не нашли. */
export const wetExpl = (patch: Partial<CadWetExplRead> = {}): CadWetExplRead => ({
  id: 'expl-001',
  mark: '1-2/3',
  name: 'С/У',
  section_title: '',
  expl_area_m2: 3.25,
  room_class: 'bathroom',
  owner: 'apartment',
  whole_kitchen: false,
  covered: false,
  decision: null,
  unresolved: true,
  ...patch,
});

export const wetSheet = (patch: Partial<CadWetSheetRead> = {}): CadWetSheetRead => ({
  revision_id: 'rev1',
  page_index: 0,
  view: 1,
  walls_sha256: 'sha-1',
  status: 'ok',
  message: null,
  rooms: [wetRoom()],
  unplaced: [],
  expl_unplaced: [],
  other_rooms: 0,
  other_unplaced: 0,
  expl_absent_rows: 0,
  marks_total: 1,
  lost_decisions: 0,
  incomplete: false,
  totals: wetTotals({ unreviewed: wetSum(1, 4, null) }),
  warnings: [],
  ...patch,
});

export const wetTemplate = (
  patch: Partial<CadWaterproofingTemplateRead> = {},
): CadWaterproofingTemplateRead => ({
  id: 't1',
  project_id: 'p1',
  scope: 'rooms',
  name: 'Обмазочная',
  work: 'Гидроизоляция пола',
  material: 'Мастика',
  coats: 2,
  thickness_mm: 3,
  upstand_mm: 200,
  basis: 'requirement',
  room_classes: ['bathroom', 'laundry'],
  owners: ['apartment', 'mop'],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  ...patch,
});

export const wetManual = (patch: Partial<IWetManual> = {}): IWetManual => ({
  disabledReason: null,
  seed: null,
  lost: null,
  contour: null,
  onStart: () => undefined,
  onSideChange: () => undefined,
  onRedraw: () => undefined,
  onCancel: () => undefined,
  ...patch,
});
