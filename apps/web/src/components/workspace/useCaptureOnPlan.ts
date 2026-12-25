'use client';

import { useEffect, useRef } from 'react';

import { useCompact } from '@/lib/use-compact';
import { useWorkspaceStore } from '@/store/workspace';

/**
 * Узкий экран: пока на плане отмечают участок, панель закрыта - рамку рисуют на всём чертеже. Участок
 * отмечен - панель открывается с формой замечания; отметку отменили или ушли с листа - не открывается.
 */
export const useCaptureOnPlan = (capturing: boolean, drafted: boolean): void => {
  const compact = useCompact();
  const was = useRef(false);
  useEffect(() => {
    const store = useWorkspaceStore.getState();
    if (compact && capturing) store.setCompactPane(null);
    else if (compact && was.current && drafted) store.openRight();
    was.current = capturing;
  }, [compact, capturing, drafted]);
};
