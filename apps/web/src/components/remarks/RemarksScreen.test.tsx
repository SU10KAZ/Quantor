import type { CadRemarkListItem } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useSyncExternalStore } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type * as queries from '@/lib/queries';
import { remarkItem } from '@/lib/cad/remark-test-data';

import { RemarksScreen } from './RemarksScreen';

const api = vi.hoisted(() => ({
  listCadProjectRemarks: vi.fn(),
  listCadRemarkEvents: vi.fn(),
  listCadRemarkAssignees: vi.fn(),
  actOnCadRemark: vi.fn(),
  exportCadProjectRemarks: vi.fn(),
}));

const state = vi.hoisted(() => ({
  url: '',
  pushed: [] as string[],
  listeners: new Set<() => void>(),
  canRemark: true,
  cad: true,
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...api,
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({
    push: (href: string) => {
      state.pushed.push(href);
      state.url = href.split('?')[1] ?? '';
      state.listeners.forEach((listener) => listener());
    },
  }),
  usePathname: () => '/projects/p1/remarks',
  useSearchParams: () => {
    const url = useSyncExternalStore(
      (listener) => {
        state.listeners.add(listener);
        return () => state.listeners.delete(listener);
      },
      () => state.url,
    );
    return new URLSearchParams(url);
  },
}));

vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof queries>()),
  useMeta: () => ({ isSuccess: true }),
  useFeatures: () => ({ 'cad.export': state.cad }),
  useProject: () => ({ data: { name: 'Объект' } }),
  useSheets: () => ({ isPending: false, data: { items: [{ page_index: 4 }] } }),
}));

vi.mock('@/lib/session', () => ({
  useHasPermission: () => state.canRemark,
  useSession: () => ({ data: { user: { id: 'u-me' } } }),
}));

vi.mock('@/components/ui/ThemeToggle', () => ({ ThemeToggle: () => null }));

const OPEN = remarkItem({
  remark_key: 'open',
  comment: 'Открытое замечание',
  assignee: { id: 'u-me', name: 'Пётр' },
  comments_count: 2,
});
const FIXED = remarkItem({
  remark_key: 'fixed',
  comment: 'Исправленное замечание',
  fixed_at: '2026-12-02T10:00:00Z',
  fixed_by_name: 'Пётр',
});
const CLOSED = remarkItem({
  remark_key: 'closed',
  comment: 'Закрытое замечание',
  status: 'resolved',
});

const listOf = (items: CadRemarkListItem[]) => ({
  data: {
    items,
    counts: {
      open: items.filter((i) => i.status === 'open' && !i.fixed_at).length,
      fixed: items.filter((i) => i.fixed_at).length,
      closed: items.filter((i) => i.status === 'resolved').length,
      mine_open: items.filter((i) => i.assignee?.id === 'u-me').length,
    },
  },
});

const mount = () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <RemarksScreen projectId="p1" />
    </QueryClientProvider>,
  );
};

const openCard = async (text: string) => {
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: new RegExp(text) }));
  return { user, card: screen.getByRole('article', { name: 'Замечание' }) };
};

beforeEach(() => {
  vi.clearAllMocks();
  state.url = '';
  state.pushed = [];
  state.canRemark = true;
  state.cad = true;
  api.listCadProjectRemarks.mockResolvedValue(listOf([OPEN, FIXED, CLOSED]));
  api.listCadRemarkEvents.mockResolvedValue({ data: [] });
  api.listCadRemarkAssignees.mockResolvedValue({ data: [{ id: 'u-2', name: 'Иван' }] });
  api.actOnCadRemark.mockResolvedValue({ data: OPEN });
});

describe('страница «Замечания»', () => {
  it('фильтры с числами, выбор фильтра и замечания - в адресе', async () => {
    mount();
    const user = userEvent.setup();
    const filters = await screen.findByRole('group', { name: 'Фильтр замечаний' });
    await waitFor(() =>
      expect(
        within(filters)
          .getAllByRole('button')
          .map((button) => button.textContent),
      ).toEqual(['Открытые 1', 'Мне 1', 'Сверить 1', 'Закрытые 1']),
    );
    expect(screen.getByText('Открытое замечание')).toBeInTheDocument();
    expect(screen.queryByText('Исправленное замечание')).toBeNull();
    expect(screen.getByText('Ответов: 2')).toBeInTheDocument();
    expect(state.pushed).toEqual([]);

    await user.click(within(filters).getByRole('button', { name: 'Сверить 1' }));
    expect(state.pushed).toEqual(['/projects/p1/remarks?filter=check']);
    await user.click(screen.getByRole('button', { name: /Исправленное замечание/ }));
    expect(state.pushed.at(-1)).toBe('/projects/p1/remarks?filter=check&remark=r1%3Afixed');
    await user.click(screen.getByRole('button', { name: 'К списку' }));
    expect(state.pushed.at(-1)).toBe('/projects/p1/remarks?filter=check');
  });

  it('открытых нет, есть что сверить - по умолчанию «Сверить»', async () => {
    api.listCadProjectRemarks.mockResolvedValue(listOf([FIXED, CLOSED]));
    mount();
    expect(await screen.findByText('Исправленное замечание')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Сверить 1' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('поиск с крестиком', async () => {
    mount();
    const user = userEvent.setup();
    const field = await screen.findByRole('searchbox', { name: 'Поиск замечаний' });
    await user.type(field, 'лестница');
    expect(screen.getByText('По этому фильтру замечаний нет.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Очистить: Поиск замечаний' }));
    expect(screen.getByText('Открытое замечание')).toBeInTheDocument();
  });

  it('открытое: «Исправлено» уносит текст ответа и очищает поле', async () => {
    mount();
    const { user, card } = await openCard('Открытое замечание');
    const field = within(card).getByRole('textbox', { name: 'Ответ' });
    expect(within(card).queryByRole('button', { name: 'Осталось' })).toBeNull();
    await user.type(field, '  добавил стену  ');
    await user.click(within(card).getByRole('button', { name: 'Исправлено' }));
    await waitFor(() => expect(field).toHaveValue(''));
    expect(api.actOnCadRemark).toHaveBeenCalledWith(
      expect.objectContaining({
        path: { project_id: 'p1', revision_id: 'r1', remark_key: 'open' },
        body: { action: 'fixed', text: 'добавил стену' },
      }),
    );
    // Список перечитан после действия.
    expect(api.listCadProjectRemarks).toHaveBeenCalledTimes(2);
  });

  it('исправленное: «Осталось» без текста; открытая ссылка на лист несёт задание и замечание', async () => {
    state.url = 'filter=check&remark=r1%3Afixed';
    mount();
    const card = await screen.findByRole('article', { name: 'Замечание' });
    const user = userEvent.setup();
    expect(within(card).queryByRole('button', { name: 'Исправлено' })).toBeNull();
    expect(within(card).getByRole('link', { name: 'Открыть на листе' })).toHaveAttribute(
      'href',
      '/projects/p1/workspace?revision=r1&page=1&tab=cad&job=j1&view=1&side=remarks&remark=fixed',
    );
    await user.click(within(card).getByRole('button', { name: 'Осталось' }));
    expect(api.actOnCadRemark).toHaveBeenCalledWith(
      expect.objectContaining({ body: { action: 'returned' } }),
    );
  });

  it('закрытое: только «Открыть снова», черновик не уходит; ссылка без задания', async () => {
    state.url = 'filter=closed&remark=r1%3Aclosed';
    mount();
    const card = await screen.findByRole('article', { name: 'Замечание' });
    const user = userEvent.setup();
    expect(within(card).queryByRole('button', { name: 'Закрыть' })).toBeNull();
    expect(within(card).getByRole('link', { name: 'Открыть на листе' })).toHaveAttribute(
      'href',
      '/projects/p1/workspace?revision=r1&page=1&tab=cad&view=1&side=remarks&remark=closed',
    );
    await user.type(within(card).getByRole('textbox', { name: 'Ответ' }), 'ещё раз');
    await user.click(within(card).getByRole('button', { name: 'Открыть снова' }));
    expect(api.actOnCadRemark).toHaveBeenCalledWith(
      expect.objectContaining({ body: { action: 'reopen' } }),
    );
    expect(within(card).getByRole('textbox', { name: 'Ответ' })).toHaveValue('ещё раз');
  });

  it('назначение и снятие исполнителя', async () => {
    mount();
    const { user, card } = await openCard('Открытое замечание');
    const select = within(card).getByRole('combobox', { name: 'Исполнитель' });
    await within(card).findByRole('option', { name: 'Иван' });
    await user.selectOptions(select, 'u-2');
    expect(api.actOnCadRemark).toHaveBeenLastCalledWith(
      expect.objectContaining({ body: { action: 'assign', assignee_id: 'u-2' } }),
    );
    await waitFor(() => expect(select).toBeEnabled());
    await user.selectOptions(select, '');
    expect(api.actOnCadRemark).toHaveBeenLastCalledWith(
      expect.objectContaining({ body: { action: 'assign', assignee_id: null } }),
    );
  });

  it('409: сообщение, список обновлён, кнопки по новому состоянию, текст не пропал', async () => {
    api.actOnCadRemark.mockRejectedValue({
      detail: { code: 'CAD_REMARK_TRANSITION_INVALID', message: 'Замечание уже закрыто' },
    });
    api.listCadProjectRemarks
      .mockResolvedValueOnce(listOf([OPEN]))
      .mockResolvedValue(listOf([{ ...OPEN, status: 'resolved' }]));
    mount();
    const { user, card } = await openCard('Открытое замечание');
    await user.type(within(card).getByRole('textbox', { name: 'Ответ' }), 'готово');
    await user.click(within(card).getByRole('button', { name: 'Закрыть' }));
    expect(await within(card).findByRole('alert')).toHaveTextContent(
      'Замечание уже закрыто. Список обновлён.',
    );
    expect(within(card).getByRole('button', { name: 'Открыть снова' })).toBeInTheDocument();
    expect(within(card).getByRole('textbox', { name: 'Ответ' })).toHaveValue('готово');
  });

  it('без права cad.remark - только чтение', async () => {
    state.canRemark = false;
    api.listCadRemarkEvents.mockResolvedValue({
      data: [
        {
          id: 'e1',
          kind: 'comment',
          text: 'Посмотрю',
          author_id: 'u-2',
          author_name: 'Иван',
          created_at: '2026-12-01T11:00:00Z',
        },
      ],
    });
    mount();
    const { card } = await openCard('Открытое замечание');
    expect(await within(card).findByText('Посмотрю')).toBeInTheDocument();
    expect(within(card).queryByRole('textbox')).toBeNull();
    expect(within(card).queryByRole('combobox')).toBeNull();
    expect(within(card).queryByRole('button')).toBeNull();
    expect(within(card).getByText('Исполнитель: Пётр')).toBeInTheDocument();
    expect(api.listCadRemarkAssignees).not.toHaveBeenCalled();
  });

  it('выгрузка в Excel и её отказ', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    URL.createObjectURL = vi.fn(() => 'blob:x');
    URL.revokeObjectURL = vi.fn();
    api.exportCadProjectRemarks.mockResolvedValueOnce({ data: new Blob(['x']) });
    mount();
    const user = userEvent.setup();
    const button = await screen.findByRole('button', { name: 'Выгрузить в Excel' });
    await waitFor(() => expect(button).toBeEnabled());
    await user.click(button);
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(api.exportCadProjectRemarks).toHaveBeenCalledWith(
      expect.objectContaining({ parseAs: 'blob' }),
    );
    api.exportCadProjectRemarks.mockRejectedValue(new Error('сеть'));
    await user.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось выгрузить в Excel.');
    click.mockRestore();
  });

  it('пусто, ошибка с повтором и выключенный флаг', async () => {
    api.listCadProjectRemarks.mockRejectedValueOnce(new Error('сеть'));
    api.listCadProjectRemarks.mockResolvedValue(listOf([]));
    const view = mount();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Повторить' }));
    expect(await screen.findByText('Замечаний пока нет')).toBeInTheDocument();
    view.unmount();

    state.cad = false;
    api.listCadProjectRemarks.mockClear();
    mount();
    expect(screen.getByText('Страница не найдена')).toBeInTheDocument();
    expect(api.listCadProjectRemarks).not.toHaveBeenCalled();
  });
});
