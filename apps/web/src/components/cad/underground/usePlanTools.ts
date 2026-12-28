'use client';

import { useEffect, useMemo, useRef, useState } from 'react';

import { CLOSE_RADIUS_PX, clickClosesPolygon, pointsToPairs } from '@/lib/cad/zones';
import type { Camera } from '@/lib/viewer/camera';
import { placeViewportPage, toScreenPoint } from '@/lib/viewer/coordinates';
import { ToolController } from '@/lib/viewer/tool-controller';

import type { IPlanRequest, Point, SheetRef } from './types';
import { DRAFT_ID } from './underground-shapes';

interface IInput {
  readonly camera: Camera;
  readonly page: { readonly width: number; readonly height: number } | null;
  readonly sheet: SheetRef | null;
  readonly request: IPlanRequest | null;
  readonly activeId: string | null;
  /** Правят обводку черновика: его вершины можно тянуть. */
  readonly editing: boolean;
  readonly onSelect: (id: string | null) => void;
  readonly onVertices: (points: Point[]) => void;
  readonly onCancel: () => void;
}

const isTyping = (target: EventTarget | null): boolean =>
  target instanceof HTMLElement &&
  (target.tagName === 'INPUT' ||
    target.tagName === 'TEXTAREA' ||
    target.tagName === 'SELECT' ||
    target.isContentEditable);

/**
 * Точки на листе ведёт та же машина инструментов, что у обмера; здесь - только просьба провести
 * контур, клавиши и выбор. Возвращает контроллер и число поставленных точек.
 */
export const usePlanTools = ({
  camera,
  page,
  sheet,
  request,
  activeId,
  editing,
  onSelect,
  onVertices,
  onCancel,
}: IInput): { readonly tools: ToolController; readonly placed: number } => {
  const [tools] = useState(() => new ToolController('select'));
  const [placed, setPlaced] = useState(0);

  // Свежие обработчики без пересоздания подписок.
  const latest = useRef({
    page,
    sheet,
    request,
    activeId,
    editing,
    onSelect,
    onVertices,
    onCancel,
  });
  useEffect(() => {
    latest.current = { page, sheet, request, activeId, editing, onSelect, onVertices, onCancel };
  });

  const mode = request?.mode ?? 'select';
  useEffect(() => tools.setReadOnly(request === null && !editing), [tools, request, editing]);
  // Точки нормализованы к своему листу: на другом они значили бы другое место.
  const sheetKey = sheet === null ? null : `${sheet.revision_id}:${sheet.page_index}`;
  useEffect(() => {
    tools.send({ type: 'cancel' });
    tools.send({ type: 'setMode', mode });
  }, [tools, mode, request, sheetKey]);
  const wanted = editing ? DRAFT_ID : activeId;
  useEffect(() => {
    tools.send({ type: 'selectMeasurement', measurementId: wanted });
  }, [tools, wanted]);

  useEffect(() => {
    tools.setHandlers({
      onCompleted: (shape) => {
        const { request: open, sheet: at } = latest.current;
        if (open !== null && at !== null) {
          open.onDone({ sheet: at, points: pointsToPairs(shape.points) });
        }
      },
      onVertexDragged: (drag) => {
        if (drag.measurementId === DRAFT_ID) latest.current.onVertices(pointsToPairs(drag.points));
      },
    });
    return tools.subscribe((state) => {
      const now = latest.current;
      setPlaced(state.points.length);
      const expected = now.editing ? DRAFT_ID : now.activeId;
      if (state.selectedId !== expected) {
        // Пока открыта форма, щелчок по соседнему участку выбор не меняет.
        if (now.editing || now.request !== null) {
          tools.send({ type: 'selectMeasurement', measurementId: expected });
        } else now.onSelect(state.selectedId);
      }
      // Щелчок по первой точке замыкает контур: сама она вершиной второй раз не становится.
      const last = state.points.at(-1);
      if (state.mode === 'polygon' && last && now.page && state.points.length > 3) {
        const placement = placeViewportPage(now.page, camera.getState());
        const [first] = state.points;
        if (
          first &&
          clickClosesPolygon(
            state.mode,
            [first, first, first].map((point) => toScreenPoint(point, placement)),
            toScreenPoint(last, placement),
            CLOSE_RADIUS_PX,
          )
        ) {
          tools.send({ type: 'backspace' });
          tools.send({ type: 'finish' });
        }
      }
    });
  }, [tools, camera]);

  const drawing = request !== null;
  useEffect(() => {
    if (!drawing) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (isTyping(event.target)) return;
      if (event.key === 'Enter') {
        // Фокус мог остаться на кнопке «Обвести»: Enter нажал бы её ещё раз.
        event.preventDefault();
        tools.send({ type: 'finish' });
      } else if (event.key === 'Backspace') {
        event.preventDefault();
        tools.send({ type: 'backspace' });
      } else if (event.key === 'Escape') {
        event.preventDefault();
        if (tools.getState().points.length > 0) tools.send({ type: 'cancel' });
        else latest.current.onCancel();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [tools, drawing]);

  return useMemo(() => ({ tools, placed }), [tools, placed]);
};
