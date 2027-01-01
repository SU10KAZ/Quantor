import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type * as React from 'react';
import { Suspense, type ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { projectFloorsKey } from '@/lib/overview/queries';
import { testFloor, testFloors, testGroup, testSheet } from '@/lib/overview/test-floors';
import * as queries from '@/lib/queries';

import ProjectPage from './page';

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  meta: { isPending: false },
  query: '',
  compact: false,
}));

// `ViewTransition` есть только в React, который подставляет Next; в тестах - обычный.
vi.mock('react', async (importOriginal) => ({
  ...(await importOriginal<typeof React>()),
  ViewTransition: ({ children }: { readonly children: ReactNode }) => children,
}));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
  usePathname: () => '/projects/p1',
  useSearchParams: () => new URLSearchParams(mocks.query),
}));
vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  listCadMonolithVolumes: vi.fn(),
  listProjectDocuments: vi.fn(),
  listProjectRevisions: vi.fn(),
  listCadProjectRemarks: vi.fn(),
  readCadFloorStates: vi.fn(),
  readCadBuildingSnapshot: vi.fn(),
  readCadQueue: vi.fn(),
  readCadScaleNeeded: vi.fn(),
  listRevisionSheets: vi.fn(),
}));
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof queries>()),
  useFeatures: vi.fn(),
  useMeta: () => mocks.meta,
  useProject: () => ({
    isPending: false,
    data: { name: 'ЖК Пример', last_job: null, sheet_count: 6 },
  }),
  useUpdateDocumentCalc: () => ({ isPending: false, isError: false, mutate: vi.fn() }),
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => true }));
vi.mock('@/lib/use-compact', () => ({ useCompact: () => mocks.compact }));
vi.mock('@/components/projects/CadQueueCard', () => ({
  CadQueueCard: () => <section aria-label="Очередь расчёта" />,
}));
vi.mock('@/components/projects/ProjectBaseStatus', () => ({
  ProjectBaseStatus: () => <aside aria-label="База" />,
}));
vi.mock('@/components/projects/ProjectVolumes', () => ({
  ProjectVolumes: () => <section aria-label="Объёмы сейчас" />,
}));
vi.mock('@/components/projects/DocumentPipelinePanel', () => ({
  DocumentPipelinePanel: ({ document }: { readonly document: { readonly id: string } }) => (
    <section aria-label={`Обработка ${document.id}`} />
  ),
}));
vi.mock('@/components/projects/UploadFilesDialog', () => ({
  UploadFilesDialog: ({ open }: { readonly open: boolean }) =>
    open ? <div role="dialog" aria-label="Загрузка файлов" /> : null,
}));
vi.mock('@/components/shell/AccountMenu', () => ({ AccountMenu: () => null }));

const ok = (data: unknown) => Promise.resolve({ data }) as never;

const typical = testSheet(1, 'review', { title: 'План 2–3 этажей' });

const floors = () =>
  testFloors([
    testGroup([
      testFloor(1, [testSheet(0, 'done')]),
      testFloor(2, [typical]),
      testFloor(3, [typical]),
    ]),
  ]);

const only = (...states: readonly Parameters<typeof testSheet>[1][]) =>
  testFloors([
    testGroup(states.map((state, index) => testFloor(index + 1, [testSheet(index, state)]))),
  ]);

const answer = (data: unknown) => vi.mocked(client.readCadFloorStates).mockReturnValue(ok(data));

const mount = async () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => {
    render(
      <QueryClientProvider client={queryClient}>
        <Suspense fallback={<p>ждём</p>}>
          <ProjectPage params={Promise.resolve({ projectId: 'p1' })} />
        </Suspense>
      </QueryClientProvider>,
    );
  });
  return queryClient;
};

beforeEach(() => {
  vi.resetAllMocks();
  Element.prototype.scrollIntoView = vi.fn();
  mocks.meta = { isPending: false };
  mocks.query = '';
  mocks.compact = false;
  vi.mocked(queries.useFeatures).mockReturnValue({
    'cad.export': true,
    'project.consistency': true,
  });
  vi.mocked(client.listCadMonolithVolumes).mockReturnValue(ok([]));
  vi.mocked(client.listProjectDocuments).mockReturnValue(
    ok({
      items: [{ id: 'd1', display_name: 'АР1.pdf', document_kind: 'pdf', include_in_calc: true }],
      total: 1,
    }),
  );
  vi.mocked(client.listProjectRevisions).mockReturnValue(
    ok([
      {
        id: 'r1',
        document_id: 'd1',
        geometry_status: 'ready',
        processing_status: 'unprocessed',
        sheet_count: 6,
        source_size: 10,
        source_metadata: {},
        created_at: '2026-09-01T10:00:00Z',
      },
    ]),
  );
  vi.mocked(client.listCadProjectRemarks).mockReturnValue(
    ok({ items: [], counts: { open: 0, fixed: 0, closed: 0 } }),
  );
  answer(floors());
  vi.mocked(client.readCadBuildingSnapshot).mockRejectedValue({
    detail: { code: 'BUILDING_SNAPSHOT_NOT_FOUND' },
  });
  vi.mocked(client.readCadQueue).mockReturnValue(ok({ items: [] }));
  vi.mocked(client.readCadScaleNeeded).mockReturnValue(ok({ items: [], total: 0 }));
  vi.mocked(client.listRevisionSheets).mockReturnValue(
    ok({ items: [{ page_index: 0 }, { page_index: 1 }] }),
  );
});

const progress = () => screen.findByRole('region', { name: 'Проверка листов' });

describe('«Обзор» проекта', () => {
  it('ход проверки, под ним объёмы, ниже документы', async () => {
    await mount();
    const block = await progress();
    expect(within(block).getByRole('heading')).toHaveTextContent('Принято 1 из 2 листов');
    expect(within(block).getByRole('img')).toHaveAccessibleName(
      'Приняты: 1, Проверить: 1, Ошибка: 0, Не посчитаны: 0',
    );
    const volumes = screen.getByRole('region', { name: 'Объёмы сейчас' });
    const documents = screen.getByRole('region', { name: 'Документы' });
    expect(block.compareDocumentPosition(volumes)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(volumes.compareDocumentPosition(documents)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(await within(documents).findByRole('button', { name: /АР1/ })).toHaveTextContent(
      'Проверить: 12 плана',
    );
  });

  it('«Проверить следующий лист» называет лист и открывает его же', async () => {
    await mount();
    const block = await progress();
    expect(block).toHaveTextContent('План 2–3 этажей');
    await userEvent.click(within(block).getByRole('button', { name: 'Проверить следующий лист' }));
    await vi.waitFor(() =>
      expect(mocks.push).toHaveBeenCalledWith('/projects/p1/workspace?revision=r1&page=2&tab=cad'),
    );
  });

  it('этажи цветом состояния, подпись открывает листы группы', async () => {
    await mount();
    await progress();
    const column = screen.getByTestId('floor-column');
    expect(
      [...column.querySelectorAll('[data-floor]')].map((node) => node.getAttribute('data-state')),
    ).toEqual(['done', 'review', 'review']);
    await userEvent.click(screen.getByRole('button', { name: /2, 3 этажи/ }));
    const dialog = await screen.findByRole('dialog', { name: '2, 3 этажи' });
    // Типовой лист стоит на двух этажах, а в списке один.
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(1);
    await userEvent.click(within(dialog).getByRole('button', { name: /План 2–3 этажей/ }));
    await vi.waitFor(() => expect(mocks.push).toHaveBeenCalled());
  });

  it('снимок модели открывает «Здание»', async () => {
    vi.mocked(client.readCadBuildingSnapshot).mockResolvedValue(
      (await ok(new Blob(['x'], { type: 'image/webp' }))) as never,
    );
    URL.createObjectURL = vi.fn(() => 'blob:model');
    URL.revokeObjectURL = vi.fn();
    await mount();
    const link = await screen.findByRole('link', { name: 'Открыть модель здания' });
    expect(link).toHaveAttribute('href', '/projects/p1/building3d');
    expect(within(link).getByRole('img', { name: 'Модель здания' })).toHaveAttribute(
      'src',
      'blob:model',
    );
  });

  it('снимка нет - так и сказано, ссылка на «Здание» остаётся', async () => {
    await mount();
    expect(await screen.findByText('Нет снимка модели')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Открыть здание' })).toHaveAttribute(
      'href',
      '/projects/p1/building3d',
    );
  });

  it('снимок не пришёл - это не «модель не построена», запрос можно повторить', async () => {
    vi.mocked(client.readCadBuildingSnapshot).mockRejectedValueOnce(new Error('сеть'));
    await mount();
    expect(await screen.findByText('Картинка не загрузилась')).toBeInTheDocument();
    expect(screen.queryByText('Нет снимка модели')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(await screen.findByText('Нет снимка модели')).toBeInTheDocument();
  });

  it('проверять нечего, есть ошибки - кнопка показывает их список', async () => {
    answer(only('failed', 'idle'));
    await mount();
    await userEvent.click(await screen.findByRole('button', { name: 'Посмотреть ошибки' }));
    const dialog = await screen.findByRole('dialog', { name: 'Листы с ошибкой' });
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(1);
  });

  it('остались непосчитанные - кнопка открывает обработку их документа, а не запускает расчёт', async () => {
    answer(only('idle', 'done'));
    await mount();
    await userEvent.click(await screen.findByRole('button', { name: 'Посчитать листы' }));
    expect(mocks.replace).toHaveBeenCalledWith('/projects/p1?doc=d1', { scroll: false });
  });

  it('всё принято - ведёт к объёмам', async () => {
    answer(only('done'));
    await mount();
    expect(await screen.findByRole('link', { name: 'Открыть объёмы' })).toHaveAttribute(
      'href',
      '/projects/p1/vor',
    );
  });

  it('новый проект: одна главная кнопка - загрузить файлы', async () => {
    vi.mocked(client.listProjectDocuments).mockReturnValue(ok({ items: [], total: 0 }));
    answer(testFloors([]));
    await mount();
    await userEvent.click(await screen.findByRole('button', { name: 'Загрузить файлы' }));
    expect(screen.getByRole('dialog', { name: 'Загрузка файлов' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Объёмы сейчас' })).toBeNull();
  });

  it('листы ещё не пришли - место под ход проверки занято', async () => {
    vi.mocked(client.readCadFloorStates).mockReturnValue(new Promise(() => undefined) as never);
    await mount();
    expect(screen.getByRole('status', { name: /ход проверки листов/ })).toBeInTheDocument();
  });

  it('листы не пришли - причина и повтор, документы на месте', async () => {
    vi.mocked(client.readCadFloorStates).mockRejectedValueOnce(new Error('сеть'));
    const queryClient = await mount();
    expect(await screen.findByText('Не удалось загрузить листы')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: /АР1/ })).toBeInTheDocument();
    // Повтор запроса раз в минуту: заготовка вместо ошибки не мигает.
    vi.mocked(client.readCadFloorStates).mockReturnValue(new Promise(() => undefined) as never);
    await act(async () => {
      void queryClient.refetchQueries({ queryKey: projectFloorsKey('p1') });
    });
    expect(screen.queryByRole('status', { name: /ход проверки листов/ })).toBeNull();
  });

  it('строка документа открывает его обработку поверх дома', async () => {
    await mount();
    await userEvent.click(await screen.findByRole('button', { name: /АР1/ }));
    expect(mocks.replace).toHaveBeenCalledWith('/projects/p1?doc=d1', { scroll: false });
  });

  it('открытая обработка: главная кнопка страницы не синяя, закрытие убирает её из адреса', async () => {
    mocks.query = 'doc=d1';
    await mount();
    expect(await screen.findByRole('region', { name: 'Обработка d1' })).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Проверить следующий лист' })).not.toHaveClass(
      'bg-accent',
    );
    await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }));
    expect(mocks.replace).toHaveBeenCalledWith('/projects/p1', { scroll: false });
  });

  it('узкий экран: обработка документа - под его строкой', async () => {
    mocks.query = 'doc=d1';
    mocks.compact = true;
    await mount();
    const documents = await screen.findByRole('region', { name: 'Документы' });
    expect(
      await within(documents).findByRole('region', { name: 'Обработка d1' }),
    ).toBeInTheDocument();
  });

  it('«Обработка» проекта: очередь, база и все документы', async () => {
    mocks.query = 'panel=processing';
    await mount();
    const panel = await screen.findByRole('region', { name: 'Обработка' });
    expect(within(panel).getByRole('region', { name: 'Очередь расчёта' })).toBeInTheDocument();
    expect(within(panel).getByRole('complementary', { name: 'База' })).toBeInTheDocument();
    expect(within(panel).getByRole('button', { name: /^Прочие/ })).toBeInTheDocument();
    expect(await within(panel).findByRole('link', { name: 'Открыть АР1.pdf' })).toHaveAttribute(
      'href',
      '/projects/p1/workspace?revision=r1',
    );
  });

  it('этапы: проверка листов, проверка IFC и выгрузка - разные пункты', async () => {
    vi.mocked(queries.useFeatures).mockReturnValue({ 'cad.export': true, 'cad.ifc_export': true });
    await mount();
    await progress();
    const steps = within(screen.getByRole('group', { name: 'Этапы проекта' }));
    expect(steps.getByRole('button', { name: /Проверка листов/ })).toBeEnabled();
    expect(steps.getByRole('link', { name: 'Проверка IFC' })).toHaveAttribute(
      'href',
      '/projects/p1/building3d?check=1',
    );
    expect(steps.getByRole('link', { name: 'Получить IFC' })).toHaveAttribute(
      'href',
      '/projects/p1/building3d?download=ifc',
    );
  });

  it('разделы на месте, этажи - в «Ещё»', async () => {
    await mount();
    expect(screen.getByRole('navigation', { name: 'Разделы проекта' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ещё' }));
    expect(screen.getByRole('menuitem', { name: 'Этажи и корпуса' })).toHaveAttribute(
      'href',
      '/projects/p1/frame',
    );
  });

  it('CAD выключен - ни дома, ни объёмов, ни их запросов; листы открываются', async () => {
    vi.mocked(queries.useFeatures).mockReturnValue({});
    await mount();
    expect(await screen.findByRole('link', { name: 'Открыть листы' })).toHaveAttribute(
      'href',
      '/projects/p1/workspace?revision=r1',
    );
    expect(screen.queryByTestId('floor-column')).toBeNull();
    expect(client.readCadBuildingSnapshot).not.toHaveBeenCalled();
    expect(screen.queryByRole('region', { name: 'Объёмы сейчас' })).toBeNull();
    expect(client.readCadFloorStates).not.toHaveBeenCalled();
    expect(client.readCadQueue).not.toHaveBeenCalled();
    expect(client.readCadScaleNeeded).not.toHaveBeenCalled();
  });
});
