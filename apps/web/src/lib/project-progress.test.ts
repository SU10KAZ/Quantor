import { describe, expect, it } from 'vitest';

import { progressSegments, progressTitle, type SheetCounts } from './project-progress';

const counts = (patch: Partial<SheetCounts> = {}): SheetCounts => ({
  sheets_total: 36,
  sheets_done: 24,
  sheets_review: 6,
  sheets_failed: 2,
  sheets_running: 0,
  sheets_idle: 4,
  ...patch,
});

describe('ход проверки листов', () => {
  it('состояния теми же словами, что в списке листов; «Считаются» - только когда идут', () => {
    expect(progressSegments(counts()).map((s) => [s.label, s.count])).toEqual([
      ['Приняты', 24],
      ['Проверить', 6],
      ['Ошибка', 2],
      ['Не посчитаны', 4],
    ]);
    expect(
      progressSegments(counts({ sheets_running: 3, sheets_idle: 1 })).map((s) => s.label),
    ).toContain('Считаются');
  });

  it('порядок частей постоянный, считающиеся - перед непосчитанными', () => {
    expect(progressSegments(counts({ sheets_running: 3 })).map((s) => s.key)).toEqual([
      'done',
      'review',
      'failed',
      'running',
      'idle',
    ]);
  });

  it('в заголовке только принятые: ждущие проверки не в счёт; склонение после «из»', () => {
    expect(progressTitle(counts())).toBe('Принято 24 из 36 листов');
    expect(progressTitle(counts({ sheets_done: 1, sheets_review: 0, sheets_total: 21 }))).toBe(
      'Принято 1 из 21 листа',
    );
    expect(progressTitle(counts({ sheets_done: 0, sheets_review: 2, sheets_total: 2 }))).toBe(
      'Принято 0 из 2 листов',
    );
  });
});
