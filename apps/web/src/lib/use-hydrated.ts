'use client';

import { useSyncExternalStore } from 'react';

const subscribe = () => () => undefined;

/**
 * Первый рендер на клиенте уже закончен. На сервере и при гидрации - `false`, при обычном монтировании
 * сразу `true`: данные, которых сервер не видел, не расходятся с его разметкой.
 */
export const useHydrated = (): boolean =>
  useSyncExternalStore(
    subscribe,
    () => true,
    () => false,
  );
