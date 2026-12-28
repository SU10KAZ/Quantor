'use client';

import { useEffect, useRef } from 'react';

import { ESC_OWNERS } from '@/components/workspace/cad/ConstructionCard';
import { useWorkspaceStore } from '@/store/workspace';

/** Esc снимает выбор конструкции; в правке это делает её форма в панели, и карточки здесь нет. */
export const useCardEscape = (onClose: () => void): void => {
  const latest = useRef(onClose);
  useEffect(() => {
    latest.current = onClose;
  });
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (event.target instanceof Element && event.target.closest(ESC_OWNERS)) return;
      // Esc при калибровке отменяет её точки, а не выбор конструкции.
      if (useWorkspaceStore.getState().tool === 'scale') return;
      event.preventDefault();
      latest.current();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, []);
};
