'use client';

import { useCallback, useSyncExternalStore } from 'react';

import type { CanvasMode } from '@/components/workspace/cad/types';

const KEY = 'quantor.sheet.view';

const isView = (value: string | null): value is CanvasMode =>
  value === 'plan' || value === 'split' || value === '3d';

const listeners = new Set<() => void>();
/** Хранилище закрыто браузером: выбор живёт до закрытия страницы. */
let memory: CanvasMode | null = null;

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

const read = (): CanvasMode => {
  if (memory !== null) return memory;
  try {
    const stored = window.sessionStorage.getItem(KEY);
    return isView(stored) ? stored : 'plan';
  } catch {
    return 'plan';
  }
};

const write = (view: CanvasMode) => {
  try {
    window.sessionStorage.setItem(KEY, view);
    memory = null;
  } catch {
    memory = view;
  }
  for (const listener of listeners) listener();
};

/**
 * Вид листа: план, план рядом с 3D или 3D. Помнится до закрытия вкладки браузера, новый вход всегда
 * начинается с плана.
 */
export const useSheetView = (): readonly [CanvasMode, (view: CanvasMode) => void] => {
  const view = useSyncExternalStore<CanvasMode>(subscribe, read, () => 'plan');
  return [view, useCallback((next: CanvasMode) => write(next), [])];
};
