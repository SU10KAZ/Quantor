import { describe, expect, it } from 'vitest';

import { COLUMN_WIDTH, anchorOf, columnLayout } from './house-layout';
import { spreadLabels } from './label-layout';

describe('колонка этажей', () => {
  const SIZES = [
    { width: 260, height: 660 },
    { width: 360, height: 300 },
    { width: 808, height: 300 },
  ];

  it.each(SIZES)('всё помещается: $width × $height', (size) => {
    const layout = columnLayout(size, 60);
    expect(layout.columnX).toBeGreaterThanOrEqual(0);
    expect(layout.labelX).toBeGreaterThan(layout.columnX + COLUMN_WIDTH);
    expect(layout.labelX + layout.labelWidth).toBeLessThanOrEqual(size.width);
    for (const { top, bottom } of layout.spans) {
      expect(top).toBeGreaterThanOrEqual(0);
      expect(bottom).toBeLessThanOrEqual(size.height);
    }
  });

  it('этажи идут снизу вверх без зазора', () => {
    const { spans } = columnLayout({ width: 360, height: 300 }, 10);
    expect(spans[3]?.top).toBeCloseTo(spans[4]?.bottom ?? 0);
  });

  it('выноска идёт к середине участка', () => {
    const spans = [
      { top: 50, bottom: 60 },
      { top: 40, bottom: 50 },
    ];
    expect(anchorOf(spans, 0, 1)).toBe(50);
    expect(anchorOf([], 0, 0)).toBeNull();
  });
});

describe('подписи рядом с колонкой', () => {
  it('не накладываются и не выходят за края', () => {
    expect(spreadLabels([10, 12, 200], 40, 0, 220)).toEqual([20, 60, 200]);
    expect(spreadLabels([190, 195, 199], 40, 0, 200)).toEqual([100, 140, 180]);
  });
});
