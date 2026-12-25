'use client';

import { useEffect, useRef, type FC } from 'react';

import { HIT_TOLERANCE_PX, TOUCH_HIT_TOLERANCE_PX, isClick } from '@/lib/cad/constructions';
import { placeViewportPage, toNormalizedPoint } from '@/lib/viewer/coordinates';
import type { ToolController } from '@/lib/viewer/tool-controller';
import { TOUCH_SLOP, isDirectPointer } from '@/lib/viewer/touch-gesture';

import type { IWorkspaceCadConstructionPicker } from './types';

interface ICadConstructionPickerProps extends IWorkspaceCadConstructionPicker {
  /** Выбор приостановлен: идёт калибровка масштаба или другой режим, которому нужен щелчок. */
  disabled?: boolean;
  /** Инструменты обмера на плане: в режиме рисования щелчок ставит точку, а не выбирает. */
  tools?: ToolController | null;
}

/** Холст просмотрщика: щелчки считаются только на нём, а не на плавающих окнах поверх. */
const VIEWPORT = '[data-testid="viewport"]';

interface IDown {
  readonly pointerId: number;
  readonly x: number;
  readonly y: number;
}

/**
 * Выбор конструкции щелчком по холсту (ADR-0038). Карточка выбранной - в правой панели.
 *
 * Компонент ничего не перехватывает: он лежит рядом с холстом в одном контейнере и слушает
 * события указателя, которые всплывают от холста (`pointer-events-none`). Щелчок - смещение
 * между нажатием и отпусканием меньше 4 px; больше - это панорама, выбор она не меняет. Попадание -
 * через пространственный индекс; ни движение указателя, ни камера не проходят через состояние React
 * (ADR-0004).
 */
export const CadConstructionPicker: FC<ICadConstructionPickerProps> = ({
  camera,
  page,
  index,
  onPick,
  disabled = false,
  tools = null,
}) => {
  const marker = useRef<HTMLDivElement>(null);

  // Свежие значения без переподписки на каждый рендер.
  const latest = useRef({ page, index, onPick, disabled, tools });
  useEffect(() => {
    latest.current = { page, index, onPick, disabled, tools };
  });

  useEffect(() => {
    const host = marker.current?.parentElement;
    if (!host) return undefined;
    let down: IDown | null = null;

    const viewportOf = (event: Event): Element | null =>
      event.target instanceof Element ? event.target.closest(VIEWPORT) : null;

    const onPointerDown = (event: PointerEvent) => {
      // Второй палец - это щипок: щелчка в этом жесте уже не будет.
      if (event.pointerType === 'touch' && !event.isPrimary) {
        down = null;
        return;
      }
      if (event.button !== 0 || viewportOf(event) === null) return;
      // Щелчок отдан обмеру: выбор и карточка конструкции остаются как были.
      const measure = latest.current.tools;
      if (measure?.isDrawing()) return;
      down = { pointerId: event.pointerId, x: event.clientX, y: event.clientY };
    };

    const onPointerUp = (event: PointerEvent) => {
      const start = down;
      down = null;
      const view = viewportOf(event);
      if (start === null || start.pointerId !== event.pointerId || view === null) return;
      const current = latest.current;
      if (current.disabled) return;
      const slop = isDirectPointer(event) ? TOUCH_SLOP : undefined;
      if (!isClick(start, { x: event.clientX, y: event.clientY }, slop)) return;
      const bounds = view.getBoundingClientRect();
      const placement = placeViewportPage(current.page, camera.getState());
      const point = toNormalizedPoint(
        { x: event.clientX - bounds.left, y: event.clientY - bounds.top },
        placement,
      );
      const reach = isDirectPointer(event) ? TOUCH_HIT_TOLERANCE_PX : HIT_TOLERANCE_PX;
      const tolerance = placement.width > 0 ? reach / placement.width : 0;
      current.onPick(current.index.hit(point, tolerance));
    };

    const onPointerCancel = () => {
      down = null;
    };

    host.addEventListener('pointerdown', onPointerDown);
    host.addEventListener('pointerup', onPointerUp);
    host.addEventListener('pointercancel', onPointerCancel);
    return () => {
      host.removeEventListener('pointerdown', onPointerDown);
      host.removeEventListener('pointerup', onPointerUp);
      host.removeEventListener('pointercancel', onPointerCancel);
    };
  }, [camera]);

  return <div ref={marker} aria-hidden="true" className="pointer-events-none absolute size-0" />;
};
