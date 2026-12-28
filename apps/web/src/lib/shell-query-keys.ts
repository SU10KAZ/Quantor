/**
 * Ключи запросов оболочки. Отдельный модуль без хуков: по ним сервер портала кладёт ответы в
 * страницу (`server-shell.ts`), а клиент находит их в кеше.
 */
export const META_QUERY_KEY = ['meta'] as const;
export const SESSION_QUERY_KEY = ['session'] as const;
