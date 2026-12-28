import * as client from '@quantor/api-client';
import type { ProjectVolumesRead } from '@quantor/api-client';
import { focusManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { volumeGroup, volumeObject } from '@/lib/volumes/fixtures';
import { VOLUMES_POLL_MS } from '@/lib/volumes/queries';

import { ProjectVolumes } from './ProjectVolumes';

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readProjectVolumes: vi.fn(),
  computeProjectVolumes: vi.fn(),
  readJob: vi.fn(),
  readProjectVolumesJob: vi.fn(),
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;

const masonry = volumeGroup({
  incomplete: true,
  incomplete_reason: 'у части конструкций нет высоты или толщины',
});

const door = volumeGroup({
  kind: 'door',
  title: 'Двери',
  quantities: [],
  objects: [],
  split: null,
  unavailable: 'в результатах конструкций нет дверных проёмов',
});

const volumes = (patch: Partial<ProjectVolumesRead> = {}): ProjectVolumesRead => ({
  computed_at: '2026-12-25T09:20:00Z',
  stale: false,
  sheets_counted: 7,
  groups: [masonry, door],
  warnings: ['Типовых листов: 1.'],
  skipped_sheets: ['Лист 9: конструкций нет'],
  ...patch,
});

const empty = volumes({
  computed_at: null,
  sheets_counted: 0,
  groups: [],
  warnings: [],
  skipped_sheets: [],
});

const queued = { job_id: 'j-v', status: 'queued', error_message: null } as const;
const running = { ...queued, status: 'running' } as const;

const jobAnswer = (status: string, jobId = 'j-v') =>
  ok({ job_id: jobId, status, error_message: null });
const refuse = (code: string) => () => Promise.reject({ detail: { code } }) as never;

const tick = () => act(() => vi.advanceTimersByTimeAsync(VOLUMES_POLL_MS));

const busy = (name: string) => screen.findByRole('button', { name });

const mount = () =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        })
      }
    >
      <ProjectVolumes projectId="p1" />
    </QueryClientProvider>,
  );

beforeEach(() => {
  vi.resetAllMocks();
});

describe('объёмы на главной проекта', () => {
  it('не считали: кнопка расчёта, после него - свод', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(empty));
    vi.mocked(client.computeProjectVolumes).mockReturnValue(ok(volumes()));
    mount();
    await userEvent.click(await screen.findByRole('button', { name: 'Посчитать объёмы' }));
    expect(await screen.findByText(/Листов в своде: 7/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Посчитать объёмы' })).toBeNull();
  });

  it('принято и на проверке врозь, причины словами, остальное - в «Объёмах»', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(volumes()));
    mount();
    const table = await screen.findByRole('table');
    const row = screen.getByRole('rowheader', { name: /Кладка/ }).closest('tr');
    expect(row).toHaveTextContent('57,4 м³');
    expect(row).toHaveTextContent('28,7 м³');
    expect(screen.getByText(/неполно: у части конструкций/)).toBeInTheDocument();
    expect(table).toHaveTextContent('нет данных: в результатах конструкций');
    expect(screen.getByRole('link', { name: 'Все объёмы' })).toHaveAttribute(
      'href',
      '/projects/p1/vor',
    );
  });

  it('слои отделки не складываются: число позиций, а не сумма', async () => {
    const finish = volumeGroup({
      kind: 'finish',
      title: 'Отделка МОП',
      quantities: [],
      split: { accepted: [], accepted_incomplete: false, review: [], review_incomplete: false },
    });
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(volumes({ groups: [finish] })));
    mount();
    expect(await screen.findByText('по позициям: 1')).toBeInTheDocument();
  });

  it('старый итог не выдаётся за принятое', async () => {
    const old = volumeGroup({ split: null, objects: [volumeObject({ split: null })] });
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(volumes({ groups: [old] })));
    mount();
    expect(await screen.findByText('принятое не отделено')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('увидеть принятое отдельно');
  });

  it('устарело: предупреждение и пересчёт; ошибка расчёта названа', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(volumes({ stale: true })));
    vi.mocked(client.computeProjectVolumes).mockImplementation(
      () => Promise.reject(new Error('сбой')) as never,
    );
    mount();
    expect(await screen.findByText('Есть новые листы')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Пересчитать' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Расчёт не удался');
  });

  it('итог не загрузился - ошибка с повтором', { timeout: 15_000 }, async () => {
    vi.mocked(client.readProjectVolumes).mockImplementation(
      () => Promise.reject(new Error('сбой')) as never,
    );
    mount();
    // Сетевой сбой повторяется дважды, поэтому ждём дольше обычного.
    expect(
      await screen.findByText('Не удалось загрузить объёмы', undefined, { timeout: 8000 }),
    ).toBeInTheDocument();
  });
});

describe('расчёт объёмов заданием', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    focusManager.setFocused(undefined);
    vi.useRealTimers();
  });

  it('в очереди, считается, готово: опрашивается задание, итог перечитан один раз', async () => {
    vi.mocked(client.readProjectVolumes)
      .mockReturnValueOnce(ok(empty))
      .mockReturnValue(ok(volumes()));
    vi.mocked(client.computeProjectVolumes).mockReturnValue(ok({ ...empty, job: queued }));
    vi.mocked(client.readProjectVolumesJob)
      .mockReturnValueOnce(jobAnswer('queued'))
      .mockReturnValueOnce(jobAnswer('running'))
      .mockReturnValue(jobAnswer('succeeded'));
    mount();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    await user.click(await screen.findByRole('button', { name: 'Посчитать объёмы' }));
    expect(await busy('В очереди…')).toBeDisabled();
    expect(screen.getByText(/Страницу можно закрыть/)).toBeInTheDocument();
    await tick();
    expect(await busy('Считаем объёмы…')).toBeDisabled();
    expect(client.readProjectVolumes).toHaveBeenCalledTimes(1);
    await tick();
    expect(await screen.findByText(/Листов в своде: 7/)).toBeInTheDocument();
    expect(screen.queryByText(/Страницу можно закрыть/)).toBeNull();
    const polls = vi.mocked(client.readProjectVolumesJob).mock.calls.length;
    await tick();
    await tick();
    expect(client.readProjectVolumesJob).toHaveBeenCalledTimes(polls);
    expect(client.readProjectVolumes).toHaveBeenCalledTimes(2);
  });

  it('возврат на страницу во время расчёта: «считается», прежний итог на экране', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(volumes({ job: running })));
    vi.mocked(client.readProjectVolumesJob).mockReturnValue(jobAnswer('running'));
    mount();
    expect(await busy('Считаем объёмы…')).toBeDisabled();
    expect(screen.getByRole('table')).toHaveTextContent('57,4 м³');
    await tick();
    await tick();
    expect(client.readProjectVolumes).toHaveBeenCalledTimes(1);
    expect(client.computeProjectVolumes).not.toHaveBeenCalled();
  });

  it('скрытая вкладка задание не опрашивает', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(volumes({ job: running })));
    vi.mocked(client.readProjectVolumesJob).mockReturnValue(jobAnswer('running'));
    mount();
    await busy('Считаем объёмы…');
    await tick();
    const polls = vi.mocked(client.readProjectVolumesJob).mock.calls.length;
    act(() => focusManager.setFocused(false));
    await tick();
    await tick();
    expect(client.readProjectVolumesJob).toHaveBeenCalledTimes(polls);
  });

  it('отказ задания: сообщение сервера, прежний итог, кнопка доступна', async () => {
    const failed = { ...queued, status: 'failed', error_message: 'Хранилище файлов недоступно' };
    vi.mocked(client.readProjectVolumes)
      .mockReturnValueOnce(ok(volumes({ job: running })))
      .mockReturnValue(ok(volumes({ job: { ...failed, status: 'failed' } })));
    vi.mocked(client.readProjectVolumesJob).mockReturnValue(jobAnswer('failed'));
    mount();
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Расчёт не удался: Хранилище файлов недоступно',
    );
    expect(screen.getByRole('button', { name: 'Пересчитать' })).toBeEnabled();
    expect(screen.getByRole('table')).toHaveTextContent('57,4 м³');
  });

  it('отменённый расчёт назван отменённым', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(
      ok(volumes({ job: { ...queued, status: 'cancelled' } })),
    );
    mount();
    expect(await screen.findByRole('alert')).toHaveTextContent('Расчёт отменён.');
    expect(client.readProjectVolumesJob).not.toHaveBeenCalled();
  });

  it('заданий не стало (null): итог перечитан, экран не зависает', async () => {
    vi.mocked(client.readProjectVolumes)
      .mockReturnValueOnce(ok(volumes({ job: running })))
      .mockReturnValue(ok(volumes()));
    vi.mocked(client.readProjectVolumesJob).mockReturnValue(ok(null));
    mount();
    await vi.waitFor(() =>
      expect(screen.getByRole('button', { name: 'Пересчитать' })).toBeEnabled(),
    );
    await tick();
    expect(client.readProjectVolumesJob).toHaveBeenCalledTimes(1);
    expect(client.readProjectVolumes).toHaveBeenCalledTimes(2);
  });

  it('читатель без права на задания видит конец расчёта: GET /jobs/{id} не вызывается', async () => {
    vi.mocked(client.readProjectVolumes)
      .mockReturnValueOnce(ok(volumes({ job: running })))
      .mockReturnValue(ok(volumes({ sheets_counted: 9 })));
    vi.mocked(client.readProjectVolumesJob)
      .mockReturnValueOnce(jobAnswer('running'))
      .mockReturnValue(jobAnswer('succeeded'));
    vi.mocked(client.readJob).mockImplementation(refuse('PERMISSION_DENIED'));
    mount();
    await busy('Считаем объёмы…');
    await tick();
    expect(await screen.findByText(/Листов в своде: 9/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Пересчитать' })).toBeEnabled();
    expect(client.readJob).not.toHaveBeenCalled();
  });

  it('задание сменилось другим: итог перечитан, опрос идёт по новому', async () => {
    const next = { job_id: 'j-next', status: 'queued', error_message: null } as const;
    vi.mocked(client.readProjectVolumes)
      .mockReturnValueOnce(ok(volumes({ job: running })))
      .mockReturnValueOnce(ok(volumes({ job: next })))
      .mockReturnValue(ok(volumes({ sheets_counted: 9 })));
    vi.mocked(client.readProjectVolumesJob)
      .mockReturnValueOnce(jobAnswer('queued', 'j-next'))
      .mockReturnValueOnce(jobAnswer('queued', 'j-next'))
      .mockReturnValueOnce(jobAnswer('running', 'j-next'))
      .mockReturnValue(jobAnswer('succeeded', 'j-next'));
    mount();
    await vi.waitFor(() => expect(client.readProjectVolumes).toHaveBeenCalledTimes(2));
    expect(await busy('В очереди…')).toBeDisabled();
    await tick();
    expect(await busy('Считаем объёмы…')).toBeDisabled();
    expect(client.readProjectVolumes).toHaveBeenCalledTimes(2);
    await tick();
    expect(await screen.findByText(/Листов в своде: 9/)).toBeInTheDocument();
    expect(client.readProjectVolumes).toHaveBeenCalledTimes(3);
  });

  it('сетевой сбой опрос не прерывает: после восстановления расчёт дочитан', async () => {
    vi.mocked(client.readProjectVolumes)
      .mockReturnValueOnce(ok(volumes({ job: running })))
      .mockReturnValue(ok(volumes({ sheets_counted: 9 })));
    const offline = () => Promise.reject(new TypeError('Failed to fetch')) as never;
    vi.mocked(client.readProjectVolumesJob)
      .mockImplementationOnce(offline)
      .mockImplementationOnce(offline)
      .mockReturnValue(jobAnswer('succeeded'));
    mount();
    await busy('Считаем объёмы…');
    await tick();
    expect(screen.getByRole('button', { name: 'Считаем объёмы…' })).toBeDisabled();
    expect(client.readProjectVolumes).toHaveBeenCalledTimes(1);
    await tick();
    expect(await screen.findByText(/Листов в своде: 9/)).toBeInTheDocument();
    expect(client.readProjectVolumesJob).toHaveBeenCalledTimes(3);
  });

  it('проекта больше нет: опрос прекращён, итог перечитан, экран не зависает', async () => {
    vi.mocked(client.readProjectVolumes)
      .mockReturnValueOnce(ok(volumes({ job: running })))
      .mockImplementation(refuse('NOT_FOUND'));
    vi.mocked(client.readProjectVolumesJob).mockImplementation(refuse('NOT_FOUND'));
    mount();
    expect(await screen.findByText('Не удалось загрузить объёмы')).toBeInTheDocument();
    await tick();
    await tick();
    expect(client.readProjectVolumesJob).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: 'Пересчитать' })).toBeEnabled();
  });

  it('готово, а итог не перечитался: ошибка с повтором, кнопка свободна', async () => {
    vi.mocked(client.readProjectVolumes)
      .mockReturnValueOnce(ok(volumes({ job: running })))
      .mockImplementationOnce(refuse('STORAGE_UNAVAILABLE'))
      .mockReturnValue(ok(volumes({ sheets_counted: 9 })));
    vi.mocked(client.readProjectVolumesJob).mockReturnValue(jobAnswer('succeeded'));
    mount();
    expect(await screen.findByText('Не удалось загрузить объёмы')).toBeInTheDocument();
    expect(await busy('Пересчитать')).toBeEnabled();
    expect(screen.queryByText(/Страницу можно закрыть/)).toBeNull();
    expect(screen.getByRole('table')).toHaveTextContent('57,4 м³');
    await tick();
    expect(client.readProjectVolumesJob).toHaveBeenCalledTimes(1);
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(await screen.findByText(/Листов в своде: 9/)).toBeInTheDocument();
    expect(screen.queryByText('Не удалось загрузить объёмы')).toBeNull();
  });

  it.each(['FEATURE_DISABLED', 'SESSION_EXPIRED', 'PERMISSION_DENIED'])(
    'окончательный отказ %s останавливает опрос',
    async (code) => {
      vi.mocked(client.readProjectVolumes)
        .mockReturnValueOnce(ok(volumes({ job: running })))
        .mockImplementation(refuse(code));
      vi.mocked(client.readProjectVolumesJob).mockImplementation(refuse(code));
      mount();
      expect(await screen.findByText('Не удалось загрузить объёмы')).toBeInTheDocument();
      expect(await busy('Пересчитать')).toBeEnabled();
      await tick();
      await tick();
      expect(client.readProjectVolumesJob).toHaveBeenCalledTimes(1);
      expect(client.readProjectVolumes).toHaveBeenCalledTimes(2);
    },
  );

  it('сбой сервера (5xx) опрос не прерывает', async () => {
    vi.mocked(client.readProjectVolumes)
      .mockReturnValueOnce(ok(volumes({ job: running })))
      .mockReturnValue(ok(volumes({ sheets_counted: 9 })));
    vi.mocked(client.readProjectVolumesJob)
      .mockImplementationOnce(refuse('DATABASE_UNAVAILABLE'))
      .mockReturnValue(jobAnswer('succeeded'));
    mount();
    expect(await busy('Считаем объёмы…')).toBeDisabled();
    await tick();
    expect(await screen.findByText(/Листов в своде: 9/)).toBeInTheDocument();
  });

  it('вход восстановлен: расчёт по кнопке вернул то же задание - опрос продолжен', async () => {
    vi.mocked(client.readProjectVolumes)
      .mockReturnValueOnce(ok(volumes({ job: running })))
      .mockImplementationOnce(refuse('SESSION_EXPIRED'))
      .mockReturnValue(ok(volumes({ sheets_counted: 9 })));
    vi.mocked(client.readProjectVolumesJob)
      .mockImplementationOnce(refuse('SESSION_EXPIRED'))
      .mockReturnValueOnce(jobAnswer('running'))
      .mockReturnValue(jobAnswer('succeeded'));
    vi.mocked(client.computeProjectVolumes).mockReturnValue(ok(volumes({ job: running })));
    mount();
    await screen.findByText('Не удалось загрузить объёмы');
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    await user.click(await busy('Пересчитать'));
    expect(await busy('Считаем объёмы…')).toBeDisabled();
    await tick();
    expect(await screen.findByText(/Листов в своде: 9/)).toBeInTheDocument();
  });
});
