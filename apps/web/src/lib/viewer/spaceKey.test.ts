import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { spaceBelongsToControl, watchFocusSource } from './spaceKey';

const press = (key: string) =>
  document.body.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
const pointerDown = (target: HTMLElement) =>
  target.dispatchEvent(new Event('pointerdown', { bubbles: true }));

describe('spaceBelongsToControl', () => {
  let stop: () => void;
  let button: HTMLButtonElement;

  beforeEach(() => {
    stop = watchFocusSource();
    button = document.createElement('button');
    document.body.append(button);
  });

  afterEach(() => {
    stop();
    document.body.replaceChildren();
  });

  it('кнопку с фокусом от клавиатуры пробел нажимает', () => {
    press('Tab');
    button.focus();
    press(' ');
    expect(spaceBelongsToControl(button)).toBe(true);
  });

  it('после щелчка мышью пробел остаётся панорамой, в том числе повторный', () => {
    pointerDown(button);
    button.focus();
    press(' ');
    expect(spaceBelongsToControl(button)).toBe(false);
    press(' ');
    expect(spaceBelongsToControl(button)).toBe(false);
  });

  it('щелчок по кнопке, уже выбранной клавиатурой, возвращает пробел панораме', () => {
    press('Tab');
    button.focus();
    pointerDown(button);
    press(' ');
    expect(spaceBelongsToControl(button)).toBe(false);
  });

  it('фокус, который вернул диалог, не превращает щелчок в выбор с клавиатуры', () => {
    pointerDown(button);
    button.focus();
    button.blur();
    press('Escape');
    button.focus();
    press(' ');
    expect(spaceBelongsToControl(button)).toBe(false);
  });

  it('кнопка, выбранная клавиатурой, остаётся такой и после диалога', () => {
    press('Tab');
    button.focus();
    button.blur();
    press('Escape');
    button.focus();
    press(' ');
    expect(spaceBelongsToControl(button)).toBe(true);
  });

  it('чертёж и пустая цель - панорама', () => {
    press('Tab');
    button.focus();
    expect(spaceBelongsToControl(document.body)).toBe(false);
    expect(spaceBelongsToControl(null)).toBe(false);
  });
});
