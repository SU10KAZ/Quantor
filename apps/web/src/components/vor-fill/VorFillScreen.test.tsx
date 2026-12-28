import * as client from '@quantor/api-client';
import type {
  VorFillItemRead,
  VorFillRead,
  VorObjectRead,
  VorObjectSourceRead,
} from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { vorDocument, vorItem } from '@/lib/cad/vor-fixtures';
import * as queries from '@/lib/queries';
import * as session from '@/lib/session';

import { VorFillScreen } from './VorFillScreen';

vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams('view=vor') }));

vi.mock('@/lib/session', async (importOriginal) => ({
  ...(await importOriginal<typeof session>()),
  useHasPermission: vi.fn(),
}));

vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof queries>()),
  useMeta: vi.fn(),
  useFeatures: vi.fn(),
  useProject: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readVorFill: vi.fn(),
  readVorAiMap: vi.fn(),
  readProjectVolumes: vi.fn(),
  readCadFloorStates: vi.fn(),
  listCadVorDocuments: vi.fn(),
  listCadVorLinks: vi.fn(),
  suggestCadVorItems: vi.fn(),
  listCadVorItems: vi.fn(),
  listRevisionSheets: vi.fn(),
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;

const source = (patch: Partial<VorObjectSourceRead> = {}): VorObjectSourceRead => ({
  label: 'План 1 · лист 1',
  revision_id: 'r1',
  job_id: 'j1',
  page_index: 0,
  view: 1,
  note: null,
  ...patch,
});

const fillItem = (patch: Partial<VorFillItemRead> & { id: string }): VorFillItemRead => {
  const { id, ...rest } = patch;
  return {
    item: vorItem({ id, name: `Позиция ${id}`, quantity: 10, unit: 'м3' }),
    status: 'match',
    customer_quantity: 10,
    unit: 'm3',
    quantor_quantity: 10,
    accepted_quantity: 10,
    review_quantity: 0,
    awaiting: false,
    incomplete: false,
    difference: 0,
    difference_percent: 0,
    group_keys: ['masonry|200|'],
    missing_group_keys: [],
    sources: [source()],
    ...rest,
  };
};

const object = (patch: Partial<VorObjectRead> = {}): VorObjectRead => ({
  group_key: 'door||900x2100',
  kind: 'door',
  title: 'Дверь 900 x 2100 мм',
  quantities: [{ unit: 'pcs', value: 12 }],
  incomplete: false,
  sources: [source()],
  ...patch,
});

const fill = (patch: Partial<VorFillRead> = {}): VorFillRead => ({
  document_id: 'd1',
  has_vor: true,
  items: [
    fillItem({ id: 'a' }),
    fillItem({
      id: 'b',
      status: 'differs',
      quantor_quantity: 14,
      accepted_quantity: 14,
      difference: 4,
      difference_percent: 40,
    }),
    fillItem({
      id: 'c',
      status: 'unit_mismatch',
      quantor_quantity: null,
      accepted_quantity: null,
      review_quantity: null,
      difference: null,
      difference_percent: null,
    }),
  ],
  unlinked: [object()],
  objects: [object()],
  unavailable: [{ kind: 'finish', reason: 'зон МОП в проекте нет' }],
  warnings: ['Типовых листов: 1. Количество одного этажа на число этажей не умножалось.'],
  skipped_sheets: [],
  ...patch,
});

const mount = () => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <VorFillScreen projectId="p1" />
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(queries.useMeta).mockReturnValue({ isSuccess: true } as never);
  vi.mocked(queries.useFeatures).mockReturnValue({ 'cad.export': true });
  vi.mocked(queries.useProject).mockReturnValue({ data: { name: 'Объект' } } as never);
  vi.mocked(session.useHasPermission).mockReturnValue(true);
  vi.mocked(client.readProjectVolumes).mockReturnValue(new Promise(() => undefined) as never);
  vi.mocked(client.readCadFloorStates).mockReturnValue(ok({ sheets_review: 0, next_review: null }));
  vi.mocked(client.listCadVorDocuments).mockReturnValue(ok([vorDocument()]));
  vi.mocked(client.readVorAiMap).mockReturnValue(
    ok({
      available: false,
      job_id: null,
      status: null,
      error_message: null,
      stale: false,
      model: null,
      prompt_version: null,
      suggestions: [],
      unmatched: [],
      limitations: [],
    }),
  );
  vi.mocked(client.listCadVorLinks).mockReturnValue(ok([]));
  vi.mocked(client.suggestCadVorItems).mockReturnValue(ok([]));
  vi.mocked(client.listCadVorItems).mockReturnValue(ok({ total: 0, items: [] }));
  vi.mocked(client.listRevisionSheets).mockReturnValue(ok({ items: [] }));
});

describe('связь с ВОР', () => {
  it('приёмка и полнота: разницы нет, непринятое рядом, статус словами', async () => {
    const rows = [
      fillItem({ id: 'a' }),
      fillItem({ id: 'b', incomplete: true }),
      fillItem({ id: 'c', accepted_quantity: 6, review_quantity: 4, awaiting: true }),
    ];
    vi.mocked(client.readVorFill).mockReturnValue(ok(fill({ items: rows })));
    mount();
    const table = await screen.findByRole('table');
    const partial = within(table).getByText('Позиция b').closest('tr');
    expect(partial).toHaveTextContent('неполно');
    expect(partial).toHaveTextContent('Часть величин Quantor не посчитана');
    const waiting = within(table).getByText('Позиция c').closest('tr');
    expect(waiting).toHaveTextContent('6 м³');
    expect(waiting).toHaveTextContent('ещё 4 м³ на проверке');
    expect(waiting).toHaveTextContent('ждёт приёмки');
    expect(within(table).getAllByText('Совпало')).toHaveLength(1);
  });

  it('ВОР нет: таблицы связей нет, объекты и пропущенные листы на месте', async () => {
    vi.mocked(client.listCadVorDocuments).mockReturnValue(ok([]));
    vi.mocked(client.readVorFill).mockReturnValue(
      ok(fill({ has_vor: false, document_id: null, items: [], skipped_sheets: ['Лист 9'] })),
    );
    mount();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Все объекты Quantor (1)' }));
    expect(screen.getByText('Дверь 900 x 2100 мм')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Связать с ВОР' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Пропущено листов: 1' }));
    expect(screen.getByText('Лист 9')).toBeInTheDocument();
  });

  it('сравнение не загрузилось - ошибка с повтором', async () => {
    vi.mocked(client.readVorFill).mockImplementation(
      () => Promise.reject({ detail: { code: 'STORAGE_UNAVAILABLE' } }) as never,
    );
    mount();
    expect(await screen.findByText('Сравнение не загрузилось')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Повторить' })).toBeEnabled();
  });

  it('показывает таблицу с количествами, разницей и статусами', async () => {
    vi.mocked(client.readVorFill).mockReturnValue(ok(fill()));
    mount();
    const table = await screen.findByRole('table');
    expect(within(table).getByText('Совпало')).toBeInTheDocument();
    expect(within(table).getByText('Расходится')).toHaveClass('text-warning');
    expect(within(table).getByText('Единицы не совпали')).toHaveClass('text-danger');
    expect(within(table).getByText('+4 (+40 %)')).toBeInTheDocument();
    expect(screen.getByText(/Типовых листов: 1/)).toBeInTheDocument();
    expect(screen.getByText(/Отделка МОП: зон МОП в проекте нет/)).toBeInTheDocument();
  });

  it('список «нет в ВОР» с количеством объекта', async () => {
    vi.mocked(client.readVorFill).mockReturnValue(ok(fill()));
    mount();
    const section = await screen.findByRole('region', { name: 'Нет в ВОР' });
    expect(within(section).getByText('Дверь 900 x 2100 мм')).toBeInTheDocument();
    expect(within(section).getByText(/12 шт/)).toBeInTheDocument();
  });

  it('флаг выключен: страницы нет, запросов нет', () => {
    vi.mocked(queries.useFeatures).mockReturnValue({ 'cad.export': false });
    mount();
    expect(screen.getByText('Страница не найдена')).toBeInTheDocument();
    expect(client.readVorFill).not.toHaveBeenCalled();
  });

  it('«Связать с ВОР» открывает выбор строк', async () => {
    vi.mocked(client.readVorFill).mockReturnValue(ok(fill()));
    mount();
    const user = userEvent.setup();
    const section = await screen.findByRole('region', { name: 'Нет в ВОР' });
    // Кнопка ждёт прочитанных связей.
    await user.click(await within(section).findByRole('button', { name: 'Связать с ВОР' }));
    expect(await screen.findByText('Связать со строками ВОР')).toBeInTheDocument();
    expect(client.suggestCadVorItems).toHaveBeenCalled();
  });

  it('лист позиции - ссылка на рабочую область с группой, которая на этом листе есть', async () => {
    const other = source({ label: 'План 2 · лист 3', page_index: 2 });
    const objects = [
      object({ group_key: 'masonry|200|', kind: 'construction', sources: [source()] }),
      object({ group_key: 'masonry|100|', kind: 'construction', sources: [source(), other] }),
    ];
    const rows = [
      fillItem({
        id: 'a',
        group_keys: ['masonry|200|', 'masonry|100|'],
        sources: [source(), other],
      }),
    ];
    vi.mocked(client.readVorFill).mockReturnValue(ok(fill({ items: rows, objects, unlinked: [] })));
    mount();
    const table = await screen.findByRole('table');
    const first = within(table).getByRole('link', { name: 'План 1 · лист 1' });
    expect(first).toHaveAttribute(
      'href',
      '/projects/p1/workspace?revision=r1&page=1&tab=cad&job=j1&view=1&side=constructions&group=masonry%7C200%7C',
    );
    const second = within(table).getByRole('link', { name: 'План 2 · лист 3' });
    expect(second.getAttribute('href')).toContain('page=3');
    expect(second.getAttribute('href')).toContain('group=masonry%7C100%7C');
  });

  it('позиция листа в ссылке берётся из списка листов ревизии', async () => {
    vi.mocked(client.listRevisionSheets).mockReturnValue(ok({ items: [{ page_index: 4 }] }));
    const rows = [fillItem({ id: 'a', sources: [source({ page_index: 4 })] })];
    vi.mocked(client.readVorFill).mockReturnValue(ok(fill({ items: rows, unlinked: [] })));
    mount();
    const table = await screen.findByRole('table');
    await waitFor(() =>
      expect(
        within(table).getByRole('link', { name: 'План 1 · лист 1' }).getAttribute('href'),
      ).toContain('page=1&'),
    );
  });
});
