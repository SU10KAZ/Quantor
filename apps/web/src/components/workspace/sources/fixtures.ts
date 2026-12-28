import type {
  TenderSourceCalcRead,
  TenderSourceSheetDetailRead,
  TenderSourceSheetRead,
} from '@quantor/api-client';

/** Синтетические данные листа-источника для тестов. Лист 1000 x 500 pt, 10 мм в точке. */

export const sourceRow = (patch: Partial<TenderSourceSheetRead> = {}): TenderSourceSheetRead => ({
  revision_id: 'r1',
  page_index: 0,
  title: 'План 2 этажа',
  kind: 'plan',
  disciplines: ['eom'],
  places: ['Секция 1', 'Секция 2', 'Паркинг'],
  views: [{ view_key: 'r1:0:1', label: 'Секция 1' }],
  calcs: 1,
  rows: 2,
  marks: 2,
  ...patch,
});

export const sourceCalc = (patch: Partial<TenderSourceCalcRead> = {}): TenderSourceCalcRead => ({
  calc_id: 'calc-1',
  version_id: 'v-1',
  title: 'Силовые сети',
  number: 1,
  label: 'v1',
  system: 'power',
  discipline: 'eom',
  base_stale: false,
  places: [
    { label: 'Секция 1', area_pt: [0, 0, 960, 500], floors: ['2'], max_mm: 10, view_key: 'k' },
  ],
  rows: [
    {
      code: 'E-1',
      name: 'Кабель ВВГнг',
      unit: 'м',
      qty: 1234.5,
      basis: 'geometry',
      note: 'с запасом на разделку',
      group: null,
      per_floor: [],
      view_keys: [],
    },
  ],
  marks: [
    { area_pt: [100, 100, 300, 200], text: 'ЩЭ-1', codes: ['E-1'], ids: [] },
    { area_pt: [120, 120, 160, 140], text: 'ЩЭ-1.1', codes: ['E-1'], ids: [] },
  ],
  // Линия y = 400 pt (y_мм = -4000) от x = 500 до 900 pt.
  polylines: [
    {
      id: 'p1',
      kind: 'cable',
      layer: 'C',
      system: 'power',
      pts: [
        [5000, -4000, 0],
        [9000, -4000, 0],
      ],
    },
  ],
  elements: [],
  ...patch,
});

export const sourceDetail = (
  patch: Partial<TenderSourceSheetDetailRead> = {},
): TenderSourceSheetDetailRead => ({
  revision_id: 'r1',
  page_index: 0,
  title: 'План 2 этажа',
  kind: 'plan',
  mm_per_pt: 10,
  calcs: [sourceCalc()],
  ...patch,
});
