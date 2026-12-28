import { describe, expect, it } from 'vitest';

import { sheetActionOf, sheetProblemOf } from './sheet-action';

const approval = { blocked: null, hasNext: true, several: false };
const base = {
  group: 'review',
  approval,
  canApprove: true,
  check: null,
  canCompute: true,
} as const;

describe('главная кнопка листа', () => {
  it('лист можно принять: дальше есть непроверенный', () => {
    expect(sheetActionOf(base)).toEqual({
      kind: 'accept',
      label: 'Принять и дальше',
      blocked: null,
    });
  });

  it.each([
    ['последний лист', { ...approval, hasNext: false }, 'Принять лист'],
    ['несколько видов', { ...approval, several: true }, 'Принять вид и дальше'],
    ['последний вид', { ...approval, several: true, hasNext: false }, 'Принять вид'],
  ])('%s', (_name, value, label) => {
    expect(sheetActionOf({ ...base, approval: value })?.label).toBe(label);
  });

  it('причина отказа остаётся у кнопки', () => {
    const blocked = 'Закройте 2 замечания';
    expect(sheetActionOf({ ...base, approval: { ...approval, blocked } })?.blocked).toBe(blocked);
  });

  it('лист КР: до сверки - «Проверить лист», пока шаги идут - кнопки нет, после - приёмка', () => {
    expect(sheetActionOf({ ...base, check: { blocked: null, running: false } })).toMatchObject({
      kind: 'check',
      label: 'Проверить лист',
    });
    expect(sheetActionOf({ ...base, check: { blocked: null, running: true } })).toBeNull();
    expect(sheetActionOf({ ...base, check: null })?.kind).toBe('accept');
  });

  it('не посчитан: запуск только у того, кому он разрешён', () => {
    expect(sheetActionOf({ ...base, group: 'rest', approval: null })).toMatchObject({
      kind: 'compute',
      label: 'Посчитать лист',
    });
    expect(sheetActionOf({ ...base, group: 'rest', canCompute: false })).toBeNull();
  });

  it('ошибка: причина видна и без прав', () => {
    expect(
      sheetActionOf({ ...base, group: 'failed', canApprove: false, canCompute: false }),
    ).toMatchObject({ kind: 'problem', label: 'Что случилось' });
  });

  it('ошибка после построенного вида: главная - приёмка, «Что случилось» рядом', () => {
    const accept = sheetActionOf({ ...base, group: 'failed' });
    expect(accept).toEqual({ kind: 'accept', label: 'Принять и дальше', blocked: null });
    expect(sheetProblemOf('failed', accept)?.label).toBe('Что случилось');
  });

  it('вид не построен или нет права: «Что случилось» - главная и одна', () => {
    for (const change of [{ approval: null }, { canApprove: false }]) {
      const only = sheetActionOf({ ...base, group: 'failed', ...change });
      expect(only?.kind).toBe('problem');
      expect(sheetProblemOf('failed', only)).toBeNull();
    }
  });

  it('вид принят, упали трассы: главной кнопки нет, причина доступна', () => {
    expect(sheetProblemOf('failed', null)?.kind).toBe('problem');
    expect(sheetProblemOf('reviewed', null)).toBeNull();
    expect(sheetProblemOf('review', sheetActionOf(base))).toBeNull();
  });

  it.each([
    ['состояние не прочитано', { group: null }],
    ['считается', { group: 'running' }],
    ['принят', { group: 'reviewed' }],
    ['нет права принимать', { canApprove: false }],
    ['открыт прежний расчёт', { approval: null }],
  ] as const)('кнопки нет: %s', (_name, change) => {
    expect(sheetActionOf({ ...base, ...change })).toBeNull();
  });
});
