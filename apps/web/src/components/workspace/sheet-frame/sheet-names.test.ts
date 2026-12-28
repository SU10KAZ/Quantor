import { describe, expect, it } from 'vitest';

import { repeatedNames, sheetNameOf } from './sheet-names';

const named = (title: string | null, index = 6) => sheetNameOf({ index, label: null, title });

describe('sheetNameOf: этаж с чертежа', () => {
  it('этаж, корпус, секция и отметка', () => {
    expect(
      sheetNameOf({
        index: 17,
        label: '18',
        title: 'План 14 этажа',
        floorTitle: { corps: '9', section: '3', floors: ['16'], marks_mm: [45000] },
      }),
    ).toEqual({
      short: '16 этаж',
      place: 'К9 · С3',
      title: 'План 16 этажа',
      elevation: '+45,000',
      full: 'Корпус 9, секция 3, 16 этаж',
    });
  });

  it('несколько этажей и кровля', () => {
    const at = (floorTitle: Parameters<typeof sheetNameOf>[0]['floorTitle']) =>
      sheetNameOf({ index: 0, label: null, floorTitle });
    expect(at({ floors: ['2', '3', '4'] })).toMatchObject({
      short: '2–4 этаж',
      title: 'План 2–4 этажей',
    });
    expect(at({ kind: 'roof', marks_mm: [79550] })).toMatchObject({
      short: 'Кровля',
      title: 'План кровли',
      elevation: '+79,550',
    });
  });
});

describe('sheetNameOf: название из штампа', () => {
  it.each([
    ['План 2 этажа. М 1:100', '2 этаж', 'План 2 этажа', null],
    ['План -2 этажа на отм. -6.600', '−2 этаж', 'План −2 этажа', '−6,600'],
    [
      'Схема расположения несущих конструкций 5-16 этажей на отм. +21.800...+61.400',
      '5–16 этаж',
      'План 5–16 этажей',
      '+21,800…+61,400',
    ],
    [
      'Схема расположения несущих конструкций 32 этажа на отм. +123.500, +123.800',
      '32 этаж',
      'План 32 этажа',
      '+123,500, +123,800',
    ],
    ['План 14, 15 этажей', '14, 15 этаж', 'План 14, 15 этажей', null],
    ['План техпространства на отм. +105,200. М 1:100', 'Техэтаж', 'План техэтажа', '+105,200'],
    ['План кровли на отм. +79.550', 'Кровля', 'План кровли', '+79,550'],
  ])('%s', (title, short, heading, elevation) => {
    expect(named(title)).toMatchObject({ short, title: heading, elevation, full: title });
  });

  it('корпус из названия', () => {
    expect(
      named('План плиты и схема вертикальных элементов с +17-го по +20-й этаж - Корпус 1'),
    ).toMatchObject({ short: '17–20 этаж', place: 'К1' });
    expect(
      named('План плиты и схема вертикальных элементов +10-го этажа - Корпус 2'),
    ).toMatchObject({ short: '10 этаж', place: 'К2' });
  });

  it('этаж не определить - остаётся название без масштаба, а без него номер листа', () => {
    expect(named('Содержание тома')).toMatchObject({ short: 'Содержание тома', elevation: null });
    // Плита над этажом - не план этого этажа.
    expect(named('План плиты перекрытия над -1-м этажом').short).toBe(
      'План плиты перекрытия над -1-м этажом',
    );
    // Число этажей в названии разреза этажом листа не считается.
    expect(named('Разрез 1-1. 14 этажей. М 1:200').short).toBe('Разрез 1-1. 14 этажей');
    expect(named(null)).toMatchObject({ short: 'Лист 7', title: 'Лист 7', full: 'Лист 7' });
    expect(sheetNameOf({ index: 6, label: '12а' }).short).toBe('Лист 12а');
  });
});

it('одинаковые имена находятся: рядом с ними нужен номер листа', () => {
  const names = [named('План 2 этажа'), named('План 3 этажа'), named('План 2 этажа. М 1:100')];
  expect([...repeatedNames(names)]).toEqual(['2 этаж|']);
});

describe('sheetNameOf: лист-источник расчётов', () => {
  const source = { caption: 'Секция 1' };

  it('подпись источника главнее штампа, этаж с чертежа главнее подписи', () => {
    expect(sheetNameOf({ index: 0, label: null, title: 'План кровли', source })).toMatchObject({
      short: 'Секция 1',
      title: 'Секция 1',
      full: 'Секция 1',
    });
    expect(
      sheetNameOf({ index: 0, label: null, floorTitle: { floors: ['14'] }, source }).short,
    ).toBe('14 этаж');
  });
});
