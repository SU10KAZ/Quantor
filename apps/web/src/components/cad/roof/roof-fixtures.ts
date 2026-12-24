import type { CadRoofAreaRead, CadRoofSheetRead, CadRoofTemplateRead } from '@quantor/api-client';

export const roofArea = (patch: Partial<CadRoofAreaRead> = {}): CadRoofAreaRead => ({
  id: 'r1',
  area_m2: 50,
  perimeter_m: 30,
  holes_perimeter_m: 0,
  shell: [
    [0, 0],
    [1000, 0],
    [1000, 1000],
    [0, 1000],
  ],
  holes: [],
  low_mm: 99050,
  high_mm: 99250,
  other_marks_mm: [],
  slopes_permille: [15],
  evidence: 'slope_label',
  source: 'facets',
  decision: null,
  conflict: false,
  template_id: null,
  template_name: null,
  layers: [],
  outdated_m2: null,
  previous_template_id: null,
  ...patch,
});

export const roofSheet = (patch: Partial<CadRoofSheetRead> = {}): CadRoofSheetRead => ({
  revision_id: 'r1',
  page_index: 0,
  view: 1,
  walls_sha256: 'sha-1',
  status: 'ok',
  is_roof_sheet: true,
  message: null,
  areas: [roofArea()],
  accepted_m2: 0,
  unreviewed_m2: 50,
  excluded_m2: 0,
  no_template_m2: 0,
  lost_decisions: 0,
  warnings: [],
  ...patch,
});

export const roofTemplate = (patch: Partial<CadRoofTemplateRead> = {}): CadRoofTemplateRead => ({
  id: 't1',
  project_id: 'p1',
  name: 'Кровля 1',
  layers: [
    { work: 'Пароизоляция', material: 'плёнка', thickness_mm: null, coats: 1, by_slope: false },
    { work: 'Утепление', material: 'XPS', thickness_mm: 100, coats: 2, by_slope: false },
  ],
  created_at: '2026-12-24T00:00:00Z',
  updated_at: '2026-12-24T00:00:00Z',
  ...patch,
});

export const ROOF_PARAMS = {
  projectId: 'p1',
  revisionId: 'r1',
  jobId: 'j1',
  attempt: 1,
  pageIndex: 0,
  view: 1,
};
