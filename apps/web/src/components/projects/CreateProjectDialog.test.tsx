import type * as Upload from '@/lib/upload';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

import { CreateProjectDialog } from './CreateProjectDialog';

const calls = vi.hoisted(() => ({
  create: vi.fn(),
  upload: vi.fn(),
  replace: vi.fn(),
  canUpload: true,
}));

vi.mock('@quantor/api-client', () => ({ createProject: calls.create }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ replace: calls.replace }) }));
vi.mock('@/lib/session', () => ({
  useHasPermission: (permission: string) => permission === 'document.upload' && calls.canUpload,
}));
vi.mock('@/lib/upload', async (original) => ({
  ...(await original<typeof Upload>()),
  uploadFile: calls.upload,
}));

const mount = (...names: string[]) => {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <CreateProjectDialog
        open
        onClose={vi.fn()}
        initialFiles={names.map((name) => new File(['x'], name))}
      />
    </QueryClientProvider>,
  );
  return client;
};

const button = (name: string) => screen.getByRole('button', { name });
const submit = () => fireEvent.click(button('Создать проект'));

beforeEach(() => {
  vi.resetAllMocks();
  calls.canUpload = true;
  calls.create.mockResolvedValue({ data: { id: 'one' } });
  calls.upload.mockResolvedValue({ is_duplicate: false });
});

it('при частичном отказе повторяет только неотправленный файл в том же проекте', async () => {
  calls.upload.mockResolvedValueOnce({ is_duplicate: false }).mockRejectedValueOnce(new Error());
  mount('a.pdf', 'b.pdf');
  submit();
  await screen.findByText('ошибка');
  expect(calls.replace).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toBeDisabled();
  expect(button('Открыть проект')).toBeEnabled();
  fireEvent.click(button('Повторить загрузку'));
  await waitFor(() => expect(calls.replace).toHaveBeenCalledWith('/projects/one'));
  expect(calls.create).toHaveBeenCalledOnce();
  expect(calls.upload.mock.calls.map(([item]) => [item.projectId, item.file.name])).toEqual([
    ['one', 'a.pdf'],
    ['one', 'b.pdf'],
    ['one', 'b.pdf'],
  ]);
});

it('после отмены останавливает всю очередь и оставляет выбор открыть созданный проект', async () => {
  calls.upload.mockImplementationOnce(
    ({ signal }: { signal: AbortSignal }) =>
      new Promise((_, reject) => {
        signal.addEventListener('abort', () => reject(new DOMException('Отмена', 'AbortError')));
      }),
  );
  mount('a.pdf', 'b.pdf');
  submit();
  fireEvent.click(await screen.findByRole('button', { name: 'Отменить загрузку' }));
  expect(await screen.findAllByText('отменено')).toHaveLength(2);
  expect(calls.replace).not.toHaveBeenCalled();
  expect(calls.upload).toHaveBeenCalledOnce();
  fireEvent.click(button('Открыть проект'));
  expect(calls.replace).toHaveBeenCalledWith('/projects/one');
});

it('на время обновления списка оставляет диалог занятым, второй проект не создаёт', async () => {
  const client = mount('a.pdf');
  let done = () => {};
  const wait = new Promise<void>((resolve) => {
    done = resolve;
  });
  vi.spyOn(client, 'invalidateQueries').mockReturnValue(wait);
  submit();
  await waitFor(() => expect(client.invalidateQueries).toHaveBeenCalledOnce());
  expect(screen.getByRole('dialog')).toHaveAttribute('aria-busy', 'true');
  expect(button('Открыть проект')).toBeDisabled();
  expect(calls.replace).not.toHaveBeenCalled();
  done();
  await waitFor(() => expect(calls.replace).toHaveBeenCalledOnce());
  expect(calls.create).toHaveBeenCalledOnce();
});

it('без права загрузки можно создать пустой проект, выбор файлов недоступен', async () => {
  calls.canUpload = false;
  mount();
  expect(screen.queryByLabelText('Выбрать файлы')).toBeNull();
  expect(screen.getByText(/участник с правом загрузки/)).toBeVisible();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Проект' } });
  submit();
  await waitFor(() => expect(calls.replace).toHaveBeenCalledWith('/projects/one'));
  expect(calls.upload).not.toHaveBeenCalled();
});

it('при ошибке создания сохраняет выбор и не начинает загрузку', async () => {
  calls.create.mockRejectedValueOnce(new Error());
  mount('a.pdf');
  submit();
  expect(await screen.findByText('Проект не создан')).toBeVisible();
  expect(screen.getByRole('textbox')).toHaveValue('a');
  expect(calls.upload).not.toHaveBeenCalled();
  expect(button('Создать проект')).toBeEnabled();
});

it('не создаёт случайно пустой проект при выборе только неподдерживаемых файлов', () => {
  mount('a.exe');
  expect(button('Создать проект')).toBeDisabled();
});
