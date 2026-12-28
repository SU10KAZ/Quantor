import type * as Api from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { formatArea, formatMark, unknownReasons } from '@/lib/cad/monolith-source';
import { STORED_REPORT_POLL_MS } from '@/lib/jobs/stored-report';

import { MonolithSourceReport } from './MonolithSourceReport';

const api = vi.hoisted(() => ({
  readCadMonolithSource: vi.fn(),
  computeCadMonolithSource: vi.fn(),
  readCadMonolithSourceJob: vi.fn(),
}));
vi.mock('@quantor/api-client', async (original) => ({ ...(await original<typeof Api>()), ...api }));

afterEach(() => vi.resetAllMocks());

const floor = (
  key: string,
  changes: Partial<Api.CadMonolithSourceFloorRead> = {},
): Api.CadMonolithSourceFloorRead => ({
  key,
  group_key: 'a',
  group_label: 'Секция А',
  label: key,
  level_mm: 12300,
  revision_id: 'ар',
  page: 7,
  typical: false,
  outcome: 'matched',
  reason: 'Стены и колонны стоят на одних местах',
  source: 'ar',
  kr_sheets: [],
  ...changes,
});

const sheet = (
  key: string,
  changes: Partial<Api.CadMonolithSourceSheetRead> = {},
): Api.CadMonolithSourceSheetRead => ({
  key,
  document_id: 'd',
  revision_id: 'кр',
  filename: 'КР.pdf',
  page: 21,
  title: null,
  levels_mm: [12300],
  accepted: false,
  state: 'used',
  reason: null,
  ...changes,
});

const REPORT: Api.CadMonolithSourceRead = {
  matched: 1,
  diverged: 1,
  unknown: 1,
  floors: [
    floor('Этаж 3'),
    floor('Этаж 4', {
      outcome: 'diverged',
      reason: 'Расходится: бетон стен и колонн',
      kr_sheets: ['к1'],
      ar_verticals_m2: 25.2,
      kr_verticals_m2: 26.33,
      differences: ['Больше всего у осей 3 / Г'],
      warnings: ['Лист КР выпущен раньше листа АР'],
    }),
    floor('Этаж 5', {
      group_key: 'b',
      group_label: 'Секция Б',
      outcome: 'unknown',
      reason: 'На листе КР этого этажа не прочитана отметка (КР.pdf, стр. 57)',
    }),
  ],
  sheets: [
    sheet('к1'),
    sheet('к2', { page: 40, state: 'unplaced', reason: 'На отметке +90,000 этажа АР нет' }),
  ],
  notes: ['Стены сверены только по месту, толщина стен не сверялась'],
  computed_at: '2026-12-26T09:20:00Z',
  stale: false,
  job: null,
};

const open = (onOpen = vi.fn()) => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MonolithSourceReport projectId="p" onOpen={onOpen} />
    </QueryClientProvider>,
  );
  return onOpen;
};

it('показывает этажи по секциям, отбирает по итогу и открывает листы', async () => {
  const user = userEvent.setup();
  api.readCadMonolithSource.mockResolvedValue({ data: REPORT });
  const onOpen = open();
  expect(await screen.findByRole('table', { name: 'Секция Б' })).toBeVisible();
  expect(screen.getByText(/толщина стен не сверялась/)).toBeVisible();

  await user.click(screen.getByRole('button', { name: 'Разошлось · 1' }));
  expect(screen.queryByRole('table', { name: 'Секция Б' })).toBeNull();
  const table = screen.getByRole('table', { name: 'Секция А' });
  expect(within(table).queryByText('Этаж 3')).toBeNull();
  expect(table).toHaveTextContent('25,2 / 26,3');
  await user.click(within(table).getByText('Подробно · 2'));
  expect(within(table).getByText('Лист КР выпущен раньше листа АР')).toBeVisible();

  await user.click(within(table).getByText('Лист АР, стр. 7'));
  await user.click(within(table).getByText('Лист КР, стр. 21 · не принят'));
  await user.click(screen.getByText('Листы КР без пары в АР · 1'));
  await user.click(screen.getByText('КР.pdf, стр. 40'));
  expect(onOpen.mock.calls).toEqual([
    ['ар', 7],
    ['кр', 21],
    ['кр', 40],
  ]);
});

it('решение об источнике инженеру не показывается: оно ещё ни на что не влияет', async () => {
  api.readCadMonolithSource.mockResolvedValue({
    data: { ...REPORT, floors: [floor('Этаж 3', { source: 'kr' })] },
  });
  open();
  await screen.findByText('Этаж 3');
  expect(screen.getByText(/Отчёт ничего не меняет/)).toBeVisible();
  expect(screen.queryByText(/главн|источник/i)).toBeNull();
});

const EMPTY: Api.CadMonolithSourceRead = {
  matched: 0,
  diverged: 0,
  unknown: 0,
  floors: [],
  sheets: [],
  notes: [],
  computed_at: null,
  stale: false,
  job: null,
};
const job = (
  status: Api.JobStatus,
  error_message: string | null = null,
): Api.CadMonolithSourceJobRead => ({ job_id: 'j', status, error_message });

const button = (name: string) => screen.findByRole('button', { name });

it('не сравнивали: пустых таблиц нет, сравнение - только по кнопке', async () => {
  const user = userEvent.setup();
  api.readCadMonolithSource.mockResolvedValue({ data: EMPTY });
  api.computeCadMonolithSource.mockResolvedValue({ data: { ...EMPTY, job: job('queued') } });
  api.readCadMonolithSourceJob.mockResolvedValue({ data: job('queued') });
  open();
  const start = await button('Сравнить');
  expect(start).toHaveClass('min-h-[44px]');
  expect(screen.getByText(/ещё не сравнивали/)).toBeVisible();
  expect(screen.queryByText('Этажей для сравнения нет')).toBeNull();
  expect(screen.queryByRole('radiogroup')).toBeNull();
  expect(api.computeCadMonolithSource).not.toHaveBeenCalled();

  await user.click(start);
  expect(await button('В очереди…')).toBeDisabled();
  expect(screen.getByRole('status')).toHaveTextContent('Страницу можно закрыть');
  expect(api.computeCadMonolithSource).toHaveBeenCalledTimes(1);
});

it('сравнили: дата и «Пересчитать», об устаревании ни слова', async () => {
  api.readCadMonolithSource.mockResolvedValue({ data: REPORT });
  open();
  expect(await button('Пересчитать')).toBeEnabled();
  expect(screen.getByText(/^Сравнение .+/)).toBeVisible();
  expect(screen.queryByText(/Устарело/)).toBeNull();
  expect(api.readCadMonolithSourceJob).not.toHaveBeenCalled();
});

it('сравнивать не с чем - причина из отчёта, а не ошибка', async () => {
  const note = 'Разобранных листов КР в расчёте нет: сравнивать не с чем';
  api.readCadMonolithSource.mockResolvedValue({
    data: { ...EMPTY, computed_at: REPORT.computed_at, notes: [note] },
  });
  open();
  expect(await screen.findByText(note)).toBeVisible();
  expect(screen.getByText('Этажей для сравнения нет')).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('устарело: прежний отчёт на экране, отказ постановки назван', async () => {
  const user = userEvent.setup();
  api.readCadMonolithSource.mockResolvedValue({ data: { ...REPORT, stale: true } });
  api.computeCadMonolithSource.mockRejectedValue(new Error('сбой'));
  open();
  expect(await screen.findByText(/Устарело/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Пересчитать' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Сравнение не удалось');
  expect(screen.getByRole('button', { name: 'Повторить' })).toBeEnabled();
  expect(screen.getByText('Этаж 4')).toBeVisible();
});

it('задание отказало: сообщение сервера, прежний отчёт, повтор', async () => {
  const user = userEvent.setup();
  api.readCadMonolithSource.mockResolvedValue({
    data: { ...REPORT, job: job('failed', 'Хранилище файлов недоступно') },
  });
  api.computeCadMonolithSource.mockResolvedValue({ data: { ...REPORT, job: job('running') } });
  api.readCadMonolithSourceJob.mockResolvedValue({ data: job('running') });
  open();
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Сравнение не удалось: Хранилище файлов недоступно',
  );
  expect(screen.getByText('Этаж 4')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Повторить' }));
  expect(await button('Сравниваем…')).toBeDisabled();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('отменённое сравнение названо отменённым', async () => {
  api.readCadMonolithSource.mockResolvedValue({ data: { ...EMPTY, job: job('cancelled') } });
  open();
  expect(await screen.findByRole('alert')).toHaveTextContent('Сравнение отменено.');
});

it('отчёт не загрузился - ошибка с повтором', async () => {
  const user = userEvent.setup();
  api.readCadMonolithSource.mockRejectedValueOnce({ detail: { code: 'STORAGE_UNAVAILABLE' } });
  api.readCadMonolithSource.mockResolvedValue({ data: REPORT });
  open();
  expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось загрузить сравнение');
  await user.click(screen.getByText('Повторить'));
  expect(await screen.findByText('Этаж 4')).toBeVisible();
});

describe('опрос задания', () => {
  beforeEach(() => void vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => void vi.useRealTimers());
  const tick = () => act(() => vi.advanceTimersByTimeAsync(STORED_REPORT_POLL_MS));

  it('возврат во время сравнения: прежний отчёт виден, новый прочитан один раз', async () => {
    api.readCadMonolithSource
      .mockResolvedValueOnce({ data: { ...REPORT, stale: true, job: job('queued') } })
      .mockResolvedValue({ data: { ...REPORT, floors: [floor('Этаж 9')] } });
    api.readCadMonolithSourceJob
      .mockResolvedValueOnce({ data: job('queued') })
      .mockResolvedValueOnce({ data: job('running') })
      .mockResolvedValue({ data: job('succeeded') });
    open();
    expect(await button('В очереди…')).toBeDisabled();
    expect(screen.getByText('Этаж 4')).toBeVisible();
    await tick();
    expect(await button('Сравниваем…')).toBeDisabled();
    expect(api.readCadMonolithSource).toHaveBeenCalledTimes(1);
    await tick();
    expect(await screen.findByText('Этаж 9')).toBeVisible();
    expect(await button('Пересчитать')).toBeEnabled();
    const polls = api.readCadMonolithSourceJob.mock.calls.length;
    await tick();
    await tick();
    expect(api.readCadMonolithSourceJob).toHaveBeenCalledTimes(polls);
    expect(api.readCadMonolithSource).toHaveBeenCalledTimes(2);
    expect(api.computeCadMonolithSource).not.toHaveBeenCalled();
  });

  const refuse = (code: string) => ({ detail: { code } });

  it('готово, а отчёт не перечитался: ошибка с повтором, кнопка свободна', async () => {
    api.readCadMonolithSource
      .mockResolvedValueOnce({ data: { ...REPORT, job: job('running') } })
      .mockRejectedValueOnce(refuse('STORAGE_UNAVAILABLE'))
      .mockResolvedValue({ data: { ...REPORT, floors: [floor('Этаж 9')] } });
    api.readCadMonolithSourceJob.mockResolvedValue({ data: job('succeeded') });
    open();
    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось обновить сравнение');
    expect(await button('Пересчитать')).toBeEnabled();
    expect(screen.queryByText(/Страницу можно закрыть/)).toBeNull();
    expect(screen.getByText('Этаж 4')).toBeVisible();
    await tick();
    expect(api.readCadMonolithSourceJob).toHaveBeenCalledTimes(1);
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(await screen.findByText('Этаж 9')).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it.each(['FEATURE_DISABLED', 'SESSION_EXPIRED', 'PERMISSION_DENIED', 'NOT_FOUND'])(
    'окончательный отказ %s останавливает опрос и назван на экране',
    async (code) => {
      api.readCadMonolithSource
        .mockResolvedValueOnce({ data: { ...REPORT, job: job('running') } })
        .mockRejectedValue(refuse(code));
      api.readCadMonolithSourceJob.mockRejectedValue(refuse(code));
      open();
      expect(await screen.findByRole('alert')).toHaveTextContent(code);
      expect(await button('Пересчитать')).toBeEnabled();
      await tick();
      await tick();
      expect(api.readCadMonolithSourceJob).toHaveBeenCalledTimes(1);
      expect(api.readCadMonolithSource).toHaveBeenCalledTimes(2);
    },
  );

  it('сбой сервера и сети опрос не прерывает', async () => {
    api.readCadMonolithSource
      .mockResolvedValueOnce({ data: { ...REPORT, job: job('running') } })
      .mockResolvedValue({ data: { ...REPORT, floors: [floor('Этаж 9')] } });
    api.readCadMonolithSourceJob
      .mockRejectedValueOnce(refuse('DATABASE_UNAVAILABLE'))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValue({ data: job('succeeded') });
    open();
    await tick();
    expect(await button('Сравниваем…')).toBeDisabled();
    expect(api.readCadMonolithSource).toHaveBeenCalledTimes(1);
    await tick();
    expect(await screen.findByText('Этаж 9')).toBeVisible();
  });
});

it('одну причину на разных листах сводит в одну строку, частые - первыми', () => {
  const unknown = (reason: string) => floor(reason, { outcome: 'unknown', reason });
  expect(
    unknownReasons({
      floors: [
        unknown('На отметке +90,400 листа КР нет'),
        unknown('Не прочитана отметка (КР.pdf, стр. 57)'),
        unknown('Не прочитана отметка (КР.pdf, стр. 58)'),
        floor('Этаж 3'),
      ],
    }),
  ).toEqual([
    ['Не прочитана отметка', 2],
    ['На отметке … листа КР нет', 1],
  ]);
});

it('числа - по-русски, чего нет - прочерк, а не ноль', () => {
  expect([formatArea(null), formatArea(0), formatArea(1260.46).replace(/\s/g, ' ')]).toEqual([
    '—',
    '0,0',
    '1 260,5',
  ]);
  expect([formatMark(null), formatMark(0), formatMark(-3300)]).toEqual(['—', '±0,000', '−3,300']);
});
