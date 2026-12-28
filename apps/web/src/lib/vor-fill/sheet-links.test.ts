import { describe, expect, it } from 'vitest';

import { sideForGroup } from './sheet-links';

describe('раздел листа для группы ВОР', () => {
  it('гидроизоляция открывает «Мокрые помещения», прежние группы - свои разделы', () => {
    expect(sideForGroup('wet|0a1b2c')).toBe('wet');
    expect(sideForGroup('roof|0a1b2c')).toBe('roof');
    expect(sideForGroup('wall|200')).toBe('constructions');
  });
});
