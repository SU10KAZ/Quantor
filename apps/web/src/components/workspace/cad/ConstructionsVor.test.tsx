import type * as ApiClient from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { coverage, coverageGroup, LINKED_ITEM, vorDocument, vorItem } from '@/lib/cad/vor-fixtures';

const mocks = vi.hoisted(() => ({
  suggest: vi.fn(),
  items: vi.fn(),
  put: vi.fn(),
  docs: vi.fn(),
  links: vi.fn(),
  coverage: vi.fn(),
  importRevision: vi.fn(),
  remove: vi.fn(),
  projectDocs: vi.fn(),
  projectRevisions: vi.fn(),
  push: vi.fn(),
}));
const session = vi.hoisted(() => ({ canUpload: true }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiClient>()),
  suggestCadVorItems: mocks.suggest,
  listCadVorItems: mocks.items,
  putCadVorLinks: mocks.put,
  listCadVorDocuments: mocks.docs,
  listCadVorLinks: mocks.links,
  readCadVorCoverage: mocks.coverage,
  importCadVorFromRevision: mocks.importRevision,
  deleteCadVorDocument: mocks.remove,
  listProjectDocuments: mocks.projectDocs,
  listProjectRevisions: mocks.projectRevisions,
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => session.canUpload }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: mocks.push }) }));

import { ConstructionsVor } from './ConstructionsVor';
import type { IWorkspaceCadVor } from './types';

const vorProps = (patch: Partial<IWorkspaceCadVor> = {}): IWorkspaceCadVor => ({
  projectId: 'p1',
  document: vorDocument(),
  documents: [vorDocument()],
  coverage: coverage(),
  loading: false,
  deleting: false,
  error: null,
  onDelete: vi.fn(),
  showNotInVor: true,
  onShowNotInVorChange: vi.fn(),
  ...patch,
});

const mount = (ui: ReactNode) => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(ui, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
};

const SUGGESTED = vorItem({
  id: 's1',
  code: '3.4',
  name: 'Перегородки 100 мм',
  quantity: 10,
  unit: 'м2',
});
const FOUND = vorItem({ id: 'f1', name: 'Кладка перегородок из блоков', quantity: null });

beforeEach(() => {
  session.canUpload = true;
  for (const mock of Object.values(mocks)) mock.mockReset();
  mocks.suggest.mockResolvedValue({
    data: [{ item: SUGGESTED, score: 5, reasons: ['thickness', 'kind'] }],
  });
  mocks.items.mockResolvedValue({ data: { total: 1, items: [FOUND] } });
  mocks.put.mockResolvedValue({ data: [] });
  mocks.docs.mockResolvedValue({ data: [] });
  mocks.links.mockResolvedValue({ data: [] });
  mocks.coverage.mockResolvedValue({ data: coverage() });
  mocks.importRevision.mockResolvedValue({ data: vorDocument({ id: 'd2', rows_count: 7 }) });
  mocks.remove.mockResolvedValue({ data: undefined });
  mocks.projectDocs.mockResolvedValue({
    data: { items: [{ id: 'doc2', display_name: 'ВОР 2.xlsx' }], total: 1 },
  });
  mocks.projectRevisions.mockResolvedValue({
    data: [{ id: 'rev2', document_id: 'doc2', source_filename: 'ВОР 2.xlsx', source_sha256: 'y' }],
  });
});

describe('блок «ВОР Заказчика»', () => {
  it('нет ВОР: пояснение и «Загрузить ВОР», удалять нечего', () => {
    mount(<ConstructionsVor vor={vorProps({ document: null, documents: [], coverage: null })} />);
    expect(screen.getByText('ВОР — только для сверки, на расчёт не влияет.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Загрузить ВОР' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Удалить' })).toBeNull();
    expect(screen.queryByTestId('vor-group')).toBeNull();
  });

  it('без права загрузки документов кнопок нет, сверка видна', () => {
    session.canUpload = false;
    mount(<ConstructionsVor vor={vorProps()} />);
    expect(screen.queryByRole('button', { name: /Заменить|Удалить/ })).toBeNull();
    expect(screen.getAllByTestId('vor-group').length).toBeGreaterThan(0);
  });

  it('документы ВОР не прочитаны: загрузки нет, она могла бы лечь рядом с прежним', () => {
    mount(<ConstructionsVor vor={vorProps({ document: null, documents: null, coverage: null })} />);
    expect(screen.queryByRole('button', { name: /ВОР/ })).toBeNull();
  });

  it('есть ВОР: имя файла, строк, дата и «Удалить» с подтверждением', () => {
    const p = vorProps();
    mount(<ConstructionsVor vor={p} />);
    expect(screen.getByText('ВОР.xlsx')).toBeInTheDocument();
    expect(screen.getByText(/строк: 42/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Удалить' }));
    expect(p.onDelete).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Удалить' }));
    expect(p.onDelete).toHaveBeenCalledTimes(1);
  });

  it('группы: «в ВОР» со строкой и количеством справочно, «не в ВОР» заметно; разницы нет', () => {
    mount(<ConstructionsVor vor={vorProps()} />);
    const [linked, missing] = screen.getAllByTestId('vor-group');
    expect(linked).toHaveAttribute('data-status', 'linked');
    expect(linked).toHaveTextContent('в ВОР');
    expect(linked).toHaveTextContent('2.1 — Кладка газобетон 100 мм');
    expect(linked).toHaveTextContent('55 м3 (по ВОР, на весь объект)');
    expect(missing).toHaveAttribute('data-status', 'not_in_vor');
    expect(within(missing as HTMLElement).getByText('не в ВОР')).toHaveClass('text-danger');
    expect(
      within(missing as HTMLElement).getByRole('button', { name: 'Сопоставить' }),
    ).toBeInTheDocument();
    // Количества CAD и ВОР не сравниваются: ни разницы, ни расхождения, ни процентов.
    expect(screen.queryByText(/разниц|расхожд|отклонени|%/i)).toBeNull();
  });

  it('толщины: которых нет в ВОР и толщины в ВОР', () => {
    mount(
      <ConstructionsVor
        vor={vorProps({
          coverage: coverage({ thickness_not_in_vor: ['masonry|80|', 'masonry|150|'] }),
        })}
      />,
    );
    expect(screen.getByText('Толщины, которых нет в ВОР: 80, 150 мм')).toBeInTheDocument();
    expect(screen.getByText('Толщины в ВОР: 120, 200 мм')).toBeInTheDocument();
  });

  it('переключатель «Не в ВОР» меняет подсветку', () => {
    const p = vorProps();
    mount(<ConstructionsVor vor={p} />);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Не в ВОР' }));
    expect(p.onShowNotInVorChange).toHaveBeenCalledWith(false);
  });

  it('замена идёт через окно: сначала число связей, прежние удаляются все, итог и переход', async () => {
    let readLinks: (value: unknown) => void = () => undefined;
    mocks.links.mockReturnValue(new Promise((resolve) => (readLinks = resolve)));
    mount(
      <ConstructionsVor
        vor={vorProps({ documents: [vorDocument(), vorDocument({ id: 'd0' })] })}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Заменить ВОР' }));
    const dialog = await screen.findByRole('dialog', { name: 'Заменить ВОР Заказчика' });
    fireEvent.click(await within(dialog).findByRole('radio', { name: 'ВОР 2.xlsx' }));
    const replace = within(dialog).getByRole('button', { name: 'Заменить' });
    expect(replace).toBeDisabled();
    readLinks({
      data: [{ id: 'l1', group_key: 'masonry|120|', item: LINKED_ITEM, created_at: '' }],
    });
    expect(await within(dialog).findByText(/Связей с ним: 1/)).toBeInTheDocument();
    expect(mocks.importRevision).not.toHaveBeenCalled();

    fireEvent.click(replace);
    expect(await within(dialog).findByText('ВОР.xlsx: прочитано строк 7')).toBeInTheDocument();
    expect(mocks.importRevision).toHaveBeenCalledWith(
      expect.objectContaining({ body: { revision_id: 'rev2' } }),
    );
    expect(mocks.remove.mock.calls.map(([call]) => call.path.document_id)).toEqual(['d1', 'd0']);

    fireEvent.click(within(dialog).getByRole('button', { name: 'Связь с ВОР' }));
    expect(mocks.push).toHaveBeenCalledWith('/projects/p1/vor?view=vor');
  });

  it('первая загрузка: итог остаётся на экране, когда блок уже показывает новый ВОР', async () => {
    const { rerender } = mount(
      <ConstructionsVor vor={vorProps({ document: null, documents: [], coverage: null })} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Загрузить ВОР' }));
    fireEvent.click(await screen.findByRole('radio', { name: 'ВОР 2.xlsx' }));
    fireEvent.click(screen.getByRole('button', { name: 'Загрузить' }));
    expect(await screen.findByText(/прочитано строк 7/)).toBeInTheDocument();
    rerender(<ConstructionsVor vor={vorProps()} />);
    expect(screen.getByText(/прочитано строк 7/)).toBeInTheDocument();
  });

  it('отказ чтения или удаления показывается', () => {
    mount(<ConstructionsVor vor={vorProps({ error: 'Хранилище недоступно' })} />);
    expect(screen.getByRole('alert')).toHaveTextContent('Хранилище недоступно');
  });
});

describe('диалог сопоставления', () => {
  const open = () => {
    mount(<ConstructionsVor vor={vorProps()} />);
    const [, missing] = screen.getAllByTestId('vor-group');
    fireEvent.click(within(missing as HTMLElement).getByRole('button', { name: 'Сопоставить' }));
  };

  it('подсказки с причинами; выбор подсказки и найденной строки - PUT с group_key и id', async () => {
    open();
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText('3.4 — Перегородки 100 мм')).toBeInTheDocument();
    expect(within(dialog).getByText(/совпала толщина, совпал вид/)).toBeInTheDocument();
    expect(mocks.suggest).toHaveBeenCalledWith(
      expect.objectContaining({ query: { group_key: 'masonry|100|', document_id: 'd1' } }),
    );

    fireEvent.click(within(dialog).getByRole('checkbox', { name: /Перегородки 100 мм/ }));
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: /Кладка перегородок/ }));
    expect(within(dialog).getByText('Выбрано строк: 2')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Сохранить' }));

    await waitFor(() =>
      expect(mocks.put).toHaveBeenCalledWith({
        throwOnError: true,
        path: { project_id: 'p1', group_key: 'masonry|100|' },
        body: { vor_item_ids: ['s1', 'f1'] },
      }),
    );
  });

  it('поиск по наименованию и фильтр по толщине уходят в запрос строк', async () => {
    open();
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Поиск по наименованию'), {
      target: { value: 'перегородки' },
    });
    fireEvent.change(within(dialog).getByLabelText('Толщина, мм'), { target: { value: '100' } });
    await waitFor(() =>
      expect(mocks.items).toHaveBeenLastCalledWith(
        expect.objectContaining({
          path: { project_id: 'p1', document_id: 'd1' },
          query: expect.objectContaining({ q: 'перегородки', thickness: 100 }),
        }),
      ),
    );
  });

  it('«Отвязать всё»: PUT с пустым набором', async () => {
    mount(<ConstructionsVor vor={vorProps()} />);
    const [linked] = screen.getAllByTestId('vor-group');
    fireEvent.click(within(linked as HTMLElement).getByRole('button', { name: 'Сопоставить' }));
    const dialog = await screen.findByRole('dialog');
    // Прежняя связь группы выбрана заранее.
    expect(within(dialog).getByText('Выбрано строк: 1')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Отвязать всё' }));
    await waitFor(() =>
      expect(mocks.put).toHaveBeenCalledWith({
        throwOnError: true,
        path: { project_id: 'p1', group_key: 'masonry|120|' },
        body: { vor_item_ids: [] },
      }),
    );
  });
});

describe('группа с несколькими строками', () => {
  it('каждая строка показана с кодом и количеством справочно', () => {
    const second = vorItem({ id: 'i2', name: 'Кладка 2', quantity: 7, unit: 'м3' });
    mount(
      <ConstructionsVor
        vor={vorProps({
          coverage: coverage({
            groups: [coverageGroup({ status: 'linked', items: [LINKED_ITEM, second] })],
          }),
        })}
      />,
    );
    expect(screen.getAllByText(/по ВОР, на весь объект/)).toHaveLength(2);
  });
});
