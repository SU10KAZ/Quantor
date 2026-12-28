import { describe, expect, it } from 'vitest';

import { isStateByMask, isVolumeOnly, mergedSheetState, type SheetState } from './sheet-state';

/** Те же случаи, что `MERGED_CASES` в apps/api/tests/test_cad_sheet_state.py; номера - строки правила. */
const CASES: readonly (readonly [
  cad: SheetState | null,
  status: string | null,
  hasMasks: boolean,
  running: boolean,
  expected: SheetState,
])[] = [
  // 1. Маски приняты человеком: важнее любого состояния CAD и идущего задания.
  [null, 'approved', true, false, 'done'],
  ['failed', 'approved', true, false, 'done'],
  ['running', 'approved', true, true, 'done'],
  // 2. Маски есть, но не приняты.
  [null, 'ready', true, false, 'review'],
  [null, 'needs_review', true, false, 'review'],
  ['done', 'ready', true, false, 'review'],
  ['running', 'needs_review', true, true, 'review'],
  // 3. Масок нет: строка КР работу CAD не перекрывает.
  ['done', 'ready', false, false, 'done'],
  ['done', 'approved', false, false, 'done'],
  ['done', 'pending', false, true, 'done'],
  ['review', 'failed', false, false, 'review'],
  ['running', 'failed', false, false, 'running'],
  ['failed', 'pending', false, true, 'failed'],
  ['done', null, false, false, 'done'],
  ['done', null, false, true, 'done'],
  // 4. Отказ КР, работы CAD нет; идущее задание его не прячет.
  [null, 'failed', false, false, 'failed'],
  ['idle', 'failed', false, false, 'failed'],
  ['idle', 'failed', false, true, 'failed'],
  // 5. Задание тома идёт.
  [null, 'pending', false, true, 'running'],
  ['idle', 'ready', false, true, 'running'],
  // 6. Остальное, в том числе `pending` без задания и лист без строки КР.
  [null, 'pending', false, false, 'idle'],
  ['idle', 'ready', false, false, 'idle'],
  ['idle', 'approved', false, false, 'idle'],
  ['idle', null, false, true, 'idle'],
  [null, null, false, true, 'idle'],
  [null, null, false, false, 'idle'],
];

const maskOf = (status: string | null, hasMasks: boolean) =>
  status === null ? null : { mask_status: status, has_masks: hasMasks };

describe('mergedSheetState', () => {
  it.each(CASES)(
    'CAD %s, маска %s (контуры: %s), задание идёт: %s - %s',
    (cad, status, hasMasks, running, expected) => {
      expect(mergedSheetState(cad, maskOf(status, hasMasks), running)).toBe(expected);
    },
  );
});

describe('isVolumeOnly', () => {
  const kr = { mask_status: 'approved', has_masks: true };

  it('строка КР без работ CAD - лист тома КР', () => {
    expect(isVolumeOnly(null, kr)).toBe(true);
    expect(isVolumeOnly({ state: 'idle', convert: null }, kr)).toBe(true);
  });

  it('CAD на листе запускали или строки КР нет - шаги АР остаются', () => {
    expect(isVolumeOnly({ state: 'running', convert: null }, kr)).toBe(false);
    expect(isVolumeOnly({ state: 'idle', convert: null }, null)).toBe(false);
    expect(isVolumeOnly(null, null)).toBe(false);
  });
});

describe('isStateByMask', () => {
  it.each([
    ['done', 'ready', true, false, true],
    [null, 'failed', false, false, true],
    ['idle', 'pending', false, true, true],
    ['idle', 'pending', false, false, false],
    ['failed', 'failed', false, true, false],
    ['idle', null, false, true, false],
  ] as const)('CAD %s, маска %s (контуры: %s), идёт: %s - %s', (cad, status, has, running, by) => {
    expect(isStateByMask(cad, maskOf(status, has), running)).toBe(by);
  });
});
