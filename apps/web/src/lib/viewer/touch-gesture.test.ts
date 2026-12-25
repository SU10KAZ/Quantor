import { describe, expect, it } from 'vitest';

import { TOUCH_SLOP, TouchGesture } from './touch-gesture';

describe('TouchGesture', () => {
  it('короткое касание - щелчок в точке касания, дрожание пальца не двигает лист', () => {
    const touch = new TouchGesture();
    touch.down(1, { x: 100, y: 100 });
    expect(touch.move(1, { x: 100 + TOUCH_SLOP - 1, y: 100 })).toEqual({ kind: 'none' });
    expect(touch.up(1)).toEqual({ x: 100, y: 100 });
    expect(touch.active).toBe(false);
  });

  it('один палец двигает лист, пройденный до порога путь не теряется', () => {
    const touch = new TouchGesture();
    touch.down(1, { x: 0, y: 0 });
    touch.move(1, { x: 6, y: 0 });
    expect(touch.move(1, { x: 30, y: 5 })).toEqual({ kind: 'pan', dx: 30, dy: 5 });
    expect(touch.move(1, { x: 32, y: 5 })).toEqual({ kind: 'pan', dx: 2, dy: 0 });
    expect(touch.up(1)).toBeNull();
  });

  it('два пальца: масштаб вокруг середины и сдвиг середины', () => {
    const touch = new TouchGesture();
    touch.down(1, { x: 0, y: 0 });
    touch.down(2, { x: 100, y: 0 });
    expect(touch.move(2, { x: 200, y: 0 })).toEqual({
      kind: 'pinch',
      dx: 50,
      dy: 0,
      center: { x: 100, y: 0 },
      factor: 2,
    });
  });

  it('после щипка щелчка нет, оставшийся палец двигает лист без скачка', () => {
    const touch = new TouchGesture();
    touch.down(1, { x: 0, y: 0 });
    touch.down(2, { x: 100, y: 0 });
    expect(touch.up(1)).toBeNull();
    expect(touch.move(2, { x: 101, y: 0 })).toEqual({ kind: 'pan', dx: 1, dy: 0 });
    expect(touch.up(2)).toBeNull();
  });

  it('третий палец жест не меняет, отмена системой - не щелчок', () => {
    const touch = new TouchGesture();
    touch.down(1, { x: 0, y: 0 });
    touch.down(2, { x: 100, y: 0 });
    touch.down(3, { x: 300, y: 300 });
    expect(touch.move(3, { x: 310, y: 300 })).toEqual({ kind: 'none' });

    const cancelled = new TouchGesture();
    cancelled.down(1, { x: 0, y: 0 });
    cancelled.cancel(1);
    expect(cancelled.active).toBe(false);
    cancelled.down(1, { x: 5, y: 5 });
    expect(cancelled.up(1)).toEqual({ x: 5, y: 5 });
  });

  it('незнакомый указатель не учитывается', () => {
    const touch = new TouchGesture();
    expect(touch.move(7, { x: 1, y: 1 })).toEqual({ kind: 'none' });
    expect(touch.up(7)).toBeNull();
  });
});
