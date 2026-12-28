import { describe, expect, it } from 'vitest';

import { roofArea, roofLayer, roofTemplate } from '@/components/cad/roof/roof-fixtures';

import {
  draftFromRoofTemplate,
  emptyRoofDraft,
  emptyRoofLayer,
  formatRoofArea,
  formatRoofMark,
  formatRoofMarks,
  formatRoofRise,
  formatRoofSlopes,
  formatRoofThickness,
  formatRoofVolume,
  isExtraSlopeLayer,
  isRoofDraftValid,
  roofAreaNumbers,
  roofLayerProblems,
  roofWarningText,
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

  it('объём не определён - с причиной', () => {
    expect(plain(formatRoofVolume({ volume_m3: 10, volume_reason: null }))).toBe('10 м³');
    expect(formatRoofVolume({ volume_m3: null, volume_reason: 'no_thickness' })).toBe(
      'не определён: не задана толщина',
    );
    expect(formatRoofVolume({ volume_m3: null, volume_reason: 'ramp' })).toBe(
      'не определён: на рампе слой постоянной толщины',
    );
  });

  it('подписи уклона: текст по тому, чему верил расчёт', () => {
    const rise = {
      status: 'ok' as const,
      reason: null,
      volume_m3: 8,
      mean_mm: 80,
      max_mm: 160,
      residual_mm: 3,
      drains: 0,
      label_conflicts: 1,
    };
    const areas = [
      roofArea({ id: 'a', rise: { ...rise, basis: 'marks' } }),
      roofArea({ id: 'b', rise: { ...rise, basis: 'mixed' } }),
      roofArea({ id: 'c', rise: { ...rise, basis: 'labels' } }),
    ];
    const text = (...area_ids: string[]) =>
      roofWarningText({ code: 'slope_labels_conflict', area_ids }, areas);
    expect(text('a', 'b')).toBe(
      'Подписанный уклон не сходится с отметками, объём посчитан по отметкам.',
    );
    expect(text('c')).toBe('Подписи уклона противоречат друг другу.');
    expect(text('a', 'c')).toBe('Подписанный уклон не сходится с поверхностью кровли.');
  });

  it('толщина: наименьшая у слоя по уклону, заданная по участку названа', () => {
    expect(plain(formatRoofThickness(roofLayer({ by_slope: false })))).toBe('Толщина: 50 мм');
    expect(plain(formatRoofThickness(roofLayer()))).toBe('Наименьшая толщина: 50 мм');
    expect(
      plain(formatRoofThickness(roofLayer({ thickness_mm: 70, thickness_by_area: true }))),
    ).toBe('Наименьшая толщина: 70 мм — задана по участку (в составе 50 мм)');
  });

  it('подъём: средний и наибольший, неполный и не определённый', () => {
    const rise = {
      status: 'ok' as const,
      reason: null,
      volume_m3: 8,
      mean_mm: 80,
      max_mm: 160,
      residual_mm: 3,
      drains: 2,
      basis: 'marks' as const,
      label_conflicts: 0,
    };
    expect(formatRoofRise(null)).toBeNull();
    expect(plain(formatRoofRise(rise) ?? '')).toBe('средний 80 мм, наибольший 160 мм');
    expect(formatRoofRise({ ...rise, status: 'missing' })).toBe('не определён');
    const none = { ...rise, volume_m3: null, mean_mm: null, max_mm: null, residual_mm: null };
    expect(formatRoofRise({ ...none, status: 'missing', reason: 'undetermined' })).toBe(
      'не определён: не хватает отметок',
    );
    expect(formatRoofRise({ ...none, status: 'partial', reason: 'step' })).toBe(
      'не определён: внутри участка есть ступень',
    );
    const partial = { ...rise, status: 'partial' as const, residual_mm: 45 };
    expect(plain(formatRoofRise({ ...partial, reason: 'residual,axis_by_text' }) ?? '')).toBe(
      'средний 80 мм, наибольший 160 мм (проверьте: отметки и уклоны не сходятся на 45 мм; ' +
        'направление стока принято по подписи)',
    );
    expect(formatRoofRise({ ...none, status: 'missing', reason: 'too_complex' })).toBe(
      'не определён: слишком много скатов для расчёта',
    );
    expect(formatRoofRise({ ...none, status: 'missing', reason: 'failed' })).toBe(
      'не определён: расчёт подъёма не удался',
    );
    // Невязка - только при её причине; неизвестные коды - один общий текст.
    for (const reason of ['new_code, constructor', 'unreadable', null]) {
      expect(plain(formatRoofRise({ ...partial, reason }) ?? '')).toBe(
        'средний 80 мм, наибольший 160 мм (проверьте: расчёт не уверен в этом участке)',
      );
    }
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

  it('предел - только у слоя по уклону, завод - только у ровного', () => {
    const slope = { ...layer, bySlope: true, thickness: '50' };
    expect(roofLayerProblems({ ...slope, thicknessMax: '50' })).toEqual({});
    expect(roofLayerProblems({ ...slope, thicknessMax: '49' }).thicknessMax).toBeDefined();
    expect(roofLayerProblems({ ...slope, thicknessMax: '1001' }).thicknessMax).toBeDefined();
    expect(roofLayerProblems({ ...layer, upstand: '1500' })).toEqual({});
    for (const upstand of ['0', '1500,1', 'abc']) {
      expect(roofLayerProblems({ ...layer, upstand }).upstand).toBeDefined();
    }
    // Скрытые поля не мешают сохранить и не уходят на сервер.
    const switched = { ...slope, coats: '9', upstand: 'abc' };
    expect(roofLayerProblems(switched)).toEqual({});
    expect(toRoofBody({ name: 'А', layers: [switched] }).layers[0]).toMatchObject({
      coats: 1,
      upstand_mm: null,
    });
    const flat = { ...layer, thicknessMax: '20' };
    expect(toRoofBody({ name: 'А', layers: [flat] }).layers[0]).toMatchObject({
      thickness_max_mm: null,
    });
  });

  it('слой по уклону в составе один', () => {
    const slope = { ...layer, key: 's1', bySlope: true };
    const two = { name: 'А', layers: [slope, layer, { ...slope, key: 's2' }] };
    expect(isRoofDraftValid(two)).toBe(false);
    expect(isExtraSlopeLayer(two, 's1')).toBe(false);
    expect(isExtraSlopeLayer(two, 's2')).toBe(true);
    expect(isRoofDraftValid({ name: 'А', layers: [slope, layer] })).toBe(true);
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
