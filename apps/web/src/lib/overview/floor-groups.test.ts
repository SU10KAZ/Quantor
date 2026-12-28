import { describe, expect, it } from 'vitest';

import {
  defaultGroupKey,
  floorsTitle,
  houseOf,
  sheetsNote,
  sheetTitle,
  stateGroups,
} from './floor-groups';
import { testFloor, testGroup, testSheet } from './test-floors';

const levels = (...floors: readonly (number | string)[]) =>
  floors.map((value) =>
    typeof value === 'number'
      ? { floor: value, label: `${value} этаж` }
      : { floor: null, label: value },
  );

describe('подпись этажей', () => {
  it.each([
    [levels(16), '16 этаж'],
    [levels(16, 17), '16, 17 этажи'],
    [levels(1, 2, 3), '1–3 этажи'],
    [levels(16, 17, 19, 20, 21), '16, 17, 19–21 этажи'],
    [levels(-2, -1, 1, 2, 3), '−2, −1, 1–3 этажи'],
    [levels(22, 23, 24, 'кровля'), '22–24 этажи, кровля'],
    [levels(-1, 'цоколь', 1), '−1 этаж, цоколь, 1 этаж'],
    [levels('кровля'), 'Кровля'],
  ])('%#: %s', (value, expected) => {
    expect(floorsTitle(value)).toBe(expected);
  });
});

describe('число листов группы', () => {
  it.each([
    ['idle', 6, '6 листов не посчитаны'],
    ['failed', 1, '1 лист с ошибкой'],
    ['done', 21, '21 лист принят'],
    ['review', 2, '2 листа проверить'],
    ['running', 3, '3 листа считаются'],
  ] as const)('%s, %d', (state, count, expected) => {
    expect(sheetsNote(state, count)).toBe(expected);
  });
});

describe('дом', () => {
  it('этаж берёт худшее состояние своих листов', () => {
    const house = houseOf(
      testGroup([
        testFloor(1, [testSheet(1, 'done'), testSheet(2, 'idle')]),
        testFloor(2, [testSheet(3, 'running'), testSheet(4, 'idle')]),
        testFloor(3, [testSheet(5, 'review'), testSheet(6, 'running')]),
        testFloor(4, [testSheet(7, 'failed'), testSheet(8, 'review')]),
        testFloor(5, [testSheet(9, 'done')]),
      ]),
    );
    expect(house.states).toEqual(['idle', 'running', 'review', 'failed', 'done']);
  });

  it('этажи одного состояния вразбивку - одна группа, а отрезков несколько', () => {
    const house = houseOf(
      testGroup([
        testFloor(1, [testSheet(1, 'done')]),
        testFloor(2, [testSheet(2, 'review')]),
        testFloor(3, [testSheet(3, 'done')]),
        testFloor(4, [testSheet(4, 'done')]),
      ]),
    );
    expect(house.groups.map((group) => [group.title, group.note])).toEqual([
      ['1, 3, 4 этажи', '3 листа приняты'],
      ['2 этаж', '1 лист проверить'],
    ]);
    // Подпись стоит у самого большого участка.
    expect(house.groups[0]?.anchor).toEqual({ state: 'done', from: 2, to: 3 });
  });

  it('типовой лист на нескольких этажах считается один раз', () => {
    const typical = testSheet(7, 'idle');
    const house = houseOf(
      testGroup([
        testFloor(3, [typical]),
        testFloor(4, [typical]),
        testFloor(5, [typical, testSheet(8, 'done')]),
      ]),
    );
    expect(house.groups).toHaveLength(1);
    expect(house.groups[0]).toMatchObject({ title: '3–5 этажи', note: '1 лист не посчитан' });
    // В списке группы - все листы этажей, непосчитанные первыми.
    expect(house.groups[0]?.sheets.map((sheet) => sheet.page_index)).toEqual([7, 8]);
  });

  it('листы без этажа - по состояниям, без повторов', () => {
    const groups = stateGroups([
      testSheet(1, 'idle'),
      testSheet(2, 'failed'),
      testSheet(2, 'failed'),
      testSheet(3, 'idle'),
    ]);
    expect(groups.map((group) => group.note)).toEqual(['1 лист с ошибкой', '2 листа не посчитаны']);
  });

  it('открывается корпус следующего листа на проверку, иначе первый', () => {
    const next = testSheet(5, 'review');
    const groups = [
      testGroup([testFloor(1, [testSheet(1, 'done')])], { key: 'a' }),
      testGroup([testFloor(1, [next])], { key: 'b' }),
    ];
    expect(defaultGroupKey(groups, next)).toBe('b');
    expect(defaultGroupKey(groups, null)).toBe('a');
    expect(defaultGroupKey([], next)).toBeNull();
  });

  it('у листа без названия - номер страницы', () => {
    expect(sheetTitle({ title: null, page_index: 11 })).toBe('Лист 12');
    expect(sheetTitle({ title: ' План 16 этажа ', page_index: 11 })).toBe('План 16 этажа');
  });
});
