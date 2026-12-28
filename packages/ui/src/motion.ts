'use client';

/**
 * Движение интерфейса.
 *
 * По умолчанию портал следует системе. Но система просит «меньше движения» и тогда, когда человек
 * этого не выбирал: удалённый рабочий стол Windows выключает анимации сам. Поэтому выбор можно
 * сделать и в портале. Итог лежит в `data-motion` на <html>: его до первой отрисовки ставит
 * `ThemeScript`, по нему работают стили и `prefersReducedMotion`.
 */

import { useSyncExternalStore } from 'react';

export type MotionChoice = 'system' | 'on' | 'off';

const MOTION_EVENT = 'quantor:motion';
const STORAGE_KEY = 'quantor-motion';
/** Выбор на случай, когда хранилище закрыто (приватный режим): живёт до перезагрузки. */
let unsaved: MotionChoice = 'system';
const SYSTEM_QUERY = '(prefers-reduced-motion: reduce)';

export const systemReducesMotion = (): boolean =>
  typeof window !== 'undefined' && window.matchMedia(SYSTEM_QUERY).matches;

/** Просит ли человек меньше движения: выбор в портале, а без него - настройка системы. */
export const prefersReducedMotion = (): boolean => {
  if (typeof document === 'undefined') return false;
  const attribute = document.documentElement.getAttribute('data-motion');
  return attribute === null ? systemReducesMotion() : attribute === 'reduce';
};

export const readMotionChoice = (): MotionChoice => {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    return saved === 'on' || saved === 'off' ? saved : 'system';
  } catch {
    return unsaved;
  }
};

export const applyMotionChoice = (choice: MotionChoice): void => {
  unsaved = choice;
  try {
    if (choice === 'system') localStorage.removeItem(STORAGE_KEY);
    else localStorage.setItem(STORAGE_KEY, choice);
  } catch {
    /* остаётся `unsaved` */
  }
  const reduce = choice === 'system' ? systemReducesMotion() : choice === 'off';
  document.documentElement.setAttribute('data-motion', reduce ? 'reduce' : 'full');
  window.dispatchEvent(new Event(MOTION_EVENT));
};

const subscribe = (onChange: () => void): (() => void) => {
  const system = window.matchMedia(SYSTEM_QUERY);
  window.addEventListener(MOTION_EVENT, onChange);
  system.addEventListener('change', onChange);
  return () => {
    window.removeEventListener(MOTION_EVENT, onChange);
    system.removeEventListener('change', onChange);
  };
};

export const useMotionChoice = (): MotionChoice =>
  useSyncExternalStore(subscribe, readMotionChoice, () => 'system');

export const useSystemReducesMotion = (): boolean =>
  useSyncExternalStore(subscribe, systemReducesMotion, () => false);
