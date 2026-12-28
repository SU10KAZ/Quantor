'use client';

import { useSyncExternalStore } from 'react';

/** Та же граница, что `md` в разметке: шире чертёж уживается со строкой листа. */
const PHONE_QUERY = '(max-width: 767px)';

const subscribe = (onChange: () => void) => {
  const query = window.matchMedia(PHONE_QUERY);
  query.addEventListener('change', onChange);
  return () => query.removeEventListener('change', onChange);
};

/** Телефон (<768 px). На сервере - десктоп: размер там неизвестен. */
export const usePhone = (): boolean =>
  useSyncExternalStore(
    subscribe,
    () => window.matchMedia(PHONE_QUERY).matches,
    () => false,
  );
