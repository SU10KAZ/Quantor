import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Suspense, type ComponentType } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';

import { testFloors } from '@/lib/overview/test-floors';
import type * as queries from '@/lib/queries';

import Building3dPage from './page';

const url = vi.hoisted(() => ({ query: '', replace: vi.fn(), ifc: false, calcs: false }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: url.replace }),
  usePathname: () => '/projects/p1/building3d',
  useSearchParams: () => new URLSearchParams(url.query),
}));
// Тяжёлые экраны грузятся динамически: здесь важно лишь, какой из них выбран.
vi.mock('next/dynamic', async () => {
  const { lazy } = await import('react');
  return {
    default: (load: () => Promise<ComponentType>) => lazy(async () => ({ default: await load() })),
  };
});
vi.mock('@/components/projects/building3d/SheetBuilding', async () => {
  const { useBuildingChrome } =
    await import('@/components/projects/building3d/shell/building-chrome');
  return {
    SheetBuilding: ({ sources, solo }: { sources: { name: string }[]; solo: string | null }) => (
      <>
        <p>
          Черновик по листам: {sources.map((item) => item.name).join()} / {solo ?? 'все'}
        </p>
        {useBuildingChrome().menu}
      </>
    ),
  };
});
vi.mock('@/components/projects/building3d/SlabPreview', () => ({
  SlabPreview: () => <p>Прежняя сборка</p>,
}));
vi.mock('@/components/projects/building3d/MaskSite', async () => {
  const { useBuildingChrome } =
    await import('@/components/projects/building3d/shell/building-chrome');
  return {
    MaskSite: () => (
      <>
        <p>Площадка</p>
        {useBuildingChrome().menu}
      </>
    ),
  };
});
vi.mock('@/components/projects/building3d/MaskSheets', () => ({
  MaskSheets: () => <p>Список листов</p>,
}));
vi.mock('@/components/projects/building3d/BuildingViewerLazy', async () => {
  const { useBuildingChrome } =
    await import('@/components/projects/building3d/shell/building-chrome');
  const Viewer = ({ mep }: { mep: boolean }) => {
    const { menu, snapshotOf, snapshotSpare } = useBuildingChrome();
    return (
      <>
        <p>{mep ? 'Сети на листах АР' : 'Конструкции по листам АР'}</p>
        {menu}
        <p>
          Снимок: {snapshotOf ?? 'нет'}
          {snapshotSpare && ', запасной'}
        </p>
      </>
    );
  };
  return { BuildingViewerLazy: Viewer };
});
vi.mock('@/components/projects/building3d/MonolithVolumes', () => ({
  MonolithVolumes: () => null,
}));
vi.mock('@/components/projects/building3d/MonolithSourceReport', () => ({
  MonolithSourceReport: () => <p>Отчёт АР и КР</p>,
}));
vi.mock('@/components/projects/ProjectIfc', () => ({
  ProjectIfc: ({ checking }: { checking: boolean }) => (
    <p>{checking ? 'Очередь КР' : 'Выгрузка КР'}</p>
  ),
}));
vi.mock('@/components/projects/ProjectSections', () => ({ ProjectSections: () => null }));
vi.mock('@/components/shell/TopBar', () => ({ TopBar: () => null }));
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof queries>()),
  useMeta: () => ({ isSuccess: true }),
  useFeatures: () => ({
    'cad.export': true,
    'cad.ifc_export': url.ifc,
    'tender.exchange': url.calcs,
  }),
  useProject: () => ({ data: { name: 'ЖК Пример' } }),
}));
vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  listCadMonolithVolumes: vi.fn(async () => ({ data: [] })),
  readCadBuildingMasks: vi.fn(),
  readCadFloorStates: vi.fn(),
}));

const source = (id: string) => ({
  filename: `КР ${id}.pdf`,
  revision_id: id,
  sha256: 'a',
  job_id: `j${id}`,
  sheets: [],
});

const show = async () => {
  await act(async () => {
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <Suspense>
          <Building3dPage params={Promise.resolve({ projectId: 'p1' })} />
        </Suspense>
      </QueryClientProvider>,
    );
  });
};

const open = async (query: string, masks: Partial<client.CadBuildingMasksRead>) => {
  url.query = query;
  vi.mocked(client.readCadBuildingMasks).mockResolvedValue({
    data: { project_id: 'p1', sources: [source('б'), source('а')], preview: null, ...masks },
  } as never);
  await show();
};

beforeEach(() => {
  vi.clearAllMocks();
  url.ifc = false;
  url.calcs = false;
  vi.mocked(client.readCadFloorStates).mockResolvedValue({ data: testFloors([]) } as never);
});

it('сборки нет - черновик по листам со всеми томами; том из адреса открыт отдельно', async () => {
  await open('source=masks&volume=б', {});
  expect(await screen.findByText('Черновик по листам: а,б / б')).toBeVisible();
});

it('список листов остаётся на своей вкладке', async () => {
  await open('source=masks&list=1', {});
  expect(await screen.findByText('Список листов')).toBeVisible();
  expect(screen.queryByText(/Черновик по листам/)).toBeNull();
});

it('открывает сразу все тома даже при наличии площадки и поэтажного расчёта', async () => {
  await open('', {
    site: { job_id: 's' } as never,
    preview: { floors: [], revision_id: 'а' } as never,
  });
  expect(await screen.findByText('Черновик по листам: а,б / все')).toBeVisible();
  expect(screen.queryByText('Площадка')).toBeNull();
  const menu = screen;
  expect(menu.getByRole('menuitemradio', { name: 'Всё здание' })).toHaveAttribute(
    'aria-checked',
    'true',
  );
  fireEvent.click(menu.getByRole('menuitemradio', { name: 'Схема площадки' }));
  expect(url.replace).toHaveBeenLastCalledWith('/projects/p1/building3d?source=masks&zone=all', {
    scroll: false,
  });
});

it('прямой адрес площадки открывает её, из меню можно вернуться ко всем томам', async () => {
  await open('zone=all', { site: { job_id: 's' } as never });
  expect(await screen.findByText('Площадка')).toBeVisible();
  fireEvent.click(screen.getByRole('menuitemradio', { name: 'Всё здание' }));
  expect(url.replace).toHaveBeenLastCalledWith('/projects/p1/building3d?source=masks', {
    scroll: false,
  });
});

it('прямой адрес поэтажного расчёта сохраняет прежнюю сборку', async () => {
  await open('grid=1', { preview: { floors: [], revision_id: 'а' } as never });
  expect(await screen.findByText('Прежняя сборка')).toBeVisible();
  expect(screen.queryByText(/Черновик по листам/)).toBeNull();
});

it('отчёт «АР и КР» - отдельный раздел: масок и стен здания он не запрашивает', async () => {
  await open('source=compare', {});
  expect(await screen.findByText('Отчёт АР и КР')).toBeVisible();
  expect(screen.getByRole('link', { name: /Здание/ })).toBeVisible();
  expect(client.readCadBuildingMasks).not.toHaveBeenCalled();
});

const openMenu = async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'Ещё по зданию' }));
  return within(screen.getByRole('menu'));
};

it('в «Ещё» остались таблицы, сверка и листы без второй модели', async () => {
  await open('source=masks&list=1', { preview: { floors: [], revision_id: 'а' } as never });
  const menu = await openMenu();
  expect(menu.getByRole('menuitemradio', { name: 'Поэтажный расчёт' })).toBeVisible();
  expect(menu.queryByText('Модель по листам АР')).toBeNull();
  fireEvent.click(menu.getByRole('menuitem', { name: 'Таблицы монолита' }));
  expect(url.replace).toHaveBeenLastCalledWith('/projects/p1/building3d?source=monolith', {
    scroll: false,
  });
  fireEvent.click((await openMenu()).getByRole('menuitem', { name: 'АР и КР' }));
  expect(url.replace).toHaveBeenLastCalledWith('/projects/p1/building3d?source=compare', {
    scroll: false,
  });
  fireEvent.click((await openMenu()).getByRole('menuitem', { name: 'Листы КР' }));
  expect(url.replace).toHaveBeenLastCalledWith('/projects/p1/building3d?source=masks&list=1', {
    scroll: false,
  });
});

it('с экрана без модели назад ведёт на «Здание»', async () => {
  await open('source=monolith', {});
  expect(await screen.findByText('Таблицы монолита')).toBeVisible();
  expect(screen.getByRole('link', { name: /Здание/ })).toHaveAttribute(
    'href',
    '/projects/p1/building3d',
  );
});

it('состояния листов не прочитались - сообщение с повтором над разделом', async () => {
  vi.mocked(client.readCadFloorStates).mockRejectedValueOnce(new Error('сеть'));
  await open('source=sheets', {});
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('Не удалось прочитать, какие листы приняты');
  expect(await screen.findByText(/Черновик по листам/)).toBeVisible();
  fireEvent.click(within(alert).getByRole('button', { name: 'Повторить' }));
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  expect(client.readCadFloorStates).toHaveBeenCalledTimes(2);
});

it.each(['monolith', 'compare'])('раздел %s об ошибке состояний листов молчит', async (name) => {
  vi.mocked(client.readCadFloorStates).mockRejectedValue(new Error('сеть'));
  await open(`source=${name}`, {});
  await waitFor(() => expect(client.readCadFloorStates).toHaveBeenCalled());
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(screen.queryByRole('alert')).toBeNull();
});

it.each(['source=sheets', 'group=7&floor=1&detail=1', 'source=sheets&floor=1'])(
  'старый адрес %s открывает КР',
  async (query) => {
    await open(query, {});
    expect(await screen.findByText(/Черновик по листам/)).toBeVisible();
    expect(screen.queryByText(/Конструкции по листам АР/)).toBeNull();
  },
);
it('при отсутствии КР нет перехода на запасную геометрию АР', async () => {
  await open('source=sheets', { sources: [], assemblies: [] });
  expect(await screen.findByText('Модель КР ещё не построена')).toBeVisible();
  expect(screen.queryByText(/Конструкции по листам АР/)).toBeNull();
});
it.each([
  ['check=1', 'Очередь КР', 'Проверка IFC'],
  ['download=ifc', 'Выгрузка КР', 'Получить IFC'],
])('режим %s сохраняет том и сетку для 3D', async (query, title, label) => {
  url.ifc = true;
  await open(query + '&volume=kr2&frame=volume', {});
  expect(await screen.findByText(title)).toBeVisible();
  expect(screen.getByRole('link', { name: label })).toHaveAttribute('aria-current', 'page');
  expect(screen.getByRole('link', { name: '3D-модель' })).toHaveAttribute(
    'href',
    '/projects/p1/building3d?source=masks&volume=kr2&frame=volume',
  );
  expect(client.readCadBuildingMasks).not.toHaveBeenCalled();
});
it('переход в режим IFC сохраняет том при наличии старой сборки', async () => {
  url.ifc = true;
  await open('volume=а&frame=building', { preview: { floors: [], revision_id: 'б' } as never });
  expect(await screen.findByText('Черновик по листам: а,б / а')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Получить IFC' })).toHaveAttribute(
    'href',
    '/projects/p1/building3d?download=ifc&volume=%D0%B0&frame=building',
  );
});
it('флаг выгрузки действует и для прямой ссылки', async () => {
  await open('download=ifc', {});
  expect(await screen.findByText('Выгрузка IFC недоступна')).toBeVisible();
  expect(screen.queryByText('Выгрузка КР')).toBeNull();
});

const noKr = { sources: [], assemblies: [] };

it.each([
  ['source=mep', {}, 'Сети на листах АР'],
  ['source=mep&group=k4&floor=1&detail=1', {}, 'Сети на листах АР'],
  ['source=sheets', {}, 'Конструкции по листам АР'],
  ['group=7&floor=1&detail=1', {}, 'Конструкции по листам АР'],
  ['', noKr, 'Конструкции по листам АР'],
  ['', {}, 'Черновик по листам: а,б / все'],
])('с расчётами адрес «%s» открывает свою модель', async (query, masks, title) => {
  url.calcs = true;
  await open(query, masks);
  expect(await screen.findByText(title)).toBeVisible();
});

it('из модели КР в меню есть вход в «ВИС»', async () => {
  url.calcs = true;
  await open('', {});
  fireEvent.click(await screen.findByRole('menuitemradio', { name: 'ВИС (ЭОМ СС)' }));
  expect(url.replace).toHaveBeenLastCalledWith('/projects/p1/building3d?source=mep', {
    scroll: false,
  });
});

it('тома КР не прочитались - модель по листам АР остаётся под сообщением', async () => {
  url.calcs = true;
  url.query = '';
  vi.mocked(client.readCadBuildingMasks).mockRejectedValue(new Error('сеть'));
  await show();
  expect(await screen.findByText('Конструкции по листам АР')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent('Не удалось проверить контуры КР');
});
