import { describe, expect, it, vi } from 'vitest';

import type { SheetPlacement } from '@/lib/viewer/coordinates';

import {
  createSourceMarksPainter,
  groupSourceMarks,
  hitMark,
  MARK_LINE_PX,
  MARK_SELECTED_LINE_PX,
  type ISourceMarkData,
} from './source-marks';

const data = (selectedId: string | null = null): ISourceMarkData => ({
  marks: [
    { ids: ['big'], rect: [0.1, 0.1, 0.5, 0.5], color: 'red' },
    { ids: ['small'], rect: [0.2, 0.2, 0.3, 0.3], color: 'blue' },
    { ids: ['far'], rect: [0.8, 0.8, 0.9, 0.9], color: 'green' },
    { ids: ['dot'], rect: [0.6, 0.6, 0.6005, 0.6005], color: 'red' },
  ],
  aspect: 1,
  accent: 'accent',
  selectedId,
});

const context = () => {
  const widths: number[] = [];
  const target = {
    canvas: { width: 400, height: 400 },
    lineWidth: 0,
    globalAlpha: 1,
    fillStyle: '',
    strokeStyle: '',
    save: vi.fn(),
    restore: vi.fn(),
    scale: vi.fn(),
    setTransform: vi.fn(),
    clearRect: vi.fn(),
    beginPath: vi.fn(),
    rect: vi.fn(),
    clip: vi.fn(),
    fillRect: vi.fn(),
    strokeRect: vi.fn(() => widths.push(target.lineWidth)),
  };
  return { target, widths, context: target as unknown as CanvasRenderingContext2D };
};

const placement: SheetPlacement = { x: 0, y: 0, width: 1000, height: 1000, rotation: 0 };

describe('рисовальщик отметок', () => {
  it('отсекает невидимое и мелкое, выбранную рисует последней и толще', () => {
    const { target, widths, context: ctx } = context();
    createSourceMarksPainter(data('big'), { clear: true }).paint(ctx, placement, 1, null);
    // `far` за холстом 400x400, `dot` меньше 2 px.
    expect(target.strokeRect).toHaveBeenCalledTimes(2);
    expect(widths).toEqual([MARK_LINE_PX, MARK_SELECTED_LINE_PX]);
    expect(target.clearRect).toHaveBeenCalled();
    expect(target.restore).toHaveBeenCalled();
  });

  it('clear: false не чистит холст; touches не строже paint', () => {
    const { target, context: ctx } = context();
    const painter = createSourceMarksPainter(data(), { clear: false });
    painter.paint(ctx, placement, 1, null);
    expect(target.clearRect).not.toHaveBeenCalled();
    expect(painter.touches(placement, 1, [{ x: 0, y: 0, width: 400, height: 400 }])).toBe(true);
    expect(painter.touches(placement, 1, [{ x: 550, y: 0, width: 50, height: 50 }])).toBe(false);
  });

  it('попадание: из вложенных наименьшая, мимо - null, допуск расширяет', () => {
    expect(hitMark(data(), { x: 0.25, y: 0.25 })).toBe('small');
    expect(hitMark(data(), { x: 0.4, y: 0.4 })).toBe('big');
    expect(hitMark(data(), { x: 0.7, y: 0.1 })).toBeNull();
    expect(hitMark(data(), { x: 0.505, y: 0.4 })).toBeNull();
    expect(hitMark(data(), { x: 0.505, y: 0.4 }, 0.01)).toBe('big');
  });

  it('одно место нескольких расчётов рисуется раз, щелчки перебирают по кругу', () => {
    const marks = groupSourceMarks(
      [
        { id: 'a:0', areaPt: [100, 100, 200, 200], color: 'red' },
        { id: 'b:0', areaPt: [100.4, 99.6, 200.3, 200], color: 'blue' },
        { id: 'c:0', areaPt: [101, 100, 200, 200], color: 'green' },
      ],
      { width: 1000, height: 1000 },
    );
    expect(marks.map((mark) => [mark.ids, mark.color])).toEqual([
      [['a:0', 'b:0'], 'red'],
      [['c:0'], 'green'],
    ]);
    const shared = { marks: marks.slice(0, 1), aspect: 1, accent: 'accent', selectedId: null };
    const at = (selectedId: string | null) =>
      hitMark({ ...shared, selectedId }, { x: 0.15, y: 0.15 });
    expect([at(null), at('a:0'), at('b:0')]).toEqual(['a:0', 'b:0', 'a:0']);

    const { target, context: ctx } = context();
    createSourceMarksPainter({ ...shared, selectedId: 'b:0' }, { clear: true }).paint(
      ctx,
      placement,
      1,
      null,
    );
    expect(target.fillRect).toHaveBeenCalledTimes(1);
    expect(target.strokeRect).toHaveBeenCalledTimes(1);
  });
});
