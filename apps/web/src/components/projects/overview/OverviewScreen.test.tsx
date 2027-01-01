import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { firstRunKey, projectFloorsKey } from '@/lib/overview/queries';
import { testFirstRun, testRunDocument } from '@/lib/overview/test-first-run';
import { testFloors, testSheet } from '@/lib/overview/test-floors';
import type * as queries from '@/lib/queries';

import { OverviewScreen } from './OverviewScreen';

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  cad: true,
  ifc: false,
  canUpload: true,
  /** Что рисовала сводка: заготовки или сами данные. */
  overview: [] as string[],
}));

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: mocks.push }) }));
vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  createCadMonolithJob: vi.fn(),
  listCadMonolithVolumes: vi.fn(),
  listProjectDocuments: vi.fn(),
  listProjectRevisions: vi.fn(),
  listRevisionSheets: vi.fn(),
  readCadFirstRun: vi.fn(),
  readCadFloorStates: vi.fn(),
  readCadQueue: vi.fn(),
  startSheetPassportExtract: vi.fn(),
}));
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof queries>()),
  useFeatures: () => ({ 'cad.export': mocks.cad, 'cad.ifc_export': mocks.ifc }),
  useMeta: () => ({ isPending: false, failureCount: 0 }),
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => mocks.canUpload }));
vi.mock('./ProjectOverview', () => ({
  ProjectOverview: ({ undecided }: { readonly undecided: boolean }) => {
    const name = undecided ? 'Заготовки' : 'Сводка';
    mocks.overview.push(name);
    return <main aria-label={name} />;
  },
}));
vi.mock('../DocumentPipelinePanel', () => ({
  DocumentPipelinePanel: ({ document }: { readonly document: { readonly id: string } }) => (
    <section aria-label={`Обработка ${document.id}`} />
  ),
}));
vi.mock('../UploadFilesDialog', () => ({ UploadFilesDialog: () => null }));

const ok = (data: unknown) => Promise.resolve({ data }) as never;

const project = (document_count: number): client.ProjectSummary =>
  ({ id: 'p1', name: 'Школа', document_count, last_job: null }) as client.ProjectSummary;

const show = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const screenOf = (value?: client.ProjectSummary) => (
    <QueryClientProvider client={queryClient}>
      <OverviewScreen projectId="p1" project={value} />
    </QueryClientProvider>
  );
  const view = render(screenOf());
  return { queryClient, update: (value: client.ProjectSummary) => view.rerender(screenOf(value)) };
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.cad = true;
  mocks.ifc = false;
  mocks.canUpload = true;
  mocks.overview = [];
  vi.mocked(client.listProjectDocuments).mockReturnValue(
    ok({
      items: [{ id: 'd1', display_name: 'АР1.pdf', document_kind: 'pdf', include_in_calc: true }],
      total: 1,
    }),
  );
  vi.mocked(client.listCadMonolithVolumes).mockReturnValue(ok([]));
  vi.mocked(client.listProjectRevisions).mockReturnValue(ok([]));
  vi.mocked(client.listRevisionSheets).mockReturnValue(ok({ items: [], total: 0 }));
  vi.mocked(client.readCadQueue).mockReturnValue(ok({ items: [] }));
  vi.mocked(client.readCadFloorStates).mockReturnValue(ok({ ...testFloors([]), sheets_done: 0 }));
  vi.mocked(client.startSheetPassportExtract).mockReturnValue(ok({ id: 'j1' }));
});

describe('развилка «Обзора»', () => {
  it('есть принятые листы - сводка, ход первого расчёта не запрашивается', async () => {
    vi.mocked(client.readCadFloorStates).mockReturnValue(ok({ ...testFloors([]), sheets_done: 4 }));
    show();
    expect(await screen.findByRole('main', { name: 'Сводка' })).toBeInTheDocument();
    expect(client.readCadFirstRun).not.toHaveBeenCalled();
  });

  it('расчёт листов закрыт флагом - сводка', () => {
    mocks.cad = false;
    show();
    expect(screen.getByRole('main', { name: 'Сводка' })).toBeInTheDocument();
    expect(client.readCadFirstRun).not.toHaveBeenCalled();
    expect(client.listCadMonolithVolumes).not.toHaveBeenCalled();
  });

  it('ход расчёта не пришёл - сводка, а не пустой экран', async () => {
    vi.mocked(client.readCadFirstRun).mockRejectedValue(new Error('404'));
    show();
    await waitFor(() => expect(client.readCadFirstRun).toHaveBeenCalled());
    expect(await screen.findByRole('main', { name: 'Сводка' })).toBeInTheDocument();
  });

  it('из первого запуска можно уйти в обычный обзор', async () => {
    vi.mocked(client.readCadFirstRun).mockReturnValue(ok(testFirstRun([testRunDocument()])));
    show();
    await userEvent.click(await screen.findByRole('button', { name: 'Обычный обзор проекта' }));
    expect(screen.getByRole('main', { name: 'Сводка' })).toBeInTheDocument();
  });
});

describe('переходы', () => {
  const working = testFirstRun([testRunDocument({ state: 'running', plans_running: 1 })], {
    plans_total: 2,
    plans_built: 1,
    plans_review: 1,
    plans_running: 1,
  });
  const finished = testFirstRun([testRunDocument({ state: 'review', plans_review: 2 })], {
    plans_total: 2,
    plans_built: 2,
    plans_review: 2,
    step: 'review',
  });

  it('перед первым запуском - только заготовки, сводка не мелькает', async () => {
    vi.mocked(client.readCadFirstRun).mockReturnValue(ok(working));
    show();
    expect(await screen.findByRole('heading', { name: 'Считаем листы' })).toBeInTheDocument();
    expect(new Set(mocks.overview)).toEqual(new Set(['Заготовки']));
  });

  it('этажи не загрузились - сводка сразу, без ожидания повторов', async () => {
    vi.mocked(client.readCadFloorStates).mockRejectedValue(new Error('500'));
    show();
    expect(await screen.findByRole('main', { name: 'Сводка' })).toBeInTheDocument();
  });

  it('последний лист досчитался - сводка сама сменяет первый запуск', async () => {
    vi.mocked(client.readCadFirstRun).mockReturnValue(ok(working));
    const { queryClient } = show();
    await screen.findByRole('heading', { name: 'Считаем листы' });
    mocks.overview = [];
    act(() => {
      queryClient.setQueryData(firstRunKey('p1'), finished);
    });
    expect(await screen.findByRole('main', { name: 'Сводка' })).toBeInTheDocument();
    expect(mocks.overview).not.toContain('Заготовки');
  });

  it('принят первый лист - сводка', async () => {
    vi.mocked(client.readCadFirstRun).mockReturnValue(ok(working));
    const { queryClient } = show();
    await screen.findByRole('heading', { name: 'Считаем листы' });
    act(() => {
      queryClient.setQueryData(projectFloorsKey('p1'), { ...testFloors([]), sheets_done: 1 });
    });
    expect(await screen.findByRole('main', { name: 'Сводка' })).toBeInTheDocument();
  });

  it('в пустой проект загрузили файл - первый запуск появляется без перезагрузки', async () => {
    vi.mocked(client.readCadFirstRun).mockReturnValue(ok(testFirstRun([])));
    const { update } = show();
    update(project(0));
    expect(await screen.findByRole('main', { name: 'Сводка' })).toBeInTheDocument();
    expect(client.readCadFirstRun).toHaveBeenCalledTimes(1);

    vi.mocked(client.readCadFirstRun).mockReturnValue(
      ok(testFirstRun([testRunDocument({ state: 'reading' })], { step: 'files' })),
    );
    update(project(1));
    expect(await screen.findByRole('heading', { name: 'Читаем файлы' })).toBeInTheDocument();
  });
});

describe('первый запуск', () => {
  it('есть новый том КР: главная кнопка одна - запуск модели, расчёт АР остаётся рядом', async () => {
    vi.mocked(client.readCadFirstRun).mockReturnValue(ok(testFirstRun([testRunDocument()])));
    vi.mocked(client.listCadMonolithVolumes).mockReturnValue(
      ok([
        {
          revision_id: 'kr1',
          filename: 'КР1.pdf',
          source_sha256: 'sha',
          suggested: true,
          can_start: true,
          status: null,
          published_job_id: null,
          sheet_count: 0,
        },
      ]),
    );
    show();
    expect(await screen.findByRole('button', { name: 'Запустить работу' })).toHaveClass(
      'bg-accent',
    );
    expect(screen.getByRole('button', { name: 'Посчитать листы' })).not.toHaveClass('bg-accent');
    expect(screen.getByRole('region', { name: 'Документы' })).toBeInTheDocument();
  });

  it('расчёт не запущен: не «считаем», а одна кнопка, которая открывает запуск документа', async () => {
    vi.mocked(client.readCadFirstRun).mockReturnValue(
      ok(testFirstRun([testRunDocument({ plans_total: 5, plans_idle: 5 })], { plans_total: 5 })),
    );
    show();
    expect(await screen.findByRole('heading', { name: 'Планы найдены' })).toBeInTheDocument();
    expect(screen.queryByText('Считаем листы')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Посчитать листы' }));
    expect(await screen.findByRole('region', { name: 'Обработка d1' })).toBeInTheDocument();
  });

  it('планы не искали - кнопка запускает поиск и перечитывает ход', async () => {
    vi.mocked(client.readCadFirstRun).mockReturnValue(
      ok(testFirstRun([testRunDocument({ state: 'plans_unknown' })], { step: 'plans' })),
    );
    show();
    await userEvent.click(await screen.findByRole('button', { name: 'Найти планы' }));
    expect(client.startSheetPassportExtract).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(client.readCadFirstRun).toHaveBeenCalledTimes(2));
  });

  it('первые листы готовы - ведёт на следующий лист проверки', async () => {
    vi.mocked(client.readCadFloorStates).mockReturnValue(
      ok({ ...testFloors([]), sheets_done: 0, next_review: testSheet(3, 'review') }),
    );
    vi.mocked(client.readCadFirstRun).mockReturnValue(
      ok(
        testFirstRun([testRunDocument({ state: 'running', state_label: 'Считается, 1 из 3' })], {
          plans_built: 1,
          plans_review: 1,
          plans_running: 2,
        }),
      ),
    );
    show();
    expect(await screen.findByRole('heading', { name: 'Считаем листы' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Проверить готовые листы' }));
    await waitFor(() => expect(mocks.push).toHaveBeenCalledTimes(1));
  });

  it('нужен масштаб - ссылка на сам лист', async () => {
    const scale_sheet = {
      document_id: 'd1',
      document_title: 'АР1.pdf',
      revision_id: 'r1',
      page_index: 6,
      page_label: '7',
      sheet_position: 7,
      reason: 'auto_scale_unconfirmed',
      convert_job_id: 'j1',
      view: null,
    } as const;
    vi.mocked(client.readCadFirstRun).mockReturnValue(
      ok(
        testFirstRun([
          testRunDocument({ state: 'needs_scale', state_label: 'Нужен масштаб', scale_sheet }),
        ]),
      ),
    );
    show();
    const list = await screen.findByRole('region', { name: 'Документы' });
    const link = within(list).getByRole('link', { name: 'Указать масштаб: АР1.pdf' });
    expect(link.getAttribute('href')).toContain('r1');
  });

  it.each([true, false])('флаг IFC %s - проверка и выгрузка по нему', async (enabled) => {
    mocks.ifc = enabled;
    vi.mocked(client.readCadFirstRun).mockReturnValue(ok(testFirstRun([testRunDocument()])));
    show();
    await screen.findByRole('button', { name: 'Обычный обзор проекта' });
    const links = screen
      .queryAllByRole('link', { name: /IFC/ })
      .map((link) => [link.textContent, link.getAttribute('href')]);
    expect(links).toEqual(
      enabled
        ? [
            ['Проверка IFC', '/projects/p1/building3d?check=1'],
            ['Получить IFC', '/projects/p1/building3d?download=ifc'],
          ]
        : [],
    );
  });

  it('без права запуска кнопок запуска нет, причина - словами', async () => {
    mocks.canUpload = false;
    vi.mocked(client.readCadFirstRun).mockReturnValue(ok(testFirstRun([testRunDocument()])));
    show();
    expect(await screen.findByText(/Запустить расчёт может участник/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Посчитать/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Добавить файлы/ })).toBeNull();
  });
});
