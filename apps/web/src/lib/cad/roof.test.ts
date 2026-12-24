import { describe, expect, it } from 'vitest';

import { roofTemplate } from '@/components/cad/roof/roof-fixtures';

import {
  draftFromRoofTemplate,
  emptyRoofDraft,
  emptyRoofLayer,
  formatRoofArea,
  formatRoofMark,
  formatRoofMarks,
  formatRoofSlopes,
  formatRoofVolume,
  isRoofDraftValid,
  roofAreaNumbers,
  roofLayerProblems,
  toRoofBody,
} from './roof';

/** `ru-RU` разделяет разряды и единицы неразрывными пробелами. */
const plain = (text: string) => text.replace(/\s/g, ' ');

describe('форматы кровли', () => {
  it('не посчитано - словами, а ноль - нулём', () => {
    expect(formatRoofArea(null)).toBe('не определено');
    expect(plain(formatRoofArea(0))).toBe('0 м²');
    expect(plain(formatRoofArea(1234.567))).toBe('1 234,57 м²');
  });

  it('объём: по уклону и без толщины не определён', () => {
    expect(plain(formatRoofVolume({ volume_m3: 10, by_slope: false }))).toBe('10 м³');
    expect(formatRoofVolume({ volume_m3: null, by_slope: false })).toBe('не определён');
    expect(formatRoofVolume({ volume_m3: null, by_slope: true })).toBe('по уклону, не определён');
  });

  it('отметки в метрах со знаком', () => {
    expect(formatRoofMark(99050)).toBe('+99,050');
    expect(formatRoofMark(0)).toBe('±0,000');
    expect(formatRoofMark(-3300)).toBe('-3,300');
    expect(formatRoofMarks(99050, 99250)).toBe('+99,050–+99,250');
    expect(formatRoofMarks(99050, 99050)).toBe('+99,050');
    expect(formatRoofMarks(null, 99050)).toBe('—–+99,050');
    expect(formatRoofMarks(null, null)).toBe('не определены');
  });

  it('уклоны из промилле в проценты', () => {
    expect(plain(formatRoofSlopes([15]))).toBe('1,5 %');
    expect(plain(formatRoofSlopes([20, 120]))).toBe('2 %; 12 %');
    expect(formatRoofSlopes([])).toBe('не определены');
  });

  it('номера участков по порядку ведомости', () => {
    expect(roofAreaNumbers([{ id: 'a' }, { id: 'b' }], ['b', 'нет'])).toEqual([2]);
  });
});

describe('черновик состава', () => {
  const layer = { ...emptyRoofLayer(), work: 'Стяжка' };

  it('границы повторяют контракт, запятая и точка принимаются', () => {
    for (const thickness of ['', '0,5', '12.5', '1000']) {
      expect(roofLayerProblems({ ...layer, thickness })).toEqual({});
    }
    for (const thickness of ['0', '1000,1', '-1', 'abc']) {
      expect(roofLayerProblems({ ...layer, thickness }).thickness).toBeDefined();
    }
    for (const coats of ['', '0', '6', '1,5']) {
      expect(roofLayerProblems({ ...layer, coats }).coats).toBeDefined();
    }
    expect(roofLayerProblems({ ...layer, work: '  ' }).work).toBeDefined();
  });

  it('нужны название и от 1 до 20 слоёв', () => {
    expect(isRoofDraftValid(emptyRoofDraft())).toBe(false);
    expect(isRoofDraftValid({ name: 'А', layers: [layer] })).toBe(true);
    expect(isRoofDraftValid({ name: ' ', layers: [layer] })).toBe(false);
    expect(isRoofDraftValid({ name: 'х'.repeat(201), layers: [layer] })).toBe(false);
    expect(isRoofDraftValid({ name: 'А', layers: [] })).toBe(false);
    expect(isRoofDraftValid({ name: 'А', layers: Array<typeof layer>(21).fill(layer) })).toBe(
      false,
    );
  });

  it('состав - черновик - тело без потерь', () => {
    const template = roofTemplate();
    expect(toRoofBody(draftFromRoofTemplate(template))).toEqual({
      name: template.name,
      layers: template.layers,
    });
  });
});
