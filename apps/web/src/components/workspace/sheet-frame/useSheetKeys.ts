'use client';

import { useEffect, useRef } from 'react';

import { sheetStepOf } from './sheet-keys';

/** Соседний лист с клавиатуры: стрелки влево и вправо, PageUp и PageDown. */
export const useSheetKeys = (onStep: (step: -1 | 1) => void): void => {
  const latest = useRef(onStep);
  useEffect(() => {
    latest.current = onStep;
  });
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const step = sheetStepOf(event);
      if (step === null) return;
      event.preventDefault();
      latest.current(step);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
};
