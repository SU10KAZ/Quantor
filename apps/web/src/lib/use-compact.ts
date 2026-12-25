'use client';

import { useSyncExternalStore } from 'react';

/** Телефон и планшет: панели рабочей области не помещаются рядом с чертежом. */
const COMPACT_QUERY = '(max-width: 1023px)';

const subscribe = (onChange: () => void) => {
  const query = window.matchMedia(COMPACT_QUERY);
  query.addEventListener('change', onChange);
  return () => query.removeEventListener('change', onChange);
};

/** Узкий экран рабочей области (<1024 px). На сервере - десктоп: размер там неизвестен. */
export const useCompact = (): boolean =>
  useSyncExternalStore(
    subscribe,
    () => window.matchMedia(COMPACT_QUERY).matches,
    () => false,
  );
