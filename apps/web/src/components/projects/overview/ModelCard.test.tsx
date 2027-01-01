import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { FC } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useProjectModel } from '@/lib/overview/first-run-model-queries';

import { ModelCard } from './ModelCard';

const mocks = vi.hoisted(() => ({ admin: false, upload: vi.fn() }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  listCadMonolithVolumes: vi.fn(),
  createCadMonolithJob: vi.fn(),
}));
vi.mock('@/lib/session', () => ({
  useHasPermission: (name: string) => name === 'system.admin' && mocks.admin,
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;

const volume = (
  id: string,
  over: Partial<client.CadMonolithVolumeRead> = {},
): client.CadMonolithVolumeRead => ({
  revision_id: id,
  filename: `${id}.pdf`,
  source_sha256: `sha-${id}`,
  suggested: true,
  can_start: true,
  status: null,
  published_job_id: null,
  sheet_count: 0,
  ...over,
});
const ready = (id: string) =>
  volume(id, { can_start: false, status: 'succeeded', published_job_id: `j-${id}` });
const queued = (id: string) => volume(id, { can_start: false, status: 'queued' });

const answer = (...volumes: readonly client.CadMonolithVolumeRead[]) =>
  vi.mocked(client.listCadMonolithVolumes).mockReturnValue(ok(volumes));

const Harness: FC<{ readonly canUpload: boolean }> = ({ canUpload }) => (
  <ModelCard
    projectId="p1"
    model={useProjectModel('p1', true)}
    canUpload={canUpload}
    quiet={false}
    onUpload={canUpload ? mocks.upload : undefined}
  />
);

const show = (canUpload = true) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Harness canUpload={canUpload} />
    </QueryClientProvider>,
  );

const startButton = () => screen.findByRole('button', { name: 'Запустить работу' });

beforeEach(() => {
  vi.resetAllMocks();
  mocks.admin = false;
  vi.mocked(client.createCadMonolithJob).mockReturnValue(ok({ job_id: 'j' }));
});

describe('модель по КР на «Обзоре»', () => {
  it('запускает только новые тома в режиме auto_masks; двойное нажатие - один запуск', async () => {
    answer(
      volume('new'),
      volume('bad', { status: 'failed' }),
      volume('ar', { suggested: false }),
      ready('old'),
    );
    show();
    const button = await startButton();
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(client.createCadMonolithJob).toHaveBeenCalled());
    await waitFor(() => expect(button).toBeEnabled());
    expect(vi.mocked(client.createCadMonolithJob).mock.calls).toEqual([
      [
        {
          throwOnError: true,
          path: { project_id: 'p1', revision_id: 'new' },
          body: { stage_mode: 'auto_masks' },
        },
      ],
    ]);
  });

  it('том уже запустили в другой вкладке - повторно не отправляется', async () => {
    answer(volume('a'));
    show();
    const button = await startButton();
    answer(queued('a'));
    await userEvent.click(button);
    expect(await screen.findByText('Эти тома уже запущены или изменились')).toBeInTheDocument();
    expect(client.createCadMonolithJob).not.toHaveBeenCalled();
    expect(screen.getByText('Модель строится')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Запустить работу' })).toBeNull();
  });

  it('перед запуском состояние не пришло - ничего не запускается', async () => {
    answer(volume('a'));
    show();
    const button = await startButton();
    vi.mocked(client.listCadMonolithVolumes).mockRejectedValue(new Error('сеть'));
    await userEvent.click(button);
    expect(await screen.findByText(/Ничего не запущено/)).toBeInTheDocument();
    expect(client.createCadMonolithJob).not.toHaveBeenCalled();
  });

  it('часть томов не запустилась - названа поимённо', async () => {
    answer(volume('a'), volume('b'));
    vi.mocked(client.createCadMonolithJob).mockRejectedValueOnce(new Error('409'));
    show();
    await userEvent.click(await startButton());
    expect(await screen.findByText('Не удалось запустить: a.pdf')).toBeInTheDocument();
    expect(client.createCadMonolithJob).toHaveBeenCalledTimes(2);
  });

  it('модель есть, остальное идёт и упало - открыть можно, но счёт честный', async () => {
    answer(ready('a'), queued('b'), volume('c', { status: 'failed' }));
    show();
    const open = await screen.findByRole('link', { name: 'Открыть модель' });
    expect(open).toHaveAttribute('href', '/projects/p1/building3d');
    expect(open).toHaveClass('bg-accent');
    expect(screen.getByRole('status')).toHaveTextContent('Готово: 1 из 3');
    expect(screen.getByRole('status')).toHaveTextContent('Идёт: 1');
    expect(screen.getByRole('status')).toHaveTextContent('Ошибка: 1');
    expect(screen.queryByRole('button', { name: 'Запустить работу' })).toBeNull();
  });

  it('новый том рядом с готовым: главная кнопка - запуск, «Открыть модель» обычная', async () => {
    answer(ready('a'), volume('b'));
    show();
    expect(await startButton()).toHaveClass('bg-accent');
    expect(screen.getByRole('link', { name: 'Открыть модель' })).not.toHaveClass('bg-accent');
  });

  it('КР нет - можно добавить файлы или выбрать том вручную', async () => {
    answer(volume('ar', { suggested: false }));
    show();
    expect(await screen.findByText('Тома КР не найдены')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Выбрать тома вручную' })).toHaveAttribute(
      'href',
      '/projects/p1/building3d?source=monolith',
    );
    await userEvent.click(screen.getByRole('button', { name: 'Добавить тома КР' }));
    expect(mocks.upload).toHaveBeenCalledTimes(1);
  });

  it('наблюдатель видит состояние, но не запуск и не ручной выбор', async () => {
    answer(volume('a'));
    show(false);
    expect(await screen.findByText(/Запуск доступен участникам/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.queryByRole('link', { name: 'Выбрать тома вручную' })).toBeNull();
  });

  it.each([true, false])(
    'администратор: %s - экран агентов доступен и без прав на редактор промптов',
    async (admin) => {
      mocks.admin = admin;
      answer(ready('a'));
      show();
      await screen.findByRole('link', { name: 'Открыть модель' });
      const link = screen.queryByRole('link', { name: 'Агенты и настройки' });
      expect(link).toHaveAttribute('href', '/projects/p1/agents');
    },
  );

  it('состояние не пришло - причина и повтор', async () => {
    vi.mocked(client.listCadMonolithVolumes).mockRejectedValueOnce(new Error('сеть'));
    show();
    const retry = await screen.findByRole('button', { name: 'Обновить состояние' });
    answer(ready('a'));
    await userEvent.click(retry);
    expect(await screen.findByText('Тома КР разобраны')).toBeInTheDocument();
  });
});
