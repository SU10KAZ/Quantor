import * as client from '@quantor/api-client';
import type {
  VorElementContribution,
  VorObjectRead,
  VorReadinessRead,
  VorTraceEntryRead,
} from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { vorDocument } from '@/lib/cad/vor-fixtures';
import * as session from '@/lib/session';
import { fillItem, projectVolumes, volumeSource, vorFill } from '@/lib/volumes/fixtures';

import { VolumesScreen } from './VolumesScreen';

/** Готовность ВОР и трассировка на вкладке «Связь с ВОР». Данные синтетические. */

vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams('view=vor') }));

vi.mock('@/lib/session', async (importOriginal) => ({
  ...(await importOriginal<typeof session>()),
  useHasPermission: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readProjectVolumes: vi.fn(),
  readCadFloorStates: vi.fn(),
  readVorFill: vi.fn(),
  readVorAiMap: vi.fn(),
  readVorReadiness: vi.fn(),
  readVorItemTrace: vi.fn(),
  readVorObjectTrace: vi.fn(),
  exportVorFill: vi.fn(),
  listCadVorDocuments: vi.fn(),
  listCadVorLinks: vi.fn(),
  listRevisionSheets: vi.fn(),
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;
const refuse = () => Promise.reject({ detail: { code: 'STORAGE_UNAVAILABLE' } }) as never;

const KR_KEY = 'kr|wall|200|B30';
const DOOR_KEY = 'door||900x2100';
const GUID = '0abcdefghijklmnopqrstu';

const object = (patch: Partial<VorObjectRead> & { readonly group_key: string }): VorObjectRead => ({
  kind: 'construction',
  title: 'Кладка, 200 мм',
  quantities: [{ unit: 'm3', value: 86.1 }],
  incomplete: false,
  sources: [volumeSource()],
  split: {
    accepted: [{ unit: 'm3', value: 86.1 }],
    accepted_incomplete: false,
    review: [],
    review_incomplete: false,
  },
  ...patch,
});

const masonry = object({ group_key: 'masonry|200|' });
const concrete = object({
  group_key: KR_KEY,
  kind: 'kr_monolith',
  title: 'КР · Стены, 200 мм',
  discipline: 'KR',
  verification_status: 'hold_do_not_guess',
});
const door = object({
  group_key: DOOR_KEY,
  kind: 'door',
  title: 'Дверь 900 x 2100 мм',
  verification_status: 'assumed',
});
const roof = object({
  group_key: 'roof|aa',
  kind: 'roof',
  title: 'Кровля, ковёр',
  incomplete: true,
});

const fill = () =>
  vorFill({
    items: [fillItem({ id: 'a' }), fillItem({ id: 'b', group_keys: [KR_KEY] })],
    objects: [masonry, concrete, door, roof],
    unlinked: [door, roof],
  });

const readiness = (patch: Partial<VorReadinessRead> = {}): VorReadinessRead => ({
  total_objects: 29,
  by_status: {
    verified: 11,
    assumed: 7,
    review_pending: 5,
    incomplete: 3,
    clash_open: 2,
    hold_do_not_guess: 1,
  },
  by_flag: {},
  kr_ar_conflicts: 1,
  suppressed_ar_count: 4,
  unlinked_objects: 2,
  double_allocation_count: 0,
  ...patch,
});

const entry = (
  patch: Partial<Omit<VorTraceEntryRead, 'contribution'>> = {},
  part: Partial<VorElementContribution> = {},
): VorTraceEntryRead => ({
  group_key: 'masonry|200|',
  kind: 'construction',
  title: 'Кладка, 200 мм',
  verification_status: 'verified',
  ...patch,
  contribution: { element_id: 'e1', discipline: 'AR', ...part },
});

const located = entry(
  { title: 'Стена в споре', verification_status: 'hold_do_not_guess' },
  {
    revision_id: 'r1',
    job_id: 'j1',
    page_index: 17,
    view: 1,
    sheet_label: 'АР1.1, лист 18',
    storey_label: '5 этаж',
    elevation_mm: 12300,
    axes_label: 'А–Б / 1–2',
    global_id: GUID,
    source_authority: 'conflict_hold',
    resolution_source: 'rule_derived',
    completeness_flags: ['kr_ar_conflict'],
    quantities: [{ unit: 'm3', value: 2.5 }],
  },
);
const clashing = entry(
  { title: 'Стена с коллизией', verification_status: 'clash_open' },
  { clash_fingerprints: ['f1', 'f2'], max_clash_severity: 'blocker', open_remark_ids: ['m1'] },
);
const assumed = entry(
  { title: 'Стена с допущением', verification_status: 'assumed' },
  { assumption_ids: ['A-17'], resolution_source: 'skill_assumption' },
);

const mount = () =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        })
      }
    >
      <VolumesScreen projectId="p1" />
    </QueryClientProvider>,
  );

const findBar = () => screen.findByRole('region', { name: 'Готовность к выгрузке' });
const counter = (bar: HTMLElement, label: string) =>
  within(bar).getByText(label, { selector: 'dt' }).nextElementSibling;

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, '', '/projects/p1/vor?view=vor');
  vi.mocked(session.useHasPermission).mockReturnValue(true);
  vi.mocked(client.readProjectVolumes).mockReturnValue(ok(projectVolumes()));
  vi.mocked(client.readCadFloorStates).mockReturnValue(ok({ sheets_review: 0, next_review: null }));
  vi.mocked(client.readVorFill).mockReturnValue(ok(fill()));
  vi.mocked(client.readVorAiMap).mockReturnValue(new Promise(() => undefined) as never);
  vi.mocked(client.readVorReadiness).mockReturnValue(ok(readiness()));
  vi.mocked(client.readVorItemTrace).mockImplementation((options) => {
    const offset = options.query?.offset ?? 0;
    const entries =
      offset === 0 ? [located, clashing, assumed] : [entry({ title: 'Стена второй страницы' })];
    return ok({ entries, total: 120, offset, limit: 50 });
  });
  vi.mocked(client.readVorObjectTrace).mockReturnValue(
    ok({ entries: [entry({ title: 'Дверь на этаже' })], total: 1, offset: 0, limit: 50 }),
  );
  vi.mocked(client.listCadVorDocuments).mockReturnValue(ok([vorDocument()]));
  vi.mocked(client.listCadVorLinks).mockReturnValue(ok([]));
  vi.mocked(client.listRevisionSheets).mockReturnValue(ok({ items: [] }));
});

describe('готовность к выгрузке', () => {
  it('счётчики по статусам и АР, заменённое КР', async () => {
    mount();
    const bar = await findBar();
    await within(bar).findByLabelText('Счётчики готовности');
    expect(counter(bar, 'Подтверждено')).toHaveTextContent('11');
    expect(counter(bar, 'С допущением')).toHaveTextContent('7');
    expect(counter(bar, 'На проверке')).toHaveTextContent('5');
    expect(counter(bar, 'Неполно')).toHaveTextContent('3');
    expect(counter(bar, 'Коллизии')).toHaveTextContent('2');
    expect(counter(bar, 'HOLD')).toHaveTextContent('1');
    expect(counter(bar, 'АР заменено КР')).toHaveTextContent('4');
  });

  it('незакрытые вопросы названы, черновик скачать можно', async () => {
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => undefined);
    vi.mocked(client.exportVorFill).mockReturnValue(
      ok({ file_name: 'ВОР.xlsx', size: 1, created_at: '', download_url: '/files/1' }),
    );
    const user = userEvent.setup();
    mount();
    const bar = await findBar();
    expect(
      await within(bar).findByText('Заблокировано, источник не доказан (HOLD): 1'),
    ).toBeInTheDocument();
    expect(within(bar).getByText('Спорно, открыты коллизии: 2')).toBeInTheDocument();
    expect(within(bar).getByText('Неполно, не хватает величин: 3')).toBeInTheDocument();
    expect(within(bar).queryByText(/Риск двойного учёта/)).toBeNull();
    // В строках сравнения отмечен один HOLD из трёх спорных объектов.
    expect(within(bar).getByText(/не видит объектов: 2/)).toBeInTheDocument();
    const button = within(bar).getByRole('button', { name: 'Скачать черновик XLSX' });
    expect(button).toBeEnabled();
    await user.click(button);
    await waitFor(() => expect(client.exportVorFill).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    click.mockRestore();
  });

  it('готовность не посчитана: таблица, фильтры и черновик на месте', async () => {
    vi.mocked(client.readVorReadiness).mockImplementation(refuse);
    mount();
    const bar = await findBar();
    expect(await within(bar).findByText(/Готовность к выгрузке не посчитана/)).toBeInTheDocument();
    expect(within(bar).getByRole('button', { name: 'Скачать черновик XLSX' })).toBeEnabled();
    expect(screen.getByText('Позиция a')).toBeInTheDocument();
    expect(screen.getByText('Дверь 900 x 2100 мм')).toBeInTheDocument();
  });
});

describe('фильтры таблицы', () => {
  it('контур: КР, АР и всё', async () => {
    const user = userEvent.setup();
    mount();
    const contour = within(await findBar()).getByRole('group', { name: 'Контур' });
    await user.click(within(contour).getByRole('button', { name: 'КР' }));
    expect(screen.getByText('Позиция b')).toBeInTheDocument();
    expect(screen.queryByText('Позиция a')).toBeNull();
    expect(screen.queryByText('Дверь 900 x 2100 мм')).toBeNull();
    await user.click(within(contour).getByRole('button', { name: 'АР' }));
    expect(screen.getByText('Позиция a')).toBeInTheDocument();
    expect(screen.queryByText('Позиция b')).toBeNull();
    await user.click(within(contour).getByRole('button', { name: 'Всё' }));
    expect(screen.getByText('Позиция b')).toBeInTheDocument();
    expect(screen.getByText('Дверь 900 x 2100 мм')).toBeInTheDocument();
  });

  it('статус и домен, затем сброс', async () => {
    const user = userEvent.setup();
    mount();
    const bar = await findBar();
    await user.selectOptions(within(bar).getByLabelText('Статус проверки'), 'HOLD');
    expect(screen.getByText('Позиция b')).toBeInTheDocument();
    expect(screen.queryByText('Позиция a')).toBeNull();
    await user.click(within(bar).getByRole('button', { name: 'Сбросить фильтры' }));
    await user.selectOptions(within(bar).getByLabelText('Домен'), 'Двери');
    expect(within(bar).getByText(/Показано позиций: 0 из 2/)).toHaveTextContent('1 из 2');
    const items = screen.getByRole('region', { name: 'Позиции ВОР' });
    expect(items).toHaveTextContent('По фильтрам ничего не нашлось');
    expect(screen.getByText('Дверь 900 x 2100 мм')).toBeInTheDocument();
    expect(screen.queryByText('Кровля, ковёр')).toBeNull();
    await user.click(within(bar).getByRole('button', { name: 'Сбросить фильтры' }));
    expect(screen.getByText('Позиция a')).toBeInTheDocument();
    expect(screen.getByText('Кровля, ковёр')).toBeInTheDocument();
  });

  it('«Только подтверждённые» меняет таблицу, а не выгрузку', async () => {
    const user = userEvent.setup();
    mount();
    const bar = await findBar();
    await user.click(within(bar).getByLabelText('Только подтверждённые'));
    expect(screen.getByText('Позиция a')).toBeInTheDocument();
    expect(screen.queryByText('Позиция b')).toBeNull();
    expect(screen.queryByText('Дверь 900 x 2100 мм')).toBeNull();
    expect(within(bar).getByLabelText('Статус проверки')).toBeDisabled();
    expect(within(bar).getByText(/в Excel попадут все позиции/)).toBeInTheDocument();
  });
});

describe('трассировка', () => {
  const openItem = async () => {
    const user = userEvent.setup();
    mount();
    await user.click(await screen.findByRole('button', { name: 'Трассировка: Позиция a' }));
    const dialog = await screen.findByRole('dialog', { name: 'Трассировка строки ВОР' });
    await within(dialog).findByText('Стена в споре');
    return { user, dialog };
  };

  it('до открытия запроса нет, после - первая страница позиции', async () => {
    const user = userEvent.setup();
    mount();
    const button = await screen.findByRole('button', { name: 'Трассировка: Позиция a' });
    await within(await findBar()).findByLabelText('Счётчики готовности');
    expect(client.readVorItemTrace).not.toHaveBeenCalled();
    expect(client.readVorObjectTrace).not.toHaveBeenCalled();
    await user.click(button);
    await waitFor(() => expect(client.readVorItemTrace).toHaveBeenCalledTimes(1));
    expect(vi.mocked(client.readVorItemTrace).mock.calls[0]?.[0]).toMatchObject({
      path: { project_id: 'p1', vor_item_id: 'a' },
      query: { limit: 50, offset: 0 },
    });
    expect(client.readVorObjectTrace).not.toHaveBeenCalled();
  });

  it('объект без связи читается по ключу группы', async () => {
    const user = userEvent.setup();
    mount();
    await user.click(
      await screen.findByRole('button', { name: 'Трассировка: Дверь 900 x 2100 мм' }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Трассировка объекта' });
    expect(await within(dialog).findByText('Дверь на этаже')).toBeInTheDocument();
    expect(vi.mocked(client.readVorObjectTrace).mock.calls[0]?.[0]?.path).toEqual({
      project_id: 'p1',
      group_key: DOOR_KEY,
    });
    expect(client.readVorItemTrace).not.toHaveBeenCalled();
  });

  it('цепочка: место, лист, вклад, источник и статусы', async () => {
    const { dialog } = await openItem();
    const first = within(dialog).getByText('Стена в споре').closest('li');
    if (first === null) throw new Error('записи нет');
    expect(first).toHaveTextContent('5 этаж · отм. +12,300 · оси А–Б / 1–2');
    expect(first).toHaveTextContent('2,5 м³');
    expect(first).toHaveTextContent('КР и АР противоречат друг другу');
    expect(first).toHaveTextContent('выведено правилом');
    expect(within(first).getByText('HOLD')).toBeInTheDocument();
    expect(
      within(first).getByRole('link', { name: 'АР1.1, лист 18' }).getAttribute('href'),
    ).toContain('/projects/p1/workspace?revision=r1&page=18');

    const second = within(dialog).getByText('Стена с коллизией').closest('li');
    expect(second).toHaveTextContent('Коллизии:2, худшая критическая');
    expect(second).toHaveTextContent('Открытые замечания:1');
    expect(second).toHaveTextContent('этаж не определён');
    expect(second).toHaveTextContent('адреса на чертеже нет');
    expect(within(dialog).getByText('Коллизия')).toBeInTheDocument();

    const third = within(dialog).getByText('Стена с допущением').closest('li');
    expect(third).toHaveTextContent('A-17');
    expect(within(dialog).getByText('Допущение')).toBeInTheDocument();
  });

  it('страницы: «Далее» и «Назад»', async () => {
    const { user, dialog } = await openItem();
    expect(within(dialog).getByText('1–3 из 120')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Назад' })).toBeDisabled();
    await user.click(within(dialog).getByRole('button', { name: 'Далее' }));
    expect(await within(dialog).findByText('Стена второй страницы')).toBeInTheDocument();
    expect(vi.mocked(client.readVorItemTrace).mock.lastCall?.[0]?.query).toEqual({
      limit: 50,
      offset: 50,
    });
    await user.click(within(dialog).getByRole('button', { name: 'Назад' }));
    expect(await within(dialog).findByText('Стена в споре')).toBeInTheDocument();
  });

  it('GlobalId копируется, отказ буфера назван', async () => {
    const { user, dialog } = await openItem();
    // После `userEvent.setup()`: он ставит в jsdom свой буфер обмена.
    const write = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValueOnce(undefined);
    const button = within(dialog).getByRole('button', { name: `Копировать GlobalId ${GUID}` });
    await user.click(button);
    expect(write).toHaveBeenCalledWith(GUID);
    expect(await within(dialog).findByText('Скопировано')).toBeInTheDocument();
    write.mockRejectedValueOnce(new Error('нет доступа'));
    await user.click(button);
    expect(await within(dialog).findByText(/Не удалось скопировать/)).toBeInTheDocument();
    write.mockRestore();
  });

  it('трассировка не загрузилась - ошибка с повтором', async () => {
    vi.mocked(client.readVorItemTrace).mockImplementationOnce(refuse);
    const user = userEvent.setup();
    mount();
    await user.click(await screen.findByRole('button', { name: 'Трассировка: Позиция a' }));
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText('Трассировка не загрузилась')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Повторить' }));
    expect(await within(dialog).findByText('Стена в споре')).toBeInTheDocument();
  });
});
