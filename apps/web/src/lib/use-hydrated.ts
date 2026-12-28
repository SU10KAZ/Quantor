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

/**
 * Ключ и включение запроса, который оболочка портала отправляет раньше, чем гидрируется страница
 * (`meta`, сеанс). Сервер его не выполняет, а к гидрации страницы ответ бывает уже в кеше, и первая
 * отрисовка разошлась бы с разметкой сервера (React #418). Поэтому до конца гидрации запрос смотрит на
 * пустой выключенный ключ - «ещё не загружено», как на сервере, - а сразу после неё на настоящий.
 */
export const useKeyAfterHydration = (
  queryKey: readonly string[],
): { readonly queryKey: readonly string[]; readonly enabled: boolean } => {
  const hydrated = useHydrated();
  return { queryKey: hydrated ? queryKey : [...queryKey, 'hydrating'], enabled: hydrated };
};
