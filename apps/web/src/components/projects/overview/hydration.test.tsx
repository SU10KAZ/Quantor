import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, type ReactNode } from 'react';
import { hydrateRoot, type Root } from 'react-dom/client';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import ProjectRoute from '@/app/(portal)/projects/[projectId]/page';
import ProjectsRoute from '@/app/(portal)/projects/page';
import { SESSION_QUERY_KEY } from '@/lib/shell-query-keys';
import { queryKeys } from '@/lib/queries';

/**
 * Гидрация «Обзора» и списка проектов. Оболочка гидрируется раньше страницы и успевает получить
 * флаги, документы и ревизии, а сервер рисовал страницу без них.
 */

// `ViewTransition` есть только в React, который подставляет Next; в тестах - обычный.
vi.mock('react', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ViewTransition: ({ children }: { readonly children: ReactNode }) => children,
}));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/projects/p1',
  useSearchParams: () => new URLSearchParams(),
}));

const client = (loaded: boolean): QueryClient => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Number.POSITIVE_INFINITY } },
  });
  if (loaded) {
    queryClient.setQueryData(SESSION_QUERY_KEY, {
      authenticated: true,
      permissions: ['project.create', 'document.upload', 'tender_import.create_project'],
    });
    queryClient.setQueryData(queryKeys.meta, {
      features: { 'cad.export': true, 'integrations.tenderhub': true },
      auth_mode: 'local',
    });
    queryClient.setQueryData(queryKeys.documents('p1'), {
      items: [{ id: 'd1', display_name: 'АР1.pdf', document_kind: 'pdf', include_in_calc: true }],
      total: 1,
    });
    queryClient.setQueryData(queryKeys.projectRevisions('p1'), [
      {
        id: 'r1',
        document_id: 'd1',
        geometry_status: 'ready',
        sheet_count: 3,
        created_at: '2026-12-01T10:00:00Z',
      },
    ]);
  }
  return queryClient;
};

// Выполненный промис: `use` не приостанавливает отрисовку, и в серверной разметке есть сама страница.
const params = Object.assign(Promise.resolve({ projectId: 'p1' }), {
  status: 'fulfilled' as const,
  value: { projectId: 'p1' },
});

const withClient = (loaded: boolean, children: ReactNode) => (
  <QueryClientProvider client={client(loaded)}>{children}</QueryClientProvider>
);

let root: Root | null = null;

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => new Promise<Response>(() => undefined)),
  );
});

afterEach(async () => {
  await act(async () => root?.unmount());
  document.body.innerHTML = '';
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('гидрация, когда данные оболочки уже в кеше', () => {
  it.each([
    { name: 'Обзор', page: <ProjectRoute params={params} />, loaded: 'АР1' },
    { name: 'Проекты', page: <ProjectsRoute />, loaded: 'Из TenderHUB' },
  ])('$name: разметка сходится с серверной', async ({ page, loaded }) => {
    const container = document.createElement('div');
    container.innerHTML = renderToString(withClient(false, page));
    document.body.append(container);
    expect(container.querySelector('main')).not.toBeNull();
    expect(container.textContent).not.toContain(loaded);

    // Расхождение атрибутов React пишет только в консоль, `onRecoverableError` о нём не узнаёт.
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const recovered: string[] = [];
    await act(async () => {
      root = hydrateRoot(container, withClient(true, page), {
        onRecoverableError: (error) => recovered.push(String(error)),
      });
    });

    expect(recovered).toEqual([]);
    expect(logged.mock.calls).toEqual([]);
    expect(container.textContent).toContain(loaded);
  });
});
