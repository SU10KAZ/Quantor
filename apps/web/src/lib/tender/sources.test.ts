import { describe, expect, it } from 'vitest';

import { disciplineBadge, sourceBadge, sourceCaption, sourceSheetsByRevision } from './sources';

describe('подписи листа-источника', () => {
  it('до двух планов через запятую, дальше «и ещё N», без планов - название', () => {
    expect(sourceCaption({ places: ['А'], title: 'Лист' })).toBe('А');
    expect(sourceCaption({ places: ['А', 'Б'], title: 'Лист' })).toBe('А, Б');
    expect(sourceCaption({ places: ['А', 'Б', 'В', 'Г'], title: 'Лист' })).toBe('А, Б и ещё 2');
    expect(sourceCaption({ places: [], title: 'Схема щита' })).toBe('Схема щита');
  });

  it('ярлык раздела', () => {
    expect(['eom', 'ss', 'mech'].map((d) => disciplineBadge(d as 'eom'))).toEqual([
      'ЭОМ',
      'СС',
      'ВИС',
    ]);
  });

  it('листы считаются по ревизиям', () => {
    const counts = sourceSheetsByRevision([
      { revision_id: 'a' },
      { revision_id: 'b' },
      { revision_id: 'a' },
    ]);
    expect([...counts]).toEqual([
      ['a', 2],
      ['b', 1],
    ]);
  });
});

describe('sourceBadge', () => {
  it('раздел и вид листа; выделен только план', () => {
    expect(sourceBadge('eom', 'plan')).toMatchObject({ label: 'ЭОМ · план', tone: 'accent' });
    expect(sourceBadge('ss', 'scheme')).toMatchObject({ label: 'СС · схема', tone: 'neutral' });
    expect(sourceBadge('mech', 'text')).toMatchObject({ label: 'ВИС · текст', tone: 'neutral' });
  });
});
