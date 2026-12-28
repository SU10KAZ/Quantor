import type {
  CadFloorGroupRead,
  CadFloorSheetRead,
  CadFloorStateRead,
  CadProjectFloorsRead,
} from '@quantor/api-client';

import type { SheetState } from '@/lib/cad/sheet-state';

/** Заготовки ответа по этажам для тестов. */

export const testSheet = (
  page: number,
  state: SheetState,
  patch: Partial<CadFloorSheetRead> = {},
): CadFloorSheetRead => ({
  document_id: 'd1',
  revision_id: 'r1',
  page_index: page,
  section: 'ar',
  sheet_id: `s${page}`,
  state,
  title: `План ${page} этажа`,
  ...patch,
});

const countsOf = (sheets: readonly CadFloorSheetRead[]) => {
  const count = (state: SheetState): number =>
    new Set(
      sheets
        .filter((sheet) => sheet.state === state)
        .map((sheet) => `${sheet.revision_id}:${sheet.page_index}`),
    ).size;
  const parts = {
    sheets_done: count('done'),
    sheets_review: count('review'),
    sheets_failed: count('failed'),
    sheets_running: count('running'),
    sheets_idle: count('idle'),
  };
  return { ...parts, sheets_total: Object.values(parts).reduce((sum, value) => sum + value, 0) };
};

export const testFloor = (
  floor: number | null,
  sheets: readonly CadFloorSheetRead[],
  label = `${floor} этаж`,
): CadFloorStateRead => ({ floor, label, sheets: [...sheets], ...countsOf(sheets) });

export const testGroup = (
  floors: readonly CadFloorStateRead[],
  patch: Partial<CadFloorGroupRead> = {},
): CadFloorGroupRead => ({
  key: 'k1',
  label: 'Корпус 1',
  corps: '1',
  section: null,
  floors: [...floors],
  ...patch,
});

export const testFloors = (
  groups: readonly CadFloorGroupRead[],
  patch: Partial<CadProjectFloorsRead> = {},
): CadProjectFloorsRead => {
  const unknown = patch.unknown_floor ?? [];
  const sheets = [
    ...groups.flatMap((group) => group.floors.flatMap((floor) => floor.sheets)),
    ...unknown,
  ];
  return {
    groups: [...groups],
    unknown_floor: unknown,
    next_review: sheets.find((sheet) => sheet.state === 'review') ?? null,
    ...countsOf(sheets),
    ...patch,
  };
};
