import { describe, expect, it } from 'vitest';

import type { SheetState } from './cad/sheet-state';
import { OLD_RUN_STATUS, SHEET_STATUS, sheetStatusOf } from './sheet-status';

const STATES: readonly SheetState[] = ['idle', 'running', 'review', 'done', 'failed'];

describe('состояние листа', () => {
  it.each([
    ['idle', 'Не посчитан', 'Не посчитаны', 'neutral', 'dot'],
    ['running', 'Считается', 'Считаются', 'accent', 'ring'],
    ['review', 'Проверить', 'Проверить', 'warning', 'dot'],
    ['done', 'Принят', 'Приняты', 'success', 'dot'],
    ['failed', 'Ошибка', 'Ошибка', 'danger', 'dot'],
  ] as const)('%s - «%s»', (state, label, plural, tone, mark) => {
    expect(sheetStatusOf(state)).toEqual({ label, plural, tone, mark });
  });

  it('слов ровно пять, и все разные', () => {
    expect(new Set(STATES.map((state) => sheetStatusOf(state).label)).size).toBe(5);
    expect(Object.keys(SHEET_STATUS)).toHaveLength(5);
  });

  it('прежний расчёт - пометка: среди пяти состояний её нет', () => {
    expect(OLD_RUN_STATUS).toEqual({ label: 'Прежний расчёт', tone: 'warning' });
    expect(STATES.map((state) => sheetStatusOf(state).label)).not.toContain(OLD_RUN_STATUS.label);
  });
});
