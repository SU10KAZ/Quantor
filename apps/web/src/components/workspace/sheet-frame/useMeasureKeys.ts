'use client';

import { useEffect } from 'react';

import { spaceBelongsToControl, watchFocusSource } from '@/lib/viewer/spaceKey';
import type { ToolController } from '@/lib/viewer/tool-controller';

import { isTyping } from './sheet-keys';

interface IMeasureKeysInput {
  readonly tools: ToolController;
  readonly canMeasure: boolean;
  /** V - «Выбор». */
  readonly onPointer: () => void;
  /** H - «Панорама». */
  readonly onPan: () => void;
  /** Delete на выбранном сохранённом измерении. */
  readonly onDelete: (id: string) => void;
}

/**
 * Клавиатура инструментов: Enter завершает, Backspace убирает вершину черновика, Delete — выбранное
 * сохранённое измерение, Esc отменяет. Delete живёт над машиной состояний намеренно: удаление —
 * запрос к серверу, а не переход черновика (UX_MEASUREMENT_WORKFLOW).
 */
export const useMeasureKeys = ({
  tools,
  canMeasure,
  onPointer,
  onPan,
  onDelete,
}: IMeasureKeysInput): void => {
  // Чем получен фокус - щелчком или клавиатурой: от этого зависит, чей пробел.
  useEffect(() => watchFocusSource(), []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (isTyping(event.target)) return;

      // По физической клавише, чтобы работало в русской раскладке.
      if (!event.ctrlKey && !event.metaKey && !event.altKey) {
        if (event.code === 'KeyV') {
          if (!event.repeat) onPointer();
          return;
        }
        if (event.code === 'KeyH') {
          if (!event.repeat) onPan();
          return;
        }
      }

      const state = tools.getState();
      const canDeleteSaved =
        canMeasure && state.selectedId !== null && state.points.length === 0 && state.drag === null;

      if (canDeleteSaved && (event.key === 'Delete' || event.key === 'Backspace')) {
        event.preventDefault();
        if (state.selectedId !== null) onDelete(state.selectedId);
        return;
      }

      if (event.key === 'Enter') tools.send({ type: 'finish' });
      if (event.key === 'Backspace') tools.send({ type: 'backspace' });
      if (event.key === 'Escape' && !event.defaultPrevented) tools.send({ type: 'cancel' });
      if (event.code === 'Space' && !spaceBelongsToControl(event.target)) {
        tools.send({ type: 'setPanOverride', pressed: true });
      }
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.code === 'Space') tools.send({ type: 'setPanOverride', pressed: false });
    };

    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('keyup', onKeyUp);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('keyup', onKeyUp);
    };
  }, [tools, onPointer, onPan, onDelete, canMeasure]);
};
