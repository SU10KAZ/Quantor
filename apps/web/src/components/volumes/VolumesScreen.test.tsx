import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { vorDocument } from '@/lib/cad/vor-fixtures';
import * as session from '@/lib/session';
import {
  fillItem,
  floorPart,
  projectVolumes,
  volumeGroup,
  volumeObject,
  volumeSource,
  vorFill,
} from '@/lib/volumes/fixtures';

import { VolumesScreen } from './VolumesScreen';

vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams() }));

vi.mock('@/lib/session', async (importOriginal) => ({
  ...(await importOriginal<typeof session>()),
  useHasPermission: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readProjectVolumes: vi.fn(),
  computeProjectVolumes: vi.fn(),
  readCadFloorStates: vi.fn(),
  readVorFill: vi.fn(),
  exportVorFill: vi.fn(),
  listCadVorDocuments: vi.fn(),
  listCadVorLinks: vi.fn(),
  listCadVorItems: vi.fn(),
  suggestCadVorItems: vi.fn(),
  listRevisionSheets: vi.fn(),
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;
const refuse = () => Promise.reject({ detail: { code: 'STORAGE_UNAVAILABLE' } }) as never;

const wide = (matches: boolean) =>
  vi.stubGlobal(
    'matchMedia',
    vi.fn(() => ({ matches, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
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

const primaries = () =>
  screen.getAllByRole('button').filter((button) => button.className.includes('bg-accent text-'));

const rowOf = async (name: string) => {
  const button = await screen.findByRole('button', { name });
  const row = button.closest('tr');
  if (row === null) throw new Error(`нет строки «${name}»`);
  return { button, row };
};

beforeEach(() => {
  vi.resetAllMocks();
  wide(true);
  window.history.replaceState(null, '', '/projects/p1/vor');
  vi.mocked(session.useHasPermission).mockReturnValue(true);
  vi.mocked(client.readProjectVolumes).mockReturnValue(ok(projectVolumes()));
  vi.mocked(client.readCadFloorStates).mockReturnValue(ok({ sheets_review: 0, next_review: null }));
  vi.mocked(client.listCadVorDocuments).mockReturnValue(ok([vorDocument()]));
  vi.mocked(client.readVorFill).mockReturnValue(ok(vorFill()));
  vi.mocked(client.listCadVorLinks).mockReturnValue(ok([]));
  vi.mocked(client.listCadVorItems).mockReturnValue(ok({ total: 0, items: [] }));
  vi.mocked(client.suggestCadVorItems).mockReturnValue(ok([]));
  vi.mocked(client.listRevisionSheets).mockReturnValue(ok({ items: [] }));
});

describe('таблица по конструкциям', () => {
  it('принятое и непроверенное врозь, разница ждёт приёмки', async () => {
    mount();
    const { row } = await rowOf('Кладка, 200 мм');
    expect(row).toHaveTextContent('57,4');
    expect(row).toHaveTextContent('28,7');
    await waitFor(() => expect(row).toHaveTextContent('90,0'));
    expect(within(row).getByText('ждёт приёмки')).toBeInTheDocument();
    expect(row).not.toHaveTextContent('−3,9');
  });

  it('всё принято - разница готовым числом сервера', async () => {
    const accepted = volumeObject({
      sources: [volumeSource({ quantities: [{ unit: 'm3', value: 86.1 }] })],
      split: {
        accepted: [{ unit: 'm3', value: 86.1 }],
        accepted_incomplete: false,
        review: [],
        review_incomplete: false,
      },
    });
    vi.mocked(client.readProjectVolumes).mockReturnValue(
      ok(projectVolumes({ groups: [volumeGroup({ objects: [accepted] })] })),
    );
    mount();
    const { row } = await rowOf('Кладка, 200 мм');
    expect(await within(row).findByText('−3,9')).toBeInTheDocument();
    expect(within(row).getByText('—')).toBeInTheDocument();
  });

  it('этаж под строкой: первые четыре, остальные по кнопке; лист - ссылкой с конструкцией', async () => {
    const floors = [1, 2, 3, 4, 5, 6].map((floor) => floorPart(floor, floor));
    const object = volumeObject({ sources: [volumeSource({ floors })] });
    vi.mocked(client.readProjectVolumes).mockReturnValue(
      ok(projectVolumes({ groups: [volumeGroup({ objects: [object] })] })),
    );
    const user = userEvent.setup();
    mount();
    const { button } = await rowOf('Кладка, 200 мм');
    expect(button).toHaveAttribute('aria-expanded', 'false');
    await user.click(button);
    expect(screen.getByText('6 этаж')).toBeInTheDocument();
    expect(screen.queryByText('2 этаж')).toBeNull();
    const [link] = screen.getAllByRole('link', { name: 'АР1.1, лист 18' });
    expect(link).toHaveAttribute(
      'href',
      '/projects/p1/workspace?revision=r1&page=18&tab=cad&job=j1&view=1&side=constructions&group=masonry%7C200%7C',
    );
    await user.click(screen.getByRole('button', { name: 'Ещё 2 этажа' }));
    expect(screen.getByText('1 этаж')).toBeInTheDocument();
  });

  it('вид не посчитан - «нет данных» с причиной, а не 0', async () => {
    const door = volumeGroup({
      kind: 'door',
      title: 'Двери',
      quantities: [],
      objects: [],
      split: null,
      unavailable: 'на листах нет дверных проёмов',
    });
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(projectVolumes({ groups: [door] })));
    mount();
    expect(
      await screen.findByText('нет данных: на листах нет дверных проёмов'),
    ).toBeInTheDocument();
  });

  it('позиция на две конструкции: число ВОР не повторяется, ведёт в «Связь с ВОР»', async () => {
    const shared = fillItem({ id: 'a', group_keys: ['masonry|200|', 'masonry|250|'] });
    vi.mocked(client.readVorFill).mockReturnValue(ok(vorFill({ items: [shared] })));
    const user = userEvent.setup();
    mount();
    const { row } = await rowOf('Кладка, 200 мм');
    expect(await within(row).findByText('общая позиция')).toBeInTheDocument();
    expect(row).not.toHaveTextContent('90,0');
    await user.click(within(row).getByRole('button', { name: 'смотреть связь' }));
    expect(await screen.findByRole('region', { name: 'Позиции ВОР' })).toBeInTheDocument();
    expect(window.location.search).toBe('?view=vor');
  });

  it('сравнение не загрузилось: объёмы на месте, ошибка с повтором', async () => {
    vi.mocked(client.readVorFill).mockImplementation(refuse);
    mount();
    const { row } = await rowOf('Кладка, 200 мм');
    expect(await screen.findByText(/Сравнение с ВОР не загрузилось/)).toBeInTheDocument();
    expect(row).toHaveTextContent('57,4');
    expect(row).toHaveTextContent('не загрузилось');
  });
});

describe('ответ не пришёл', () => {
  it('связи не прочитаны: «Связать» нет, ошибка с повтором', async () => {
    vi.mocked(client.listCadVorLinks).mockImplementationOnce(refuse);
    const user = userEvent.setup();
    mount();
    await user.click((await rowOf('Кладка, 200 мм')).button);
    expect(await screen.findByText(/Связи с ВОР не прочитаны/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Изменить связь с ВОР' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(
      (await screen.findAllByRole('button', { name: 'Изменить связь с ВОР' })).length,
    ).toBeGreaterThan(0);
  });

  it('этажи не прочитаны: корпуса не складываются, вместо таблицы ошибка', async () => {
    vi.mocked(client.readCadFloorStates).mockImplementationOnce(refuse);
    const user = userEvent.setup();
    mount();
    await rowOf('Кладка, 200 мм');
    await user.click(screen.getByRole('button', { name: 'По этажам' }));
    expect(await screen.findByText('Не удалось прочитать этажи')).toBeInTheDocument();
    expect(screen.queryByRole('table')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    expect(await screen.findByRole('table', { name: 'Объёмы по этажам' })).toBeInTheDocument();
  });
});

describe('откуда число', () => {
  it('широкий экран: панель рядом, состояние листа и переход', async () => {
    const user = userEvent.setup();
    mount();
    await user.click((await rowOf('Кладка, 200 мм')).button);
    await user.click(screen.getByRole('button', { name: /16 этаж/ }));
    const panel = screen.getByRole('complementary', { name: /^Откуда / });
    expect(within(panel).getByRole('heading')).toHaveTextContent('Откуда 28,7 м³');
    expect(panel).toHaveTextContent('Кладка, 200 мм, 16 этаж');
    expect(within(panel).getByText('Проверить')).toBeInTheDocument();
    expect(within(panel).getByRole('link', { name: 'Открыть на листе' })).toHaveAttribute(
      'href',
      expect.stringContaining('group=masonry%7C200%7C'),
    );
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('узкий экран: окно', async () => {
    wide(false);
    const user = userEvent.setup();
    mount();
    await user.click((await rowOf('Кладка, 200 мм')).button);
    await user.click(screen.getByRole('button', { name: /15 этаж/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Откуда 28,7 м³' });
    // Лист на два этажа: видно и вклад этажа, и весь лист.
    expect(dialog).toHaveTextContent('Этажи листа, 2');
    expect(dialog).toHaveTextContent('57,4 м³');
  });
});

describe('по этажам', () => {
  it('этаж, конструкции с него; листы без этажа - отдельной строкой', async () => {
    const object = volumeObject({
      sources: [volumeSource(), volumeSource({ page_index: 3, floors: [] })],
    });
    vi.mocked(client.readProjectVolumes).mockReturnValue(
      ok(projectVolumes({ groups: [volumeGroup({ objects: [object] })] })),
    );
    const user = userEvent.setup();
    mount();
    await rowOf('Кладка, 200 мм');
    await user.click(screen.getByRole('button', { name: 'По этажам' }));
    const table = screen.getByRole('table', { name: 'Объёмы по этажам' });
    expect(within(table).getByRole('button', { name: /16 этаж/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(within(table).getByRole('button', { name: /Без этажа/ })).toBeInTheDocument();
    expect(within(table).queryByText('ВОР Заказчика')).toBeNull();
    expect(window.location.search).toBe('?view=floors');
  });
});

describe('действия', () => {
  it('объёмов нет: главная кнопка одна - «Посчитать объёмы»', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(
      ok(projectVolumes({ computed_at: null, groups: [] })),
    );
    mount();
    await screen.findByRole('button', { name: 'Заменить ВОР' });
    expect(primaries().map((button) => button.textContent)).toEqual(['Посчитать объёмы']);
  });

  it('ВОР нет: главная - «Загрузить ВОР», Excel нет, колонок ВОР нет, сравнение не читается', async () => {
    vi.mocked(client.listCadVorDocuments).mockReturnValue(ok([]));
    mount();
    await rowOf('Кладка, 200 мм');
    await waitFor(() =>
      expect(primaries().map((button) => button.textContent)).toEqual(['Загрузить ВОР']),
    );
    expect(screen.queryByRole('button', { name: 'Скачать Excel' })).toBeNull();
    expect(screen.queryByText('Quantor − ВОР')).toBeNull();
    expect(client.readVorFill).not.toHaveBeenCalled();
  });

  it('«Скачать Excel»: сервер собирает файл, скачивание начинается само, ссылка остаётся', async () => {
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => undefined);
    vi.mocked(client.exportVorFill).mockReturnValue(
      ok({
        file_name: 'ВОР_Quantor.xlsx',
        size: 10,
        created_at: '2026-11-25T10:00:00Z',
        download_url: '/api/v1/projects/p1/vor/fill/files/20261125T100000Z',
      }),
    );
    const user = userEvent.setup();
    mount();
    const button = await screen.findByRole('button', { name: 'Скачать Excel' });
    await waitFor(() => expect(primaries()).toEqual([button]));
    await user.click(button);
    const link = await screen.findByRole('link', { name: 'Скачать ВОР_Quantor.xlsx' });
    expect(link.getAttribute('href')).toContain('/vor/fill/files/20261125T100000Z');
    expect(client.exportVorFill).toHaveBeenCalledTimes(1);
    expect(click).toHaveBeenCalledTimes(1);
    click.mockRestore();
  });

  it('без права загрузки: кнопок ВОР и связи нет, написано почему', async () => {
    vi.mocked(session.useHasPermission).mockReturnValue(false);
    const user = userEvent.setup();
    mount();
    expect(await screen.findByText(/может сотрудник с правом загрузки/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /ВОР$/ })).toHaveTextContent('Связь с ВОР');
    expect(screen.queryByRole('button', { name: 'Скачать Excel' })).toBeNull();
    await user.click((await rowOf('Кладка, 200 мм')).button);
    expect(screen.queryByRole('button', { name: /связь с ВОР/ })).toBeNull();
  });

  it('непринятые листы - тихая ссылка на первый из них', async () => {
    vi.mocked(client.readCadFloorStates).mockReturnValue(
      ok({ sheets_review: 4, next_review: { revision_id: 'r9', page_index: 2 } }),
    );
    mount();
    expect(await screen.findByRole('link', { name: 'Проверить листы, 4' })).toHaveAttribute(
      'href',
      '/projects/p1/workspace?revision=r9&page=3&tab=cad',
    );
  });

  it('старый итог: принятое не выдумано, предложен пересчёт', async () => {
    const old = volumeGroup({ split: null, objects: [volumeObject({ split: null })] });
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(projectVolumes({ groups: [old] })));
    vi.mocked(client.computeProjectVolumes).mockReturnValue(ok(projectVolumes()));
    const user = userEvent.setup();
    mount();
    const { row } = await rowOf('Кладка, 200 мм');
    expect(row).toHaveTextContent('принятое не отделено');
    expect(screen.getByRole('status')).toHaveTextContent(
      'Пересчитайте объёмы, чтобы увидеть принятое отдельно',
    );
    await user.click(screen.getByRole('button', { name: 'Пересчитать' }));
    await waitFor(() => expect(screen.queryByText('принятое не отделено')).toBeNull());
    expect(client.computeProjectVolumes).toHaveBeenCalledTimes(1);
  });

  it('листы изменились - «Есть новые листы»', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(ok(projectVolumes({ stale: true })));
    mount();
    expect(await screen.findByText('Есть новые листы')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Пересчитать' })).toBeEnabled();
  });

  it('связать строку: окно открывается с уже связанными позициями', async () => {
    vi.mocked(client.listCadVorLinks).mockReturnValue(
      ok([
        { id: 'l1', group_key: 'masonry|200|', item: fillItem({ id: 'a' }).item, created_at: '' },
      ]),
    );
    const user = userEvent.setup();
    mount();
    await user.click((await rowOf('Кладка, 200 мм')).button);
    await user.click(await screen.findByRole('button', { name: 'Изменить связь с ВОР' }));
    const dialog = await screen.findByRole('dialog', { name: 'Связать со строками ВОР' });
    expect(dialog).toHaveTextContent('Выбрано строк: 1');
  });
});

describe('общая позиция и сумма этажа', () => {
  const second = volumeObject({ group_key: 'masonry|100|', title: 'Кладка, 100 мм' });

  it('число ВОР не повторяется по строкам, разница - у позиции в раскрытии', async () => {
    vi.mocked(client.readProjectVolumes).mockReturnValue(
      ok(projectVolumes({ groups: [volumeGroup({ objects: [volumeObject(), second] })] })),
    );
    vi.mocked(client.readVorFill).mockReturnValue(
      ok(vorFill({ items: [fillItem({ id: 'a', group_keys: ['masonry|200|', 'masonry|100|'] })] })),
    );
    const user = userEvent.setup();
    mount();
    const { button, row } = await rowOf('Кладка, 200 мм');
    expect(await within(row).findByText('общая позиция с «Кладка, 100 мм»')).toBeInTheDocument();
    expect(row).not.toHaveTextContent('90');
    expect((await rowOf('Кладка, 100 мм')).row).toHaveTextContent('с «Кладка, 200 мм»');
    await user.click(button);
    expect(screen.getByText(/Quantor − ВОР по позиции: −3,9/)).toBeInTheDocument();
  });

  it('этаж с двух листов: сумма и вклад каждого листа', async () => {
    const object = volumeObject({
      sources: [
        volumeSource({ label: 'АР1.1, лист 5', page_index: 4, floors: [floorPart(3, 5)] }),
        volumeSource({ label: 'АР1.1, лист 6', page_index: 5, floors: [floorPart(3, 7)] }),
      ],
    });
    vi.mocked(client.readProjectVolumes).mockReturnValue(
      ok(projectVolumes({ groups: [volumeGroup({ objects: [object] })] })),
    );
    const user = userEvent.setup();
    mount();
    await user.click(await screen.findByRole('button', { name: 'По этажам' }));
    const sum = (await screen.findByRole('rowheader', { name: 'Кладка, 200 мм' })).closest('tr');
    expect(sum).toHaveTextContent('12,0');
    expect(sum).toHaveTextContent('2 листа');
    expect(screen.getByRole('button', { name: /АР1.1, лист 5/ })).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'Открыть лист' })).toHaveLength(2);
  });
});
