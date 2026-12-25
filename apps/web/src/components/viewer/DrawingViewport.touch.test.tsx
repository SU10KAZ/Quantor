import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { Camera } from '@/lib/viewer/camera';
import type { OverlayMeasurement } from '@/lib/viewer/measurement-overlay';
import type { OverlayRegion } from '@/lib/viewer/overlay';
import { ToolController } from '@/lib/viewer/tool-controller';

import { DrawingViewport } from './DrawingViewport';

const SHEET = { pageIndex: 0, width: 1000, height: 1000 };
const REGION: OverlayRegion = {
  id: 'region',
  blockType: 'text',
  coords: [0.1, 0.1, 0.4, 0.4],
} as unknown as OverlayRegion;

const mount = (
  tool: 'pointer' | 'pan' = 'pointer',
  extra: Partial<ComponentProps<typeof DrawingViewport>> = {},
) => {
  const camera = new Camera();
  const onSelect = vi.fn();
  render(
    <DrawingViewport
      backend={null}
      sheet={SHEET}
      regions={[REGION]}
      hiddenTypes={new Set()}
      overlayVisible
      selectedId={null}
      onSelect={onSelect}
      camera={camera}
      tool={tool}
      {...extra}
    />,
  );
  camera.set({ scale: 1, offsetX: 0, offsetY: 0 });
  return { camera, onSelect, viewport: screen.getByTestId('viewport') };
};

type Phase = 'pointerDown' | 'pointerMove' | 'pointerUp' | 'pointerCancel';
const finger = (target: Element, type: Phase, x: number, y: number, pointerId = 1) =>
  fireEvent[type](target, { pointerId, clientX: x, clientY: y, button: 0, pointerType: 'touch' });

describe('DrawingViewport: касания', () => {
  beforeEach(() => {
    HTMLElement.prototype.setPointerCapture = vi.fn();
    HTMLElement.prototype.releasePointerCapture = vi.fn();
    HTMLElement.prototype.hasPointerCapture = vi.fn(() => false);
  });

  it('страница под чертежом не прокручивается браузером', () => {
    expect(mount().viewport).toHaveClass('touch-none');
  });

  it('палец двигает лист и ничего не выбирает', () => {
    const { camera, onSelect, viewport } = mount();
    finger(viewport, 'pointerDown', 200, 200);
    finger(viewport, 'pointerMove', 240, 230);
    finger(viewport, 'pointerUp', 240, 230);
    expect(camera.getState()).toEqual({ scale: 1, offsetX: 40, offsetY: 30 });
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('короткое касание выбирает по отпусканию', () => {
    const { onSelect, viewport } = mount();
    finger(viewport, 'pointerDown', 200, 200);
    expect(onSelect).not.toHaveBeenCalled();
    finger(viewport, 'pointerUp', 202, 201);
    expect(onSelect).toHaveBeenCalledWith('region');
  });

  it('щипок меняет масштаб вокруг середины и ничего не выбирает', () => {
    const { camera, onSelect, viewport } = mount();
    finger(viewport, 'pointerDown', 100, 100, 1);
    finger(viewport, 'pointerDown', 200, 100, 2);
    finger(viewport, 'pointerMove', 0, 100, 1);
    finger(viewport, 'pointerMove', 300, 100, 2);
    finger(viewport, 'pointerUp', 0, 100, 1);
    finger(viewport, 'pointerUp', 300, 100, 2);
    const { scale, offsetX, offsetY } = camera.getState();
    expect(scale).toBeCloseTo(3);
    // Точка листа (150, 100) была посередине между пальцами и там осталась.
    expect(offsetX + 150 * scale).toBeCloseTo(150);
    expect(offsetY + 100 * scale).toBeCloseTo(100);
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('касание, отменённое системой, не выбирает', () => {
    const cancelled = mount();
    finger(cancelled.viewport, 'pointerDown', 200, 200);
    finger(cancelled.viewport, 'pointerCancel', 200, 200);
    expect(cancelled.onSelect).not.toHaveBeenCalled();
  });

  it('в узкой раскладке мышь двигает лист левой кнопкой и выбирает щелчком', () => {
    const { camera, onSelect, viewport } = mount('pointer', { compact: true });
    const mouse = { pointerId: 1, button: 0, pointerType: 'mouse' };
    fireEvent.pointerDown(viewport, { ...mouse, clientX: 200, clientY: 200 });
    fireEvent.pointerMove(viewport, { ...mouse, clientX: 240, clientY: 230 });
    fireEvent.pointerUp(viewport, { ...mouse, clientX: 240, clientY: 230 });
    expect(camera.getState()).toEqual({ scale: 1, offsetX: 40, offsetY: 30 });
    expect(onSelect).not.toHaveBeenCalled();
    fireEvent.pointerDown(viewport, { ...mouse, clientX: 240, clientY: 230 });
    fireEvent.pointerUp(viewport, { ...mouse, clientX: 240, clientY: 230 });
    expect(onSelect).toHaveBeenCalledWith('region');
  });

  describe('вершина измерения', () => {
    const LINE = {
      id: 'line',
      kind: 'line',
      points: [
        { x: 0.5, y: 0.5 },
        { x: 0.8, y: 0.8 },
      ],
      color: '#000000',
    } as unknown as OverlayMeasurement;
    const withVertex = () => {
      const tools = new ToolController();
      const onVertexDragged = vi.fn();
      tools.setHandlers({ onVertexDragged });
      tools.send({ type: 'selectMeasurement', measurementId: 'line' });
      return { tools, onVertexDragged, ...mount('pointer', { tools, measurements: [LINE] }) };
    };

    it('чужой палец вершину не двигает и не сохраняет', () => {
      const { tools, onVertexDragged, viewport } = withVertex();
      finger(viewport, 'pointerDown', 500, 500, 1);
      finger(viewport, 'pointerMove', 600, 500, 1);
      const moved = tools.getState().drag;
      expect(moved).not.toBeNull();
      finger(viewport, 'pointerDown', 100, 100, 2);
      finger(viewport, 'pointerMove', 200, 200, 2);
      finger(viewport, 'pointerUp', 200, 200, 2);
      expect(tools.getState().drag).toEqual(moved);
      expect(onVertexDragged).not.toHaveBeenCalled();
      finger(viewport, 'pointerUp', 600, 500, 1);
      expect(onVertexDragged).toHaveBeenCalledTimes(1);
    });

    it('жест, отменённый системой, возвращает вершину и ничего не сохраняет', () => {
      const { tools, onVertexDragged, viewport } = withVertex();
      finger(viewport, 'pointerDown', 500, 500);
      finger(viewport, 'pointerMove', 600, 500);
      finger(viewport, 'pointerCancel', 600, 500);
      expect(tools.getState().drag).toBeNull();
      expect(onVertexDragged).not.toHaveBeenCalled();
    });

    it('без права на обмер касание вершины двигает лист, а точки не ставятся', () => {
      const { tools, camera, viewport } = withVertex();
      tools.setReadOnly(true);
      finger(viewport, 'pointerDown', 500, 500);
      finger(viewport, 'pointerMove', 540, 500);
      finger(viewport, 'pointerUp', 540, 500);
      expect(camera.getState().offsetX).toBe(40);
      tools.send({ type: 'setMode', mode: 'line' });
      finger(viewport, 'pointerDown', 100, 700);
      finger(viewport, 'pointerUp', 100, 700);
      expect(tools.getState().points).toHaveLength(0);
    });

    it('после поворота на широкий экран фигура продолжается без перерисовки просмотрщика', () => {
      const { tools, viewport } = withVertex();
      tools.send({ type: 'setMode', mode: 'polyline' });
      const tap = (x: number, y: number) => {
        finger(viewport, 'pointerDown', x, y);
        finger(viewport, 'pointerUp', x, y);
      };
      tap(100, 700);
      tools.setReadOnly(true);
      tap(500, 500);
      expect(tools.getState().points).toHaveLength(1);
      tools.setReadOnly(false);
      tap(200, 700);
      expect(tools.getState().points).toHaveLength(2);
    });
  });

  it('с инструментом «Панорама» касание не выбирает', () => {
    const { onSelect, viewport } = mount('pan');
    finger(viewport, 'pointerDown', 200, 200);
    finger(viewport, 'pointerUp', 200, 200);
    expect(onSelect).not.toHaveBeenCalled();
  });
});
