import type {
  ProjectVolumeGroupRead,
  ProjectVolumeObjectRead,
  ProjectVolumeSourceRead,
  ProjectVolumesRead,
  VorFillItemRead,
  VorFillRead,
  VorSourceFloorRead,
} from '@quantor/api-client';

import { vorItem } from '@/lib/cad/vor-fixtures';

/** Синтетические «Объёмы» для тестов: кладка 200 мм на трёх этажах, один лист не принят. */

export const floorPart = (floor: number | null, value: number): VorSourceFloorRead => ({
  floor,
  label: floor === null ? 'Кровля' : `${floor} этаж`,
  quantities: [{ unit: 'm3', value }],
});

export const volumeSource = (
  patch: Partial<ProjectVolumeSourceRead> = {},
): ProjectVolumeSourceRead => ({
  label: 'АР1.1, лист 18',
  revision_id: 'r1',
  job_id: 'j1',
  page_index: 17,
  view: 1,
  note: null,
  sheet_id: 's18',
  state: 'done',
  floors: [floorPart(16, 28.7)],
  quantities: [{ unit: 'm3', value: 28.7 }],
  incomplete: false,
  ...patch,
});

export const volumeObject = (
  patch: Partial<ProjectVolumeObjectRead> = {},
): ProjectVolumeObjectRead => ({
  group_key: 'masonry|200|',
  title: 'Кладка, 200 мм',
  quantities: [
    { unit: 'm3', value: 86.1 },
    { unit: 'm2', value: 430.5 },
  ],
  incomplete: false,
  sources: [
    volumeSource({
      label: 'АР1.1, лист 17',
      page_index: 16,
      floors: [floorPart(14, 28.7), floorPart(15, 28.7)],
      quantities: [{ unit: 'm3', value: 57.4 }],
    }),
    volumeSource({ state: 'review' }),
  ],
  note: null,
  split: {
    accepted: [
      { unit: 'm3', value: 57.4 },
      { unit: 'm2', value: 287 },
    ],
    accepted_incomplete: false,
    review: [
      { unit: 'm3', value: 28.7 },
      { unit: 'm2', value: 143.5 },
    ],
    review_incomplete: false,
  },
  ...patch,
});

export const volumeGroup = (
  patch: Partial<ProjectVolumeGroupRead> = {},
): ProjectVolumeGroupRead => ({
  kind: 'masonry',
  title: 'Кладка',
  quantities: [{ unit: 'm3', value: 86.1 }],
  incomplete: false,
  incomplete_reason: null,
  unavailable: null,
  objects: [volumeObject()],
  split: {
    accepted: [{ unit: 'm3', value: 57.4 }],
    accepted_incomplete: false,
    review: [{ unit: 'm3', value: 28.7 }],
    review_incomplete: false,
  },
  gaps: [],
  ...patch,
});

export const projectVolumes = (patch: Partial<ProjectVolumesRead> = {}): ProjectVolumesRead => ({
  computed_at: '2026-12-25T09:20:00Z',
  stale: false,
  sheets_counted: 2,
  groups: [volumeGroup()],
  warnings: [],
  skipped_sheets: [],
  job: null,
  ...patch,
});

export const fillItem = (
  patch: Partial<VorFillItemRead> & { readonly id: string },
): VorFillItemRead => {
  const { id, ...rest } = patch;
  return {
    item: vorItem({ id, name: `Позиция ${id}`, quantity: 90, unit: 'м3' }),
    status: 'differs',
    customer_quantity: 90,
    unit: 'm3',
    quantor_quantity: 86.1,
    accepted_quantity: 86.1,
    review_quantity: 0,
    awaiting: false,
    incomplete: false,
    difference: -3.9,
    difference_percent: -4.3,
    group_keys: ['masonry|200|'],
    missing_group_keys: [],
    sources: [volumeSource()],
    note: null,
    ...rest,
  };
};

export const vorFill = (patch: Partial<VorFillRead> = {}): VorFillRead => ({
  document_id: 'd1',
  has_vor: true,
  items: [fillItem({ id: 'a' })],
  unlinked: [],
  objects: [],
  unavailable: [],
  warnings: [],
  skipped_sheets: [],
  ...patch,
});
