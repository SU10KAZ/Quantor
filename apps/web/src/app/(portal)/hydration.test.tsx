import type { MetaResponse, SessionResponse } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import { act, type ReactNode } from 'react';
import { hydrateRoot, type Root } from 'react-dom/client';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { BottomNav } from '@/components/shell/BottomNav';
import { TopBar } from '@/components/shell/TopBar';
import { VorFillScreen } from '@/components/vor-fill/VorFillScreen';
import { queryKeys } from '@/lib/queries';
import { jobQueueKey } from '@/lib/jobs/queue-queries';
import { sessionQueryKey } from '@/lib/session';

import Building3dRoute from './projects/[projectId]/building3d/page';
import CadPage from './projects/[projectId]/cad/page';
import CalcsRoute from './projects/[projectId]/calcs/page';
import RemarksRoute from './projects/[projectId]/remarks/page';
import QueueRoute from './queue/page';

/**
 * Гидрация страниц портала (React #418). Оболочка гидрируется раньше страницы и успевает получить
 * `meta` и сеанс: к гидрации страницы они уже в кеше, а сервер рисовал её без них.
 */

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/projects/p1',
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock('@/components/projects/building3d/BuildingViewerLazy', () => ({
  BuildingViewerLazy: () => <p>просмотрщик</p>,
}));

const META: MetaResponse = {
  api_version: '1.0.0',
  schema_version: 10,
  environment: 'test',
  stage: 'stage-2b',
  features: { 'cad.export': true, 'tender.exchange': true },
  auth_mode: 'local',
};

const SESSION: SessionResponse = {
  authenticated: true,
  auth_mode: 'local',
  permissions: ['system.admin', 'tender.calc.read', 'jobs.read', 'jobs.manage'],
  user: { id: 'u1', email: 'u1@example.test', display_name: 'Пётр', is_platform_admin: true },
  workspaces: [],
};

const DOCUMENT = {
  id: 'd1',
  display_name: 'АР1.pdf',
  document_kind: 'pdf',
  include_in_calc: true,
};
const REVISION = {
  id: 'r1',
  document_id: 'd1',
  geometry_status: 'ready',
  sheet_count: 3,
  created_at: '2026-12-01T10:00:00Z',
};

const client = (loaded: boolean): QueryClient => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Number.POSITIVE_INFINITY } },
  });
  if (loaded) {
    queryClient.setQueryData(queryKeys.meta, META);
    queryClient.setQueryData(sessionQueryKey, SESSION);
    queryClient.setQueryData(jobQueueKey(), { items: [], total: 0 });
    // Их спрашивает нижняя полоса, которая гидрируется раньше страницы.
    queryClient.setQueryData(queryKeys.documents('p1'), { items: [DOCUMENT], total: 1 });
    queryClient.setQueryData(queryKeys.projectRevisions('p1'), [REVISION]);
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

/** Раздел, который открывает флаг: без `meta` его в полосе нет. */
const SECTION_BY_FLAG = 'a[href="/projects/p1/building3d"]';

/** `server` есть в разметке сервера, `loaded` - только после прихода данных оболочки. */
const CASES: readonly {
  name: string;
  page: ReactNode;
  server: string;
  loaded: string;
}[] = [
  {
    name: 'Замечания',
    page: <RemarksRoute params={params} />,
    server: 'main',
    loaded: SECTION_BY_FLAG,
  },
  {
    name: 'Здание',
    page: <Building3dRoute params={params} />,
    server: 'main',
    loaded: 'main.overflow-hidden',
  },
  {
    name: 'Расчёты',
    page: <CalcsRoute params={params} />,
    server: 'main',
    loaded: SECTION_BY_FLAG,
  },
  { name: 'Очередь', page: <QueueRoute />, server: 'main', loaded: '[data-testid="queue-counts"]' },
  {
    name: 'Заполнение ВОР',
    page: <VorFillScreen projectId="p1" />,
    server: 'main',
    loaded: SECTION_BY_FLAG,
  },
  {
    name: 'шапка',
    page: <TopBar title="Проекты" />,
    server: 'button[aria-haspopup="menu"]',
    // Кнопка есть и без сеанса; имя в ней - только с ним.
    loaded: 'button[aria-label="Учётная запись: Пётр"]',
  },
  {
    name: 'шапка проекта с адресом «Листов»',
    page: <TopBar project={{ id: 'p1', name: 'ЖК Пример' }} section="summary" />,
    server: 'nav',
    loaded: 'a[href="/projects/p1/workspace?revision=r1"]',
  },
  {
    name: 'нижняя навигация',
    page: <BottomNav />,
    server: 'nav',
    loaded: SECTION_BY_FLAG,
  },
];

const roots: Root[] = [];
const containers: HTMLElement[] = [];

const hydrate = async (page: ReactNode) => {
  const container = document.createElement('div');
  container.innerHTML = renderToString(withClient(false, page));
  document.body.append(container);
  containers.push(container);
  const server = container.cloneNode(true) as HTMLElement;

  // Расхождение атрибутов React пишет только в консоль, `onRecoverableError` о нём не узнаёт.
  const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
  const recovered: string[] = [];
  await act(async () => {
    roots.push(
      hydrateRoot(container, withClient(true, page), {
        onRecoverableError: (error) => recovered.push(String(error)),
      }),
    );
  });
  return { container, server, recovered, logged: logged.mock.calls.map((call) => String(call[0])) };
};

beforeEach(() => {
  // Свои данные страниц до гидрации не приходят: их запросы уходят только после неё.
  vi.stubGlobal(
    'fetch',
    vi.fn(() => new Promise<Response>(() => undefined)),
  );
});

afterEach(async () => {
  await act(async () => roots.splice(0).forEach((root) => root.unmount()));
  containers.splice(0).forEach((container) => container.remove());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('гидрация, когда meta и сеанс уже в кеше', () => {
  it.each(CASES)('$name: разметка сходится с серверной', async ({ page, server, loaded }) => {
    const result = await hydrate(page);

    expect(result.server.querySelector(server)).not.toBeNull();
    expect(result.server.querySelector(loaded)).toBeNull();
    expect(result.recovered).toEqual([]);
    expect(result.logged).toEqual([]);
    expect(result.container.querySelector(loaded)).not.toBeNull();
  });

  it('старый адрес CAD: разметка сходится с серверной', async () => {
    const result = await hydrate(<CadPage params={params} />);

    expect(result.server.querySelector('main')).not.toBeNull();
    expect(result.recovered).toEqual([]);
    expect(result.logged).toEqual([]);
  });
});

describe('переход внутри портала', () => {
  it.each(CASES)('$name: первый же кадр - с данными', ({ page, loaded }) => {
    const frames: boolean[] = [];
    const Frame = ({ children }: { children: ReactNode }) => (
      <div
        ref={(node) => {
          // Ref срабатывает при первой же фиксации, до эффектов и повторных отрисовок.
          if (node) frames.push(node.querySelector(loaded) !== null);
        }}
      >
        {children}
      </div>
    );
    render(withClient(true, <Frame>{page}</Frame>));

    expect(frames[0]).toBe(true);
  });
});
