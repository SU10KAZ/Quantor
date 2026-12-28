import { describe, expect, it } from 'vitest';

import {
  fillItem,
  floorPart,
  projectVolumes,
  volumeGroup,
  volumeObject,
  volumeSource,
  vorFill,
} from './fixtures';
import {
  amountOf,
  indexVor,
  isUndivided,
  itemDifference,
  primaryAction,
  rowDifference,
  UNKNOWN_FLOOR,
  volumeSections,
  vorMatch,
  type Amount,
  type IParts,
} from './table-model';

const value = (number: number): Amount => ({ state: 'value', value: number, incomplete: false });
const accepted: IParts = { accepted: value(86.1), review: { state: 'none' } };

const onlyRow = (volumes = projectVolumes(), fill = vorFill()) =>
  volumeSections(volumes, indexVor(fill))[0]?.rows[0];

describe('величина ячейки', () => {
  it('нет в этой части, не посчитано и число - разные состояния, нуля нет', () => {
    expect(amountOf([], 'm3', false)).toEqual({ state: 'none' });
    expect(amountOf([], 'm3', true)).toEqual({ state: 'unknown' });
    expect(amountOf(null, 'm3', false)).toEqual({ state: 'unknown' });
    expect(amountOf([{ unit: 'm3', value: 2 }], 'm3', true)).toEqual({
      state: 'value',
      value: 2,
      incomplete: true,
    });
    expect(amountOf([{ unit: 'm2', value: 2 }], 'm3', false)).toEqual({ state: 'none' });
  });
});

describe('разница с ВОР', () => {
  it.each([
    ['число сервера', {}, { state: 'value', value: -3.9 }],
    ['связанной конструкции нет', { status: 'no_quantor', difference: null }, 'нет данных'],
    [
      'другая единица важнее приёмки',
      { status: 'unit_mismatch', awaiting: true },
      'другая единица',
    ],
    ['приёмка важнее полноты', { awaiting: true, incomplete: true }, 'ждёт приёмки'],
    ['неполно', { incomplete: true }, 'неполно'],
    ['у Заказчика нет количества', { customer_quantity: null, difference: null }, 'нет в ВОР'],
    ['Quantor не посчитал', { quantor_quantity: null, difference: null }, 'нет данных'],
  ] as const)('%s', (_name, patch, expected) => {
    const result = itemDifference(fillItem({ id: 'a', ...patch }));
    if (typeof expected === 'string')
      expect(result).toMatchObject({ state: 'words', text: expected });
    else expect(result).toEqual(expected);
  });

  it('в строке есть непринятое - числа нет, даже если сравнение его не увидело', () => {
    const parts: IParts = { accepted: value(57.4), review: value(28.7) };
    expect(rowDifference(fillItem({ id: 'a' }), parts, value(86.1))).toMatchObject({
      text: 'ждёт приёмки',
    });
  });

  it('итог и сравнение разошлись - разница не показывается', () => {
    const item = fillItem({ id: 'a', quantor_quantity: 90 });
    expect(rowDifference(item, accepted, value(86.1))).toMatchObject({ text: 'пересчитать' });
    // Округление вкладов расхождением не считается.
    const rounded = fillItem({ id: 'a', quantor_quantity: 86.1003 });
    expect(rowDifference(rounded, accepted, value(86.1)).state).toBe('value');
  });
});

describe('связь строки с ВОР', () => {
  it('один к одному, общая позиция, несколько позиций, без связи', () => {
    const index = indexVor({
      items: [
        fillItem({ id: 'a', group_keys: ['one'] }),
        fillItem({ id: 'b', group_keys: ['shared', 'other'] }),
        fillItem({ id: 'c', group_keys: ['several'] }),
        fillItem({ id: 'd', group_keys: ['several'] }),
      ],
    });
    expect(vorMatch(index, 'one').state).toBe('single');
    expect(vorMatch(index, 'shared').state).toBe('shared');
    expect(vorMatch(index, 'several').state).toBe('several');
    expect(vorMatch(index, 'none').state).toBe('unlinked');
    // Общая позиция названа по соседям; чего нет в своде, того нет и в подписи.
    const titles = new Map([['other', 'Кладка, 100 мм']]);
    expect(vorMatch(index, 'shared', titles)).toMatchObject({ others: ['Кладка, 100 мм'] });
    expect(vorMatch(index, 'other', titles)).toMatchObject({ others: [] });
  });
});

describe('строки таблицы', () => {
  it('единица - главная для вида, а у связанной строки - единица позиции ВОР', () => {
    expect(onlyRow(projectVolumes(), vorFill({ items: [] }))).toMatchObject({
      unit: 'm3',
      others: [{ unit: 'm2', value: 430.5 }],
    });
    const square = vorFill({ items: [fillItem({ id: 'a', unit: 'm2' })] });
    expect(onlyRow(projectVolumes(), square)).toMatchObject({
      unit: 'm2',
      parts: { accepted: { value: 287 }, review: { value: 143.5 } },
    });
    // Такой величины у конструкции нет: строка остаётся в своей единице.
    const pieces = vorFill({
      items: [fillItem({ id: 'a', unit: 'pcs', status: 'unit_mismatch' })],
    });
    expect(onlyRow(projectVolumes(), pieces)?.unit).toBe('m3');
  });

  it('этажи сверху вниз, уровни без номера и листы без этажа - в конце', () => {
    const object = volumeObject({
      sources: [
        volumeSource({ page_index: 1, floors: [] }),
        volumeSource({ page_index: 2, floors: [floorPart(null, 1)] }),
        volumeSource({ page_index: 3, floors: [floorPart(-1, 1), floorPart(2, 1)] }),
        volumeSource({ page_index: 4, floors: [floorPart(10, 1)] }),
      ],
    });
    const row = onlyRow(projectVolumes({ groups: [volumeGroup({ objects: [object] })] }));
    expect(row?.entries.map((entry) => entry.label)).toEqual([
      '10 этаж',
      '2 этаж',
      '-1 этаж',
      'Кровля',
      UNKNOWN_FLOOR,
    ]);
    // Лист без этажа несёт весь свой вклад.
    expect(row?.entries.at(-1)?.amount).toEqual(value(28.7));
  });

  it('пустой вклад листа - не определено, а не 0', () => {
    const object = volumeObject({
      sources: [volumeSource({ floors: [{ floor: 3, label: '3 этаж', quantities: [] }] })],
    });
    const row = onlyRow(projectVolumes({ groups: [volumeGroup({ objects: [object] })] }));
    expect(row?.entries[0]?.amount).toEqual({ state: 'unknown' });
  });

  it('старый итог: частей нет, есть только «всего»', () => {
    const old = volumeObject({
      split: null,
      sources: [volumeSource({ quantities: null, floors: undefined })],
    });
    const volumes = projectVolumes({ groups: [volumeGroup({ objects: [old], split: null })] });
    const [section] = volumeSections(volumes, null);
    expect(section).toMatchObject({ parts: null, undivided: { state: 'value', value: 86.1 } });
    expect(section?.rows[0]).toMatchObject({ parts: null, total: { value: 86.1 } });
    expect(section?.rows[0]?.entries[0]?.amount).toEqual({ state: 'unknown' });
    expect(section?.rows[0]?.entries[0]?.accepted).toBeNull();
    expect(isUndivided(volumes)).toBe(true);
    expect(isUndivided(projectVolumes())).toBe(false);
  });
});

describe('главная кнопка', () => {
  it.each([
    [{ computed: false, hasVor: true, canUpload: true }, 'compute'],
    [{ computed: false, hasVor: null, canUpload: false }, 'compute'],
    [{ computed: true, hasVor: false, canUpload: true }, 'upload'],
    [{ computed: true, hasVor: true, canUpload: true }, 'export'],
    [{ computed: true, hasVor: true, canUpload: false }, null],
    [{ computed: true, hasVor: null, canUpload: true }, null],
  ] as const)('%o - %s', (state, expected) => {
    expect(primaryAction(state)).toBe(expected);
  });
});
