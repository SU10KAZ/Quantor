import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { buildConstructionIndex, buildShapes } from '@/lib/cad/constructions';
import { construction } from '@/lib/cad/constructions-fixtures';
import { Camera } from '@/lib/viewer/camera';
import { ToolController } from '@/lib/viewer/tool-controller';

import { CadConstructionPicker } from './CadConstructionPicker';

// Лист 1000 x 1000 при масштабе 1 и нулевом смещении: пиксель = 1/1000 листа.
// Стена: x 100..600, y 488..500 px.
const PAGE = { width: 1000, height: 1000 };
const FRAME = { originX: 100, originY: 500, mmPerPt: 10 };

const press = (target: Element, x: number, y: number, type: 'pointerDown' | 'pointerUp') =>
  fireEvent[type](target, {
    pointerId: 1,
    clientX: x,
    clientY: y,
    button: 0,
    pointerType: 'mouse',
  });

const mount = (disabled = false, tools: ToolController | null = null) => {
  const camera = new Camera();
  const onPick = vi.fn();
  const index = buildConstructionIndex(buildShapes([construction({ id: 'wall' })], FRAME, PAGE));
  render(
    <div data-testid="container">
      <div data-testid="viewport" />
      <div data-testid="floating" />
      <CadConstructionPicker
        camera={camera}
        page={PAGE}
        index={index}
        onPick={onPick}
        disabled={disabled}
        tools={tools}
      />
    </div>,
  );
  return { camera, onPick, viewport: screen.getByTestId('viewport') };
};

describe('CadConstructionPicker: выбор щелчком', () => {
  beforeEach(() => {
    HTMLElement.prototype.setPointerCapture = vi.fn();
    HTMLElement.prototype.releasePointerCapture = vi.fn();
  });

  it('щелчок по конструкции отдаёт её', () => {
    const { viewport, onPick } = mount();
    press(viewport, 300, 494, 'pointerDown');
    press(viewport, 302, 495, 'pointerUp');
    expect(onPick).toHaveBeenCalledWith('wall');
  });

  it('касание: дрожание пальца - ещё щелчок, второй палец отменяет выбор', () => {
    const { viewport, onPick } = mount();
    const touch = (type: 'pointerDown' | 'pointerUp', x: number, y: number, pointerId = 1) => {
      // jsdom не передаёт `isPrimary` из параметров события.
      const event = new Event(type.toLowerCase(), { bubbles: true });
      Object.assign(event, { pointerId, clientX: x, clientY: y, button: 0 });
      Object.assign(event, { pointerType: 'touch', isPrimary: pointerId === 1 });
      viewport.dispatchEvent(event);
    };
    touch('pointerDown', 300, 494);
    touch('pointerUp', 306, 496);
    expect(onPick).toHaveBeenCalledExactlyOnceWith('wall');

    onPick.mockClear();
    touch('pointerDown', 300, 494);
    touch('pointerDown', 400, 494, 2);
    touch('pointerUp', 400, 494, 2);
    touch('pointerUp', 300, 494);
    expect(onPick).not.toHaveBeenCalled();
  });

  it('щелчок по пустому месту снимает выбор (id = null)', () => {
    const { viewport, onPick } = mount();
    press(viewport, 800, 800, 'pointerDown');
    press(viewport, 800, 800, 'pointerUp');
    expect(onPick).toHaveBeenCalledWith(null);
  });

  it('перетаскивание (4 px и больше) - панорама: выбор не меняется', () => {
    const { viewport, onPick } = mount();
    press(viewport, 300, 494, 'pointerDown');
    press(viewport, 320, 494, 'pointerUp');
    expect(onPick).not.toHaveBeenCalled();
  });

  it('событие не от холста (плавающее окно) игнорируется', () => {
    const { onPick } = mount();
    const floating = screen.getByTestId('floating');
    press(floating, 300, 494, 'pointerDown');
    press(floating, 300, 494, 'pointerUp');
    expect(onPick).not.toHaveBeenCalled();
  });

  it('выбор приостановлен - щелчок ничего не делает', () => {
    const { viewport, onPick } = mount(true);
    press(viewport, 300, 494, 'pointerDown');
    press(viewport, 300, 494, 'pointerUp');
    expect(onPick).not.toHaveBeenCalled();
  });

  it('колесо и движение камеры выбор не меняют', () => {
    const { viewport, camera, onPick } = mount();
    fireEvent.wheel(viewport, { deltaY: -100 });
    camera.panBy(10, 10);
    expect(onPick).not.toHaveBeenCalled();
  });

  it.each(['count', 'line', 'polyline', 'polygon'] as const)(
    'инструмент обмера %s: щелчок ставит точку и выбор не трогает',
    (mode) => {
      const tools = new ToolController('select');
      const { viewport, onPick } = mount(false, tools);
      tools.send({ type: 'setMode', mode });
      press(viewport, 800, 800, 'pointerDown');
      press(viewport, 800, 800, 'pointerUp');
      expect(onPick).not.toHaveBeenCalled();
      tools.send({ type: 'setMode', mode: 'select' });
      press(viewport, 300, 494, 'pointerDown');
      press(viewport, 300, 494, 'pointerUp');
      expect(onPick).toHaveBeenCalledWith('wall');
    },
  );
});
