import * as client from '@quantor/api-client';
import type { CadVorDocumentRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { vorDocument, vorItem } from '@/lib/cad/vor-fixtures';
import * as upload from '@/lib/upload';

import { VorLoadDialog } from './VorLoadDialog';

vi.mock('@/lib/upload', async (importOriginal) => ({
  ...(await importOriginal<typeof upload>()),
  uploadFile: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  importCadVorFromRevision: vi.fn(),
  deleteCadVorDocument: vi.fn(),
  listCadVorLinks: vi.fn(),
  listProjectDocuments: vi.fn(),
  listProjectRevisions: vi.fn(),
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;
const book = new File(['x'], 'ВОР новый.xlsx');
const onOpenLinks = vi.fn();
const onClose = vi.fn();

const mount = (current: readonly CadVorDocumentRead[] = []) =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        })
      }
    >
      <VorLoadDialog
        projectId="p1"
        open
        current={current}
        onClose={onClose}
        onOpenLinks={onOpenLinks}
      />
    </QueryClientProvider>,
  );

const drop = (file: File) =>
  fireEvent.drop(screen.getByTestId('vor-drop'), { dataTransfer: { files: [file] } });

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(client.listCadVorLinks).mockReturnValue(ok([]));
  vi.mocked(client.listProjectDocuments).mockReturnValue(ok({ items: [], total: 0 }));
  vi.mocked(client.listProjectRevisions).mockReturnValue(ok([]));
  vi.mocked(client.deleteCadVorDocument).mockReturnValue(ok(undefined));
  vi.mocked(client.importCadVorFromRevision).mockReturnValue(ok(vorDocument({ id: 'd2' })));
  vi.mocked(upload.uploadFile).mockResolvedValue({
    document: { id: 'doc', display_name: 'ВОР новый.xlsx', document_kind: 'xlsx' },
    revision: { id: 'rev', processing_status: 'uploaded', source_size: 1 },
    job: null,
    is_duplicate: false,
  });
});

describe('загрузка ВОР', () => {
  it('файл с диска: документ проекта, потом ВОР из его версии', async () => {
    const user = userEvent.setup();
    mount();
    const button = await screen.findByRole('button', { name: 'Загрузить' });
    expect(button).toBeDisabled();
    drop(book);
    await user.click(button);
    expect(await screen.findByText('ВОР.xlsx: прочитано строк 42')).toBeInTheDocument();
    expect(vi.mocked(upload.uploadFile).mock.calls[0]?.[0]).toMatchObject({
      projectId: 'p1',
      file: book,
    });
    expect(vi.mocked(client.importCadVorFromRevision).mock.calls[0]?.[0].body).toEqual({
      revision_id: 'rev',
    });
    expect(client.deleteCadVorDocument).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Связь с ВОР' }));
    expect(onOpenLinks).toHaveBeenCalledTimes(1);
  });

  it('не книга Excel - отказ словами, загружать нечего', async () => {
    mount();
    await screen.findByRole('dialog');
    drop(new File(['x'], 'ВОР.pdf'));
    expect(screen.getByRole('alert')).toHaveTextContent('«ВОР.pdf» не подходит');
    expect(screen.getByRole('button', { name: 'Загрузить' })).toBeDisabled();
  });

  it('книга больше предела сервера не отправляется', async () => {
    mount();
    await screen.findByRole('dialog');
    const big = new File(['x'], 'ВОР.xlsx');
    Object.defineProperty(big, 'size', { value: 21 * 1024 * 1024 });
    drop(big);
    expect(screen.getByRole('alert')).toHaveTextContent('книга больше 20 МБ');
    expect(screen.getByRole('button', { name: 'Загрузить' })).toBeDisabled();
  });

  it('замена: сказано про связи, прежний удаляется последним, потерянные - списком', async () => {
    vi.mocked(client.listCadVorLinks).mockReturnValue(
      ok([{ id: 'l1', group_key: 'g', item: vorItem({ id: 'i1' }), created_at: '' }]),
    );
    const order: string[] = [];
    vi.mocked(client.importCadVorFromRevision).mockImplementation(() => {
      order.push('import');
      return ok(
        vorDocument({
          id: 'd2',
          links_carry: {
            from_document_id: 'd1',
            carried: 3,
            lost: [
              {
                group_key: 'g',
                item: vorItem({ id: 'i1', code: '2.1', name: 'Кладка 100' }),
                reason: 'not_found',
              },
            ],
          },
        }),
      );
    });
    vi.mocked(client.deleteCadVorDocument).mockImplementation(() => {
      order.push('delete');
      return ok(undefined);
    });
    const user = userEvent.setup();
    mount([vorDocument()]);
    expect(await screen.findByText(/Связей с ним: 1/)).toBeInTheDocument();
    drop(book);
    await user.click(screen.getByRole('button', { name: 'Заменить' }));
    const result = await screen.findByText('Связей перенесено: 3, не перенесено: 1');
    expect(result).toBeInTheDocument();
    expect(screen.getByText('2.1 — Кладка 100')).toBeInTheDocument();
    expect(screen.getByText(/такой позиции в новом ВОР нет/)).toBeInTheDocument();
    expect(order).toEqual(['import', 'delete']);
    expect(screen.queryByText(/удалить не удалось/)).toBeNull();
  });

  it('прежний ВОР не удалился: новый загружен, об этом сказано', async () => {
    vi.mocked(client.deleteCadVorDocument).mockImplementation(
      () => Promise.reject({ detail: { code: 'STORAGE_UNAVAILABLE' } }) as never,
    );
    const user = userEvent.setup();
    mount([vorDocument(), vorDocument({ id: 'd0' })]);
    await screen.findByText(/Связей с ним нет/);
    drop(book);
    await user.click(screen.getByRole('button', { name: 'Заменить' }));
    expect(await screen.findByRole('dialog', { name: 'ВОР загружен' })).toBeInTheDocument();
    expect(screen.getByText(/Прежний ВОР удалить не удалось/)).toHaveClass('text-warning');
    expect(client.deleteCadVorDocument).toHaveBeenCalledTimes(2);
  });

  it('связи не прочитаны: не «связей нет», замена ждёт повтора', async () => {
    vi.mocked(client.listCadVorLinks).mockImplementationOnce(
      () => Promise.reject({ detail: { code: 'STORAGE_UNAVAILABLE' } }) as never,
    );
    const user = userEvent.setup();
    mount([vorDocument()]);
    expect(await screen.findByText(/Связи с ним не прочитаны/)).toBeInTheDocument();
    expect(screen.queryByText(/Связей с ним нет/)).toBeNull();
    drop(book);
    expect(screen.getByRole('button', { name: 'Заменить' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(await screen.findByText(/Связей с ним нет/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Заменить' })).toBeEnabled();
  });

  it('сервер книгу не разобрал: причина словами, прежний ВОР не тронут', async () => {
    vi.mocked(client.importCadVorFromRevision).mockImplementation(
      () =>
        Promise.reject({
          detail: { code: 'CAD_VOR_PARSE_FAILED', message: 'Не найдена шапка таблицы' },
        }) as never,
    );
    const user = userEvent.setup();
    mount([vorDocument()]);
    await screen.findByRole('dialog');
    drop(book);
    await user.click(screen.getByRole('button', { name: 'Заменить' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'ВОР не загружен: Не найдена шапка таблицы',
    );
    expect(client.deleteCadVorDocument).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Заменить' })).toBeEnabled();
  });

  it('книга из документов проекта: текущая не выбирается, другая загружается без отправки', async () => {
    const document = (id: string, name: string) => ({
      id,
      display_name: name,
      document_kind: 'xlsx',
      include_in_calc: true,
    });
    const revision = (id: string, name: string, sha: string) => ({
      id: `r-${id}`,
      document_id: id,
      source_filename: name,
      source_sha256: sha,
      created_at: '2026-12-01T10:00:00Z',
    });
    vi.mocked(client.listProjectDocuments).mockReturnValue(
      ok({ items: [document('a', 'ВОР.xlsx'), document('b', 'ВОР-2.xlsx')], total: 2 }),
    );
    vi.mocked(client.listProjectRevisions).mockReturnValue(
      ok([revision('a', 'ВОР.xlsx', 'x'), revision('b', 'ВОР-2.xlsx', 'y')]),
    );
    const user = userEvent.setup();
    mount([vorDocument()]);
    const books = await screen.findByRole('group', { name: 'Или книга из документов проекта' });
    expect(within(books).getByRole('radio', { name: /ВОР\.xlsx/ })).toBeDisabled();
    await user.click(within(books).getByRole('radio', { name: 'ВОР-2.xlsx' }));
    await user.click(screen.getByRole('button', { name: 'Заменить' }));
    await waitFor(() => expect(client.importCadVorFromRevision).toHaveBeenCalledTimes(1));
    expect(vi.mocked(client.importCadVorFromRevision).mock.calls[0]?.[0].body).toEqual({
      revision_id: 'r-b',
    });
    expect(upload.uploadFile).not.toHaveBeenCalled();
  });

  it('файл с именем книги проекта - её новая версия, а не второй документ', async () => {
    vi.mocked(client.listProjectDocuments).mockReturnValue(
      ok({ items: [{ id: 'a', display_name: 'ВОР новый.xlsx', document_kind: 'xlsx' }], total: 1 }),
    );
    vi.mocked(client.listProjectRevisions).mockReturnValue(
      ok([{ id: 'r-a', document_id: 'a', source_filename: 'ВОР новый.xlsx', source_sha256: 'z' }]),
    );
    const user = userEvent.setup();
    mount();
    await screen.findByRole('radio', { name: 'ВОР новый.xlsx' });
    drop(book);
    expect(screen.getByText(/файл станет новой версией/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Загрузить' }));
    await screen.findByText(/прочитано строк/);
    expect(vi.mocked(upload.uploadFile).mock.calls[0]?.[0]).toMatchObject({ documentId: 'a' });
  });
});
