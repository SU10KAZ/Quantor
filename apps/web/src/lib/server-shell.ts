import type { MetaResponse } from '@quantor/api-client';
import { dehydrate, QueryClient, type DehydratedState } from '@tanstack/react-query';
import { cookies } from 'next/headers';

import { env } from '@/lib/env';
import type { ServerSession } from '@/lib/server-session';
import { META_QUERY_KEY, SESSION_QUERY_KEY } from '@/lib/shell-query-keys';

/**
 * Возможности и сеанс сразу в странице.
 *
 * Без них браузер сначала загружает код, потом спрашивает `meta` и сеанс и лишь затем - данные
 * раздела. На телефоне каждый такой круг заметен.
 */

const META_PATH = '/api/v1/meta';

// Это ускорение, а не условие показа: дольше страница не ждёт, браузер спросит сам.
const TIMEOUT_MS = 1500;

export const fetchServerMeta = async (): Promise<MetaResponse | null> => {
  const cookieHeader = (await cookies()).toString();
  try {
    const response = await fetch(`${env.apiInternalBaseUrl}${META_PATH}`, {
      headers: cookieHeader ? { cookie: cookieHeader } : {},
      // Возможности зависят от пространства спрашивающего.
      cache: 'no-store',
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    if (!response.ok) return null;
    return (await response.json()) as MetaResponse;
  } catch {
    return null;
  }
};

/** Кеш запросов для клиента. Чего прочитать не удалось, того в нём нет. */
export const shellState = (meta: MetaResponse | null, session: ServerSession): DehydratedState => {
  const queryClient = new QueryClient();
  if (meta !== null) queryClient.setQueryData(META_QUERY_KEY, meta);
  if (session !== null) {
    // Сеанс сразу считается устаревшим: права видны без ожидания, но браузер всё равно спросит его
    // сам - этот ответ выдаёт cookie подтверждения, если она потерялась. Токен, выданный серверу
    // портала, браузеру не принадлежит, поэтому в страницу не попадает.
    queryClient.setQueryData(SESSION_QUERY_KEY, { ...session, csrf_token: null }, { updatedAt: 0 });
  }
  return dehydrate(queryClient);
};
