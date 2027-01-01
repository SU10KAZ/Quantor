import type {
  CadBuilding3dFloorRead,
  FacadeBindingRead,
  FacadeElementV2,
  FacadeLegendItemRead,
  FacadesRead,
  FacadeTakeoffRead,
  FacadeViewRead,
} from '@quantor/api-client';

/** Синтетические данные оболочки фасада для тестов: один вид, одна грань, один этаж. */

type Box = [number, number, number, number];
const box: Box = [0.1, 0.1, 0.2, 0.2];

const element = (
  element_id: string,
  element_kind: FacadeElementV2['element_kind'],
  over: Partial<FacadeElementV2> = {},
): FacadeElementV2 => ({ element_id, element_kind, bbox: box, status: 'accepted', ...over });

/** По одному элементу на каждый слой листа; высоты заданы только у окна и зоны `z1`. */
export const FACADE_ELEMENTS: FacadeElementV2[] = [
  element('w1', 'window', {
    bbox: [0.2, 0.3, 0.3, 0.5],
    status: 'candidate',
    z_bottom_mm: 900,
    z_top_mm: 2400,
  }),
  element('v1', 'curtain_wall'),
  element('b1', 'balcony'),
  element('p1', 'plinth'),
  element('c1', 'belt_course'),
  element('z1', 'cladding_zone', {
    bbox: [0.1, 0.1, 0.6, 0.9],
    system: 'nvf',
    z_bottom_mm: 0,
    z_top_mm: 9000,
  }),
  element('z2', 'cladding_zone', { system: 'unknown' }),
];

export const facadeView = (over: Partial<FacadeViewRead> = {}): FacadeViewRead => ({
  id: 'a',
  axes: [{ label: '1', x: 0.1, y: 0.9, u_mm: 0 }],
  axis_from: '1',
  axis_to: '8',
  bbox: [0.05, 0.05, 0.95, 0.95],
  body: 'vector',
  corps: '9',
  section: null,
  decided_at: null,
  decided_by: null,
  elements_v2: FACADE_ELEMENTS,
  floors: [{ bbox: box, floor: 2, label: '2 этаж', mark_mm: 3000 }],
  ground_line_points: [
    [0.1, 0.9],
    [0.9, 0.9],
  ],
  job_id: 'j',
  marks: [{ bbox: box, text: '+3,000', value_mm: 3000, used: true }],
  mm_per_pt: 10,
  page_index: 4,
  residual_mm: 1,
  scale_status: 'fitted',
  seq: 0,
  status: 'accepted',
  title: 'Фасад 1-8',
  view_key: 'k',
  window_count: 1,
  windows: [],
  ...over,
});

export const FACADE_LEGEND_ITEM: FacadeLegendItemRead = {
  id: 'l1',
  created_at: '2026-12-30T10:00:00Z',
  decided_at: null,
  decided_by: null,
  fill_rgb: [200, 200, 200],
  finish_thickness_mm: null,
  job_id: 'j',
  label: 'Серая панель',
  legend_key: 'k1',
  reveal_depth_mm: null,
  revision_id: 'rev',
  status: 'candidate',
  system: 'nvf',
};

/** Вся ширина листа - 10 м грани `e1`, наружу - вниз по плану. */
export const FACADE_BINDING: FacadeBindingRead = {
  id: 'bind',
  facade_view_id: 'a',
  group_key: 'k9s3',
  binding_status: 'linked',
  axis_transform: { max_deviation_mm: 12 },
  covered_edge_ids: ['e1', 'e2'],
  segments: [
    {
      edge_id: 'e1',
      start_mm: [0, 0],
      end_mm: [10000, 0],
      normal: [0, -1],
      c0_mm: 0,
      c1_mm: 10000,
      z_bottom_mm: 0,
      z_top_mm: 3000,
      a: 10000,
      b: 0,
    },
  ],
  issues: null,
  created_at: '2026-12-30T10:00:00Z',
  updated_at: '2026-12-30T10:00:00Z',
  decided_at: null,
  decided_by: null,
};

export const FACADE_TAKEOFF: FacadeTakeoffRead = {
  incomplete: true,
  objects: [],
  unavailable: [],
  warnings: ['facade_binding_conflict', 'facade_reveal_depth_missing'],
  views: [
    {
      axes_label: '1-8',
      binding_status: 'linked',
      curtain_walls: [],
      elements: [
        {
          deducted_element_ids: ['w1'],
          element_id: 'z1',
          element_kind: 'cladding_zone',
          global_id: null,
          material_label: null,
          s_deducted_m2: 19.5,
          s_gross_m2: 120,
          s_net_m2: 100.5,
          system: 'nvf',
        },
      ],
      group_key: 'k9s3',
      incomplete: true,
      job_id: 'j',
      l_drip_m: 0,
      l_reveals_m: 0,
      page_index: 4,
      revision_id: 'rev',
      s_reveals_m2: null,
      s_silhouette_m2: 130,
      s_unclassified_m2: 10,
      section: null,
      seq: 0,
      title: 'Фасад 1-8',
      view_id: 'a',
      view_key: 'k',
      warnings: [],
      windows: [],
    },
  ],
};

export const facadesRead = (over: Partial<FacadesRead> = {}): FacadesRead => ({
  revision_id: 'rev',
  job: null,
  result_job_id: 'j',
  views: [facadeView()],
  issues: [],
  legend_items: [FACADE_LEGEND_ITEM],
  bindings: [],
  ...over,
});

export const FACADE_FLOOR: CadBuilding3dFloorRead = {
  job_id: 'j1',
  revision_id: 'r1',
  document_id: 'd1',
  page_index: 0,
  view: 0,
  label: '1 этаж',
  elevation_known: true,
  base_z_mm: 0,
  floor_z_mm: 0,
  floor_height_mm: 3000,
  floor_height_known: true,
  slab_thickness_mm: 200,
  slab_thickness_known: true,
  outline: [
    [0, 0],
    [10000, 0],
    [10000, 6000],
    [0, 6000],
  ],
  outline_source: 'slab',
  bbox: null,
  corps: '9',
  section: '3',
  group_key: 'k9s3',
  group_label: 'К9 · С3',
  offset_mm: [0, 0],
  alignment: 'reference',
  alignment_axes: [],
  alignment_message: null,
  walls: [],
};
