import * as client from '@quantor/api-client';
import type { AiVorMapRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { vorItem } from '@/lib/cad/vor-fixtures';

import { VorFillAiMap } from './VorFillAiMap';

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readVorAiMap: vi.fn(),
  startVorAiMap: vi.fn(),
  listCadVorLinks: vi.fn(),
  putCadVorLinks: vi.fn(),
}));

const ok = (data: unknown) => Promise.resolve({ data }) as never;

const state = (patch: Partial<AiVorMapRead> = {}): AiVorMapRead => ({
  available: true,
  job_id: 'j1',
  status: 'succeeded',
  error_message: null,
  stale: false,
  model: 'claude-opus-5-5',
  prompt_version: 1,
  suggestions: [
    {
      item: vorItem({ id: 'i1', name: 'Кладка 190 мм', unit: 'м3' }),
      objects: [
        { group_key: 'masonry|190|', kind: 'construction', title: 'Кладка, 190 мм', linked: false },
      ],
      confidence: 'high',
      rationale: 'толщина и материал совпали',
    },
    {
      item: vorItem({ id: 'i2', name: 'Дверь', unit: 'шт' }),
      objects: [{ group_key: 'door|x|900x2100', kind: 'door', title: 'Дверь 900', linked: false }],
      confidence: 'low',
      rationale: 'размер неясен',
    },
  ],
  unmatched: [],
  limitations: [],
  ...patch,
});

const mount = (canEdit = true) => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <VorFillAiMap projectId="p1" canEdit={canEdit} />
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(client.listCadVorLinks).mockReturnValue(ok([]));
  vi.mocked(client.putCadVorLinks).mockReturnValue(ok([]));
});

describe('ИИ-сопоставление ВОР', () => {
  it('вне пилота блока нет', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(ok(state({ available: false })));
    mount();
    await vi.waitFor(() => expect(client.readVorAiMap).toHaveBeenCalled());
    expect(screen.queryByRole('region', { name: 'ИИ-сопоставление' })).not.toBeInTheDocument();
  });

  it('показывает предложения с уверенностью и обоснованием', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(ok(state()));
    mount();
    const list = await screen.findByRole('region', { name: 'ИИ-сопоставление' });
    expect(within(list).getByText('Кладка 190 мм')).toBeInTheDocument();
    expect(within(list).getByText(/Кладка, 190 мм/)).toBeInTheDocument();
    expect(within(list).getByText(/толщина и материал совпали/)).toBeInTheDocument();
    expect(within(list).getByText('Уверенность: Высокая')).toHaveClass('text-success');
    expect(within(list).getByText('Готово: claude-opus-5-5, промт v1')).toBeInTheDocument();
  });

  it('«Принять» добавляет строку к прежним связям группы', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(ok(state()));
    vi.mocked(client.listCadVorLinks).mockReturnValue(
      ok([
        {
          id: 'l1',
          group_key: 'masonry|190|',
          item: vorItem({ id: 'old' }),
          created_at: '2026-11-25T10:00:00Z',
        },
      ]),
    );
    mount();
    const user = userEvent.setup();
    const row = (await screen.findByText('Кладка 190 мм')).closest('li') as HTMLElement;
    await user.click(within(row).getByRole('button', { name: 'Принять' }));
    await vi.waitFor(() => expect(client.putCadVorLinks).toHaveBeenCalledTimes(1));
    const call = vi.mocked(client.putCadVorLinks).mock.calls[0]?.[0];
    expect(call?.path).toEqual({ project_id: 'p1', group_key: 'masonry|190|' });
    expect(call?.body).toEqual({ vor_item_ids: ['old', 'i1'] });
  });

  it('«Принять все» берёт только высокую уверенность', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(ok(state()));
    mount();
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole('button', { name: /Принять все с высокой уверенностью \(1\)/ }),
    );
    await vi.waitFor(() => expect(client.putCadVorLinks).toHaveBeenCalledTimes(1));
    expect(vi.mocked(client.putCadVorLinks).mock.calls[0]?.[0]?.path).toEqual({
      project_id: 'p1',
      group_key: 'masonry|190|',
    });
  });

  it('«Отклонить» скрывает предложение без запросов связи', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(ok(state()));
    mount();
    const user = userEvent.setup();
    const row = (await screen.findByText('Дверь')).closest('li') as HTMLElement;
    await user.click(within(row).getByRole('button', { name: 'Отклонить' }));
    expect(screen.queryByText('Дверь')).not.toBeInTheDocument();
    expect(client.putCadVorLinks).not.toHaveBeenCalled();
  });

  it('запуск зовёт сервер; во время задания кнопка закрыта', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(
      ok(state({ status: 'running', suggestions: [] })),
    );
    mount();
    expect(await screen.findByText('Claude сопоставляет позиции…')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Предложить сопоставление (Claude)' }),
    ).toBeDisabled();
  });

  it('кнопка запуска вызывает запуск', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(ok(state({ status: null, suggestions: [] })));
    vi.mocked(client.startVorAiMap).mockReturnValue(ok(state({ status: 'queued' })));
    mount();
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole('button', { name: 'Предложить сопоставление (Claude)' }),
    );
    expect(client.startVorAiMap).toHaveBeenCalledTimes(1);
  });

  it('без права менять связи предложения только видны', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(ok(state()));
    mount(false);
    expect(await screen.findByText('Кладка 190 мм')).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('связи ещё не прочитаны: принимать нельзя - запрос стёр бы прежние', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(ok(state()));
    vi.mocked(client.listCadVorLinks).mockReturnValue(new Promise(() => undefined) as never);
    mount();
    const row = (await screen.findByText('Кладка 190 мм')).closest('li') as HTMLElement;
    expect(within(row).getByRole('button', { name: 'Принять' })).toBeDisabled();
  });

  it('два «Принять» подряд для одной группы: второй ждёт связей и содержит обе строки', async () => {
    const group = 'masonry|190|';
    const row = (id: string, name: string): AiVorMapRead['suggestions'][number] => ({
      item: vorItem({ id, name }),
      objects: [{ group_key: group, kind: 'construction', title: 'Кладка', linked: false }],
      confidence: 'high',
      rationale: 'совпало',
    });
    vi.mocked(client.readVorAiMap).mockReturnValue(
      ok(state({ suggestions: [row('i1', 'Первая'), row('i2', 'Вторая')] })),
    );
    let saved: readonly string[] = [];
    vi.mocked(client.putCadVorLinks).mockImplementation((options) => {
      saved = options.body.vor_item_ids ?? [];
      return ok([]);
    });
    const reads: (() => void)[] = [];
    vi.mocked(client.listCadVorLinks).mockImplementation(
      () =>
        new Promise((resolve) => {
          reads.push(() =>
            resolve({
              data: saved.map((id) => ({
                id: `l-${id}`,
                group_key: group,
                item: vorItem({ id }),
                created_at: '',
              })),
            } as never),
          );
        }) as never,
    );
    mount();
    const user = userEvent.setup();
    const accept = (name: string) =>
      within(screen.getByText(name).closest('li') as HTMLElement).getByRole('button', {
        name: 'Принять',
      });
    await screen.findByText('Первая');
    reads[0]?.();
    await vi.waitFor(() => expect(accept('Первая')).toBeEnabled());
    await user.click(accept('Первая'));
    await vi.waitFor(() => expect(reads).toHaveLength(2));
    // Первая связь записана, но ещё не перечитана.
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(accept('Вторая')).toBeDisabled();
    await user.click(accept('Вторая'));
    expect(client.putCadVorLinks).toHaveBeenCalledTimes(1);

    reads[1]?.();
    await vi.waitFor(() => expect(accept('Вторая')).toBeEnabled());
    await user.click(accept('Вторая'));
    await vi.waitFor(() => expect(client.putCadVorLinks).toHaveBeenCalledTimes(2));
    expect(saved).toEqual(['i1', 'i2']);
  });

  it('связи не перечитались: принимать нельзя, сказано почему, «Повторить» возвращает', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(ok(state()));
    vi.mocked(client.listCadVorLinks)
      .mockReturnValueOnce(ok([]))
      .mockImplementationOnce(
        () => Promise.reject({ detail: { code: 'STORAGE_UNAVAILABLE' } }) as never,
      );
    mount();
    const user = userEvent.setup();
    const row = (await screen.findByText('Кладка 190 мм')).closest('li') as HTMLElement;
    const accept = within(row).getByRole('button', { name: 'Принять' });
    await vi.waitFor(() => expect(accept).toBeEnabled());
    await user.click(accept);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Связи не прочитаны, принять подсказку нельзя',
    );
    expect(accept).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Повторить' }));
    await vi.waitFor(() => expect(accept).toBeEnabled());
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('устаревший результат предложений не показывает', async () => {
    vi.mocked(client.readVorAiMap).mockReturnValue(ok(state({ stale: true, suggestions: [] })));
    mount();
    expect(await screen.findByText(/предложения устарели/)).toBeInTheDocument();
  });
});
