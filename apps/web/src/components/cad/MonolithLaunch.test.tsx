import type * as ApiClient from '@quantor/api-client';
import type { CadMonolithJobRead, CadMonolithRevisionRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ sheets: vi.fn(), create: vi.fn(), allowed: true }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof ApiClient>()),
  readCadMonolithSheets: mocks.sheets,
  createCadMonolithJob: mocks.create,
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => mocks.allowed }));

import { MonolithLaunch } from './MonolithLaunch';

const V19 = 'cad_monolith.v0.19';
const V20 = 'cad_monolith.v0.20';

const job = (over: Partial<CadMonolithJobRead> = {}): CadMonolithJobRead => ({
  job_id: 'job',
  revision_id: 'rev',
  status: 'succeeded',
  attempt: 1,
  error_code: null,
  error_message: null,
  page_indexes: null,
  stage_mode: 'auto_masks',
  created_at: '2026-12-16T09:00:00Z',
  finished_at: '2026-12-16T09:10:00Z',
  ...over,
});

const show = (over: Partial<CadMonolithRevisionRead> = {}, canEdit?: boolean) => {
  mocks.sheets.mockResolvedValue({
    data: {
      revision_id: 'rev',
      total_sheets: 0,
      ready_count: 0,
      review_count: 0,
      approved_count: 0,
      failed_count: 0,
      sheets: [],
      latest_job: null,
      current_generator_version: V20,
      ...over,
    } satisfies CadMonolithRevisionRead,
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MonolithLaunch projectId="p" revisionId="rev" title="Контуры тома" canEdit={canEdit} />
    </QueryClientProvider>,
  );
};

const snapshot: Partial<CadMonolithRevisionRead> = {
  total_sheets: 21,
  review_count: 21,
  published_job_id: 'snapshot',
  published_stage_mode: 'mask_snapshot',
  masks_built_at: '2026-12-16T09:10:00Z',
  latest_job: job({ stage_mode: 'mask_snapshot' }),
};

describe('MonolithLaunch', () => {
  beforeEach(() => {
    mocks.sheets.mockReset();
    mocks.create.mockReset().mockResolvedValue({ data: job({ status: 'queued' }) });
    mocks.allowed = true;
  });

  it('без права правки: пересчёт и ход видны, кнопки и причины запрета нет', async () => {
    mocks.allowed = false;
    show(
      {
        ...snapshot,
        generator_version: V19,
        latest_job: job({ job_id: 'next', status: 'running' }),
      },
      false,
    );
    expect(await screen.findByText('Идёт построение')).toBeInTheDocument();
    expect(screen.getByText('Доступен пересчёт')).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.queryByText(/Нет права/)).toBeNull();
  });

  it('без права правки и без новостей о расчёте блока нет', async () => {
    mocks.allowed = false;
    show({ ...snapshot, generator_version: V20 }, false);
    await waitFor(() => expect(screen.queryByText('Загружаем состояние контуров…')).toBeNull());
    expect(screen.queryByText('Контуры тома')).toBeNull();
  });

  it('новый том: кнопка запускает построение сразу, версия расчёта - в подсказке', async () => {
    show();
    const launch = await screen.findByRole('button', { name: 'Построить контуры' });
    expect(launch).toHaveAttribute('title', 'Версия расчёта v0.20');
    expect(screen.queryByText(/v0\.20/)).toBeNull();
    await userEvent.click(launch);
    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { project_id: 'p', revision_id: 'rev' },
          body: { stage_mode: 'auto_masks' },
        }),
      ),
    );
  });

  it('снимок: версия неизвестна, пересчёт только после предупреждения о ручных правках', async () => {
    show(snapshot);
    const launch = await screen.findByRole('button', { name: 'Построить контуры заново' });
    expect(launch).toHaveAttribute(
      'title',
      'Контуры от 16.12.2026. Версия расчёта неизвестна, сейчас v0.20',
    );
    // Успешное построение и неизвестная версия плашек не дают: состояние говорит сам лист.
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.queryByText('Доступен пересчёт')).toBeNull();
    await userEvent.click(launch);
    const dialog = await screen.findByRole('dialog');
    expect(mocks.create).not.toHaveBeenCalled();
    expect(within(dialog).getByText(/Прежние контуры видны/)).toBeInTheDocument();
    expect(within(dialog).getByText(/исправленные в нём вручную, не переносятся/)).toBeVisible();
    expect(within(dialog).getByText(/расчёт плит из снимка/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/отметками проверки/)).toBeNull();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Построить заново' }));
    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith(
        expect.objectContaining({
          body: { stage_mode: 'auto_masks', previous_job_id: 'snapshot' },
        }),
      ),
    );
  });

  it.each([
    ['queued', 'В очереди'],
    ['running', 'Идёт построение'],
  ])('%s: кнопка недоступна, видны ход и причина', async (status, text) => {
    show({ ...snapshot, latest_job: job({ job_id: 'next', status }) });
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Построить контуры заново' })).toBeDisabled();
    expect(screen.getByText('Дождитесь окончания текущей обработки')).toBeInTheDocument();
  });

  it('ошибка: причина видна, повтор идёт от действующей публикации, а не от упавшей', async () => {
    show({
      ...snapshot,
      published_stage_mode: 'auto_masks',
      generator_version: V19,
      edited_sheets: 3,
      latest_job: job({ job_id: 'broken', status: 'failed', error_message: 'Нет масштаба' }),
    });
    expect(
      await screen.findByText('Ошибка: Нет масштаба. Показаны прежние контуры'),
    ).toBeInTheDocument();
    // Версии - в подсказке у пометки и у кнопки.
    expect(screen.getByText('Доступен пересчёт')).toBeInTheDocument();
    expect(screen.getAllByTitle('Посчитано версией v0.19, сейчас v0.20')).toHaveLength(2);
    await userEvent.click(screen.getByRole('button', { name: 'Построить контуры заново' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Все контуры тома заменятся новыми/)).toBeInTheDocument();
    expect(within(dialog).getByText(/отметками проверки: 3\. Замечания и рамки/)).toBeVisible();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Построить заново' }));
    await waitFor(() =>
      expect(mocks.create.mock.calls[0]?.[0].body.previous_job_id).toBe('snapshot'),
    );
  });

  it('готово на действующей версии, но есть принятый лист: сказано, почему нельзя', async () => {
    show({
      ...snapshot,
      published_stage_mode: 'auto_masks',
      generator_version: V20,
      approved_count: 2,
    });
    const launch = await screen.findByRole('button', { name: 'Построить контуры заново' });
    expect(launch).toBeDisabled();
    expect(launch).toHaveAttribute('title', 'Посчитано версией v0.20');
    expect(screen.queryByText('Расчёт актуален')).toBeNull();
    expect(screen.getByText(/Принято листов: 2/)).toBeInTheDocument();
  });

  it('без прав и без движка кнопка не исчезает', async () => {
    mocks.allowed = false;
    show();
    expect(await screen.findByRole('button', { name: 'Построить контуры' })).toBeDisabled();
    expect(screen.getByText('Нет права запускать обработку документов')).toBeInTheDocument();
  });

  it('движок не настроен: причина видна', async () => {
    show({ current_generator_version: null });
    expect(await screen.findByRole('button', { name: 'Построить контуры' })).toBeDisabled();
    expect(
      screen.getByText('Построение контуров по схемам КР на сервере не настроено'),
    ).toBeInTheDocument();
  });

  it('отказ сервера показан рядом с кнопкой', async () => {
    mocks.create.mockRejectedValue({
      detail: { code: 'CAD_RESULT_NOT_READY', message: 'Срез КР изменился. Обновите страницу' },
    });
    show();
    await userEvent.click(await screen.findByRole('button', { name: 'Построить контуры' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Не удалось запустить: Срез КР изменился. Обновите страницу',
    );
  });
});
