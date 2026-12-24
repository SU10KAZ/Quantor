import { describe, expect, it } from 'vitest';

import { Camera } from './camera';
import { isWholeSheetVisible, reframeSheet, revealBox } from './reframe';

const PAGE = { width: 1000, height: 500 };
const WIDE = { width: 1200, height: 800 };
const HALF = { width: 600, height: 800 };

describe('reframeSheet', () => {
  it('лист, видный целиком, вписывается в новую область', () => {
    const camera = new Camera();
    camera.fitPage(PAGE, WIDE);
    expect(isWholeSheetVisible(camera, PAGE, WIDE)).toBe(true);
    reframeSheet(camera, PAGE, WIDE, HALF);
    expect(isWholeSheetVisible(camera, PAGE, HALF)).toBe(true);
  });

  it('приближенное место остаётся в середине, масштаб прежний', () => {
    const camera = new Camera();
    camera.set({ scale: 4, offsetX: -1000, offsetY: -300 });
    expect(isWholeSheetVisible(camera, PAGE, WIDE)).toBe(false);
    reframeSheet(camera, PAGE, WIDE, HALF);
    expect(camera.getState()).toEqual({ scale: 4, offsetX: -1300, offsetY: -300 });
  });

  it('скрытая область (0 x 0) вид не трогает', () => {
    const camera = new Camera();
    camera.set({ scale: 2, offsetX: 10, offsetY: 10 });
    reframeSheet(camera, PAGE, WIDE, { width: 0, height: 0 });
    expect(camera.getState().scale).toBe(2);
  });
});

describe('revealBox', () => {
  const box = { minX: 0.8, minY: 0.8, maxX: 0.9, maxY: 0.9 };

  it('место за краем встаёт в середину, масштаб прежний', () => {
    const camera = new Camera();
    camera.set({ scale: 2, offsetX: 0, offsetY: 0 });
    revealBox(camera, box, PAGE, HALF);
    // середина рамки: x = 0,85 * 1000 * 2 = 1700, y = 0,85 * 500 * 2 = 850
    expect(camera.getState().scale).toBe(2);
    expect(camera.getState().offsetX).toBeCloseTo(300 - 1700);
    expect(camera.getState().offsetY).toBeCloseTo(400 - 850);
  });

  it('место у самого края, под подписями, считается невидимым', () => {
    const camera = new Camera();
    // рамка по высоте 400-450 листа: на экране 780-830 при высоте области 800
    camera.set({ scale: 1, offsetX: -600, offsetY: 380 });
    revealBox(camera, box, PAGE, HALF);
    expect(camera.getState().offsetY).toBeCloseTo(400 - 425);
  });

  it('длинная стена во весь экран не двигается', () => {
    const camera = new Camera();
    camera.set({ scale: 4, offsetX: -1500, offsetY: -1000 });
    revealBox(camera, { minX: 0, minY: 0.6, maxX: 1, maxY: 0.7 }, PAGE, HALF);
    expect(camera.getState().offsetX).toBe(-1500);
  });

  it('видимое место не двигается', () => {
    const camera = new Camera();
    camera.set({ scale: 0.5, offsetX: 0, offsetY: 0 });
    revealBox(camera, box, PAGE, HALF);
    expect(camera.getState()).toEqual({ scale: 0.5, offsetX: 0, offsetY: 0 });
  });
});
