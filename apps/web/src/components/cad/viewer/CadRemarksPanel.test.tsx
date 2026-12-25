import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { remarkItem } from '@/lib/cad/remark-test-data';
import type { IRemark, IRemarkBinding } from '@/lib/cad/remarks';

import { CadRemarksPanel } from './CadRemarksPanel';
import { useCadRemarks } from './useCadRemarks';

const api = vi.hoisted(() => ({
  listCadRemarks: vi.fn(),
  putCadRemark: vi.fn(),
  listCadProjectRemarks: vi.fn(),
  listCadRemarkEvents: vi.fn(),
  actOnCadRemark: vi.fn(),
}));

const session = vi.hoisted(() => ({ permissions: [] as string[] }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...api,
}));

vi.mock('@/lib/session', () => ({
  useHasPermission: (name: string) => session.permissions.includes(name),
  useSession: () => ({ data: undefined }),
}));

const BINDING: IRemarkBinding = {
  projectId: 'p1',
  revisionId: 'r1',
  jobId: 'j1',
  attempt: 1,
  pageIndex: 4,
  legacyPdfPage: 5,
  view: 1,
  dxfSha256: null,
};

const remark = (id: string, minute: number): IRemark => ({
  id,
  type: 'missing_wall',
  comment: `Замечание ${id}`,
  reviewer: 'Анна',
  status: 'open',
  bbox_pt: [100, 50, 200, 150],
  created_at: `2026-12-01T10:0${minute}:00Z`,
  updated_at: `2026-12-01T10:0${minute}:00Z`,
});

const Host = ({ binding = BINDING }: { binding?: IRemarkBinding }) => {
  const store = useCadRemarks(binding);
  return (
    <CadRemarksPanel
      binding={binding}
      store={store}
      page={{ width: 1000, height: 500 }}
      marking={false}
      onMarkingChange={vi.fn()}
      markDisabledReason={null}
      draft={null}
      onDraftSave={vi.fn()}
      onDraftCancel={vi.fn()}
      activeId={null}
      onActivate={vi.fn()}
      onFocusCamera={null}
      viewport={() => ({ width: 800, height: 600 })}
    />
  );
};

const mount = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <Host />
    </QueryClientProvider>,
  );
  return (binding: IRemarkBinding) =>
    view.rerender(
      <QueryClientProvider client={client}>
        <Host binding={binding} />
      </QueryClientProvider>,
    );
};

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  session.permissions = ['cad.remark', 'document.upload'];
  api.listCadRemarks.mockResolvedValue({
    data: [remark('a', 1), remark('b', 2), remark('old', 3)],
  });
  api.listCadProjectRemarks.mockResolvedValue({
    data: {
      items: [
        remarkItem({
          remark_key: 'a',
          assignee: { id: 'u', name: 'Пётр' },
          fixed_at: '2026-12-02T00:00:00Z',
          comments_count: 3,
        }),
        remarkItem({ remark_key: 'b' }),
        // Строка другого прогона: в панели этого задания переписки у неё нет.
        remarkItem({ remark_key: 'old', job_id: 'j-new' }),
      ],
      counts: { open: 2, fixed: 1, closed: 0, mine_open: 0 },
    },
  });
  api.listCadRemarkEvents.mockResolvedValue({ data: [] });
  api.putCadRemark.mockResolvedValue({ data: remark('a', 1) });
  api.actOnCadRemark.mockResolvedValue({ data: remarkItem() });
});

describe('переписка в панели листа', () => {
  it('один запрос списка на панель, история - по раскрытию', async () => {
    mount();
    const user = userEvent.setup();
    const toggle = await screen.findByRole('button', { name: 'Ответы к замечанию 1: 3' });
    expect(screen.getByText('Исправлено, сверьте')).toBeInTheDocument();
    expect(screen.getByText('Пётр')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Ответы к замечанию 3/ })).toBeNull();
    expect(api.listCadProjectRemarks).toHaveBeenCalledTimes(1);
    expect(api.listCadRemarkEvents).not.toHaveBeenCalled();

    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await screen.findByText('Ответов пока нет.');
    expect(api.listCadRemarkEvents).toHaveBeenCalledTimes(1);

    const item = screen.getAllByTestId('remark-item')[0];
    if (!item) throw new Error('нет строки');
    await user.click(within(item).getByRole('button', { name: 'Осталось' }));
    // Действие перечитывает замечания листа, список проекта и историю.
    await waitFor(() => expect(api.listCadRemarks).toHaveBeenCalledTimes(2));
    expect(api.listCadProjectRemarks).toHaveBeenCalledTimes(2);
    expect(api.listCadRemarkEvents).toHaveBeenCalledTimes(2);
  });

  it('лист пересчитан при открытой панели - список проекта перечитывается', async () => {
    const show = mount();
    await screen.findByRole('button', { name: 'Ответы к замечанию 1: 3' });
    show({ ...BINDING, attempt: 2 });
    await waitFor(() => expect(api.listCadProjectRemarks).toHaveBeenCalledTimes(2));
  });

  it('прежний флажок тоже обновляет список проекта', async () => {
    mount();
    const user = userEvent.setup();
    await screen.findByRole('button', { name: 'Ответы к замечанию 1: 3' });
    const [checkbox] = screen.getAllByRole('checkbox', { name: 'Нужно перепроверить' });
    if (!checkbox) throw new Error('нет флажка');
    await user.click(checkbox);
    await waitFor(() => expect(api.listCadProjectRemarks).toHaveBeenCalledTimes(2));
    expect(api.putCadRemark).toHaveBeenCalledTimes(1);
  });
});

describe('права в панели замечаний', () => {
  it('без cad.remark список виден, а отметки, флажка и удаления нет', async () => {
    session.permissions = [];
    mount();
    expect(await screen.findAllByTestId('remark-item')).toHaveLength(3);
    expect(screen.getAllByText('Нужно перепроверить')).toHaveLength(3);
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(
      screen.queryByRole('button', { name: /Отметить участок|Удалить|Импорт JSON/ }),
    ).toBeNull();
    expect(screen.getByRole('button', { name: 'Экспорт JSON' })).toBeInTheDocument();
    expect(api.putCadRemark).not.toHaveBeenCalled();
  });

  it('cad.remark даёт правку замечаний, но не импорт: тот требует document.upload', async () => {
    session.permissions = ['cad.remark'];
    mount();
    await screen.findAllByTestId('remark-item');
    expect(screen.getByRole('button', { name: 'Отметить участок' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Удалить замечание 1' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Импорт JSON' })).toBeNull();
  });

  it('с обоими правами есть и импорт', async () => {
    mount();
    await screen.findAllByTestId('remark-item');
    expect(screen.getByRole('button', { name: 'Импорт JSON' })).toBeInTheDocument();
  });
});
