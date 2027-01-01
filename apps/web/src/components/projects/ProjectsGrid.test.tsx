import * as client from '@quantor/api-client';
import type { ProjectSummary } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { COUNTS_BATCH, withBatchFor } from '@/lib/overview/queries';
import * as queries from '@/lib/queries';

import { ProjectsGrid } from './ProjectsGrid';

const mocks = vi.hoisted(() => ({ meta: { isPending: false } }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readCadBuildingSnapshot: vi.fn(),
  readCadProjectCounts: vi.fn(),
}));
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof queries>()),
  useFeatures: vi.fn(),
  useMeta: () => mocks.meta,
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;

const project = (overrides: Partial<ProjectSummary> = {}): ProjectSummary => ({
  id: 'p1',
  name: 'ЖК «Северный», корпус 3 — АР',
  status: 'active',
  source: 'manual',
  external_ref: null,
  created_at: '2026-09-01T10:00:00Z',
  updated_at: '2026-09-04T08:42:00Z',
  document_count: 3,
  sheet_count: 77,
  last_job: null,
  ...overrides,
});

const job = (patch: Partial<NonNullable<ProjectSummary['last_job']>>) => ({
  id: 'job-1',
  job_type: 'legacy_import' as const,
  status: 'succeeded' as const,
  progress: null,
  stage: null,
  error_code: null,
  finished_at: null,
  ...patch,
});

const counts = (id: string) => ({
  project_id: id,
  sheets_total: 50,
  sheets_done: 32,
  sheets_review: 10,
  sheets_failed: 2,
  sheets_running: 0,
  sheets_idle: 6,
});

const mount = async (projects: readonly ProjectSummary[], rows = false) => {
  await act(async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ProjectsGrid projects={projects} rows={rows} />
      </QueryClientProvider>,
    );
  });
};

const card = () => screen.getByRole('link', { name: /Северный/ });

beforeEach(() => {
  vi.resetAllMocks();
  mocks.meta = { isPending: false };
  vi.mocked(queries.useFeatures).mockReturnValue({ 'cad.export': true });
  vi.mocked(client.readCadProjectCounts).mockImplementation(({ query }) =>
    ok(query.project_id.map(counts)),
  );
  vi.mocked(client.readCadBuildingSnapshot).mockResolvedValue({
    data: new Blob(['x'], { type: 'image/webp' }),
  } as never);
  URL.createObjectURL = vi.fn(() => 'blob:model');
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => vi.unstubAllGlobals());

describe('список проектов', () => {
  it('карточка: имя, документы, сколько принято, полоса и модель', async () => {
    await mount([project()]);
    expect(card()).toHaveAttribute('href', '/projects/p1');
    expect(await within(card()).findByText('Принято 32 из 50 листов')).toBeInTheDocument();
    expect(card()).toHaveTextContent('3 документа');
    expect(within(card()).getByRole('img', { name: /Проверить: 10/ })).toBeInTheDocument();
    expect(await within(card()).findByRole('img', { name: 'Модель здания' })).toHaveAttribute(
      'src',
      'blob:model',
    );
  });

  it('снимка нет - значок и подпись', async () => {
    vi.mocked(client.readCadBuildingSnapshot).mockRejectedValue({
      detail: { code: 'BUILDING_SNAPSHOT_NOT_FOUND' },
    });
    await mount([project()]);
    expect(await within(card()).findByText('Нет снимка модели')).toBeInTheDocument();
    expect(within(card()).queryByRole('img', { name: 'Модель здания' })).toBeNull();
  });

  it('снимок не пришёл - карточка не говорит, что модели нет', async () => {
    vi.mocked(client.readCadBuildingSnapshot).mockRejectedValue(new Error('сеть'));
    await mount([project()]);
    expect(await within(card()).findByText('Картинка не загрузилась')).toBeInTheDocument();
    expect(within(card()).queryByText('Нет снимка модели')).toBeNull();
  });

  it('CAD выключен - число листов без полосы и ни одного запроса расчёта', async () => {
    vi.mocked(queries.useFeatures).mockReturnValue({});
    await mount([project()]);
    expect(card()).toHaveTextContent('77 листов');
    expect(screen.queryByRole('link', { name: /3D-модель/ })).toBeNull();
    expect(within(card()).queryByRole('img')).toBeNull();
    expect(client.readCadProjectCounts).not.toHaveBeenCalled();
    expect(client.readCadBuildingSnapshot).not.toHaveBeenCalled();
  });

  it('счётчики не пришли - карточка остаётся с числом листов', async () => {
    vi.mocked(client.readCadProjectCounts).mockRejectedValue(new Error('сеть'));
    await mount([project()]);
    expect(await within(card()).findByText('77 листов')).toBeInTheDocument();
    expect(within(card()).queryByText('Нет снимка модели')).toBeNull();
    expect(client.readCadBuildingSnapshot).not.toHaveBeenCalled();
  });

  it('листов нет - так и сказано, запросов по проекту нет', async () => {
    vi.mocked(queries.useFeatures).mockReturnValue({ 'cad.export': true, 'cad.ifc_export': true });
    await mount([project({ sheet_count: 0 })]);
    expect(screen.queryByRole('link', { name: /3D-модель|IFC/ })).toBeNull();
    expect(card()).toHaveTextContent('Листов пока нет');
    expect(client.readCadProjectCounts).not.toHaveBeenCalled();
  });

  it('30 проектов: три запроса счётчиков по десять', async () => {
    await mount(Array.from({ length: 30 }, (_, at) => project({ id: `p${at}`, name: `№ ${at}` })));
    const calls = vi.mocked(client.readCadProjectCounts).mock.calls;
    expect(calls.map(([options]) => options.query.project_id.length)).toEqual([10, 10, 10]);
  });

  it('карточка за краем экрана ничего не запрашивает, пока до неё не докрутили', async () => {
    const seen: (() => void)[] = [];
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(report: (entries: readonly { isIntersecting: boolean }[]) => void) {
          seen.push(() => report([{ isIntersecting: true }]));
        }
        observe(): void {}
        disconnect(): void {}
      },
    );
    await mount([project(), project({ id: 'p2', name: 'Второй' })]);
    expect(client.readCadProjectCounts).not.toHaveBeenCalled();
    await act(async () => seen[0]?.());
    // Счётчики идут порцией, а снимок - только у показанной карточки.
    await vi.waitFor(() => expect(client.readCadBuildingSnapshot).toHaveBeenCalledTimes(1));
    expect(client.readCadProjectCounts).toHaveBeenCalledTimes(1);
    await act(async () => seen[1]?.());
    await vi.waitFor(() => expect(client.readCadBuildingSnapshot).toHaveBeenCalledTimes(2));
    expect(client.readCadProjectCounts).toHaveBeenCalledTimes(1);
  });

  it.each([
    [{ status: 'running', progress: 0.64 }, 'Импорт 64 %'],
    [{ status: 'failed', error_code: 'ARCHIVE_LIMIT_EXCEEDED' }, 'Ошибка импорта'],
  ] as const)('импорт виден прямо в списке: %o', async (patch, text) => {
    await mount([project({ last_job: job(patch) })]);
    expect(within(card()).getByText(text)).toBeInTheDocument();
  });

  it('после успешного импорта плашки нет: загружен - не значит готов', async () => {
    await mount([project({ last_job: job({}) })]);
    expect(screen.queryByText(/Готов/)).not.toBeInTheDocument();
  });

  it.each([true, false])(
    'модель открывается прямо из библиотеки без IFC, список %s',
    async (rows) => {
      await mount([project()], rows);
      const model = screen.getByRole('link', { name: '3D-модель здания' });
      expect(model).toHaveAttribute('href', '/projects/p1/building3d');
      expect(model).toHaveAttribute('aria-description', project().name);
      expect(card()).toHaveAttribute('href', '/projects/p1');
      expect(card()).not.toContainElement(model);
    },
  );

  it('IFC открыт флагом - на карточке проверка и выгрузка с разными адресами', async () => {
    vi.mocked(queries.useFeatures).mockReturnValue({ 'cad.export': true, 'cad.ifc_export': true });
    await mount([project()]);
    expect(screen.getByRole('link', { name: '3D-модель здания' })).toHaveAttribute(
      'href',
      '/projects/p1/building3d',
    );
    expect(screen.getByRole('link', { name: /^Проверка IFC · ЖК/ })).toHaveAttribute(
      'href',
      '/projects/p1/building3d?check=1',
    );
    expect(screen.getByRole('link', { name: /^Получить IFC · ЖК/ })).toHaveAttribute(
      'href',
      '/projects/p1/building3d?download=ifc',
    );
  });

  it('IFC закрыт флагом - ссылок IFC нет', async () => {
    await mount([project()]);
    expect(screen.queryByRole('link', { name: /IFC/ })).toBeNull();
  });

  it('архивный проект помечен', async () => {
    await mount([project({ status: 'archived' })]);
    expect(card()).toHaveTextContent('в архиве');
  });
});

describe('порции счётчиков', () => {
  const order = Array.from({ length: 25 }, (_, at) => `p${at}`);

  it('показанная карточка забирает и следующие за ней', () => {
    expect(withBatchFor([], 'p0', order)[0]).toEqual(order.slice(0, COUNTS_BATCH));
  });

  it('уже запрошенное не запрашивается снова ни прокруткой, ни сортировкой', () => {
    const first = withBatchFor([], 'p0', order);
    expect(withBatchFor(first, 'p9', order)).toBe(first);
    const second = withBatchFor(first, 'p24', [...order].reverse());
    expect(second[1]).toEqual(order.slice(15).reverse());
  });
});
