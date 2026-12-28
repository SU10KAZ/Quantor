import { describe, expect, it } from 'vitest';

import { quantitiesText, signedText, volumeText } from './format';

describe('числа таблицы «Объёмы»', () => {
  it('объём с одним знаком, штуки целые, малая величина не становится нулём', () => {
    expect(volumeText(533.64, 'm3')).toBe('533,6');
    expect(volumeText(540, 'm3')).toBe('540,0');
    expect(volumeText(12, 'pcs')).toBe('12');
    expect(volumeText(0.04, 'm3')).toBe('0,04');
  });

  it('разница со знаком, минус - не дефис', () => {
    expect(signedText(4.9, 'm3')).toBe('+4,9');
    expect(signedText(-6.4, 'm3')).toBe('−6,4');
    expect(signedText(0, 'pcs')).toBe('0');
  });

  it('несколько величин подряд', () => {
    expect(
      quantitiesText([
        { unit: 'm3', value: 2 },
        { unit: 'pcs', value: 3 },
      ]),
    ).toBe('2,0 м³ · 3 шт');
  });
});
