import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createEvent, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  compact: { current: false },
  search: { current: '' },
  push: vi.fn(),
  links: { projects: '/projects', volumes: '/projects/p1/volumes?tab=vor' },
  api: {
    readCadUnderground: vi.fn(),
    createCadUndergroundPart: vi.fn(),
    replaceCadUndergroundPart: vi.fn(),
    listCadWaterproofingTemplates: vi.fn(),
  },
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...mocks.api,
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => true }));
vi.mock('@/lib/use-compact', () => ({ useCompact: () => mocks.compact.current }));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(mocks.search.current),
  useRouter: () => ({ push: mocks.push }),
}));
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useMeta: () => ({ isSuccess: true }),
  useFeatures: () => ({ 'cad.export': true }),
  useProject: () => ({ data: { name: 'Объект' } }),
}));
vi.mock('@/components/shell/TopBar', () => ({
  TopBar: () => (
    <header>
      <a href={mocks.links.projects}>Проекты</a>
    </header>
  ),
}));
vi.mock('./useSheetNames', () => ({
  useSheetDocuments: () => [],
  useSheetName: () => ({ document: 'КР', page: 'стр. 1', full: 'КР, стр. 1', workspaceHref: '/w' }),
  pageName: () => 'стр. 1',
}));
/** Лист заменён кнопкой: она есть, пока просят провести линию. */
vi.mock('./UndergroundPlan', () => ({
  UndergroundPlan: ({ request }: { request: IPlanRequest | null }) => (
    <div data-testid="plan">{request && <button type="button">провести</button>}</div>
  ),
}));

import type { IPlanRequest, Ledger } from './types';
import { undergroundLedger, undergroundPart, undergroundWall } from './underground-fixtures';
import { UndergroundScreen } from './UndergroundScreen';

const NEXT_SHA = 'b'.repeat(64);
const { api } = mocks;
const serve = (ledger: Ledger) => api.readCadUnderground.mockResolvedValue({ data: ledger });
const outdated = { detail: { code: 'CAD_UNDERGROUND_OUTDATED', message: 'Данные изменили' } };

const open = async (ledger: Ledger) => {
  serve(ledger);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const tree = () => (
    <QueryClientProvider client={client}>
      <UndergroundScreen projectId="p1" />
      {/* Нижняя полоса телефона: её ставит раскладка портала, вне экрана. */}
      <nav>
        <a href={mocks.links.volumes}>Объёмы</a>
      </nav>
    </QueryClientProvider>
  );
  const view = render(tree());
  await screen.findByRole('region', { name: 'Итог' });
  return { rerender: () => view.rerender(tree()) };
};
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const source = () => screen.getByRole('textbox', { name: 'Источник' });
const type = (value: string) => fireEvent.change(source(), { target: { value } });
const editWall = () => {
  fireEvent.click(button('Изменить: Стена по оси А'));
  type('Мой лист');
};
/** Пока форма открыта, ведомость изменили: об этом узнают по отказу записи. */
const refuse = async (next: Ledger) => {
  serve(next);
  api.replaceCadUndergroundPart.mockRejectedValueOnce(outdated);
  fireEvent.click(button('Сохранить'));
  await screen.findByText(/Данные изменились, список обновлён/);
};
const unloadBlocked = () => {
  const event = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
};

beforeEach(() => {
  vi.resetAllMocks();
  mocks.compact.current = false;
  mocks.search.current = 'kind=wall';
  api.listCadWaterproofingTemplates.mockResolvedValue({ data: [] });
});

describe('решение изменилось, пока открыта форма', () => {
  it('сохраняется новое решение, а не то, с которым форму открыли', async () => {
    await open(undergroundLedger({ parts: [undergroundWall({ decision: 'accepted' })] }));
    editWall();
    expect(screen.queryByText(/изменил/)).toBeNull();
    await refuse(
      undergroundLedger({ sha256: NEXT_SHA, parts: [undergroundWall({ decision: 'excluded' })] }),
    );
    expect(screen.getByText(/Решение по участку изменилось/)).toHaveTextContent('не считаем');
    // Данные участка прежние: про замену чужих данных речи нет, и своё терять незачем.
    expect(screen.queryByText(/Участок уже изменили/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Взять новые данные' })).toBeNull();
    api.replaceCadUndergroundPart.mockResolvedValue({ data: undergroundLedger() });
    fireEvent.click(button('Сохранить'));
    await waitFor(() => expect(api.replaceCadUndergroundPart).toHaveBeenCalledTimes(2));
    expect(api.replaceCadUndergroundPart.mock.calls[1]?.[0]).toMatchObject({
      body: { seen_sha256: NEXT_SHA, decision: 'excluded', source_note: 'Мой лист' },
    });
  });

  it('изменились и данные, и решение: сказано про оба, кнопка берёт новое', async () => {
    await open(undergroundLedger({ parts: [undergroundWall()] }));
    editWall();
    await refuse(
      undergroundLedger({
        sha256: NEXT_SHA,
        parts: [undergroundWall({ source_note: 'Лист 9', decision: 'accepted' })],
      }),
    );
    expect(screen.getByText(/Участок уже изменили/)).toBeInTheDocument();
    expect(screen.getByText(/Решение по участку изменилось/)).toHaveTextContent('принято');
    fireEvent.click(button('Взять новые данные'));
    expect(source()).toHaveValue('Лист 9');
    expect(screen.queryByText(/изменил(и|ось)/)).toBeNull();
  });

  it('«Принять все» ждёт, пока форма открыта', async () => {
    const parts = [
      undergroundWall(),
      undergroundWall({ id: 'wall-2', name: 'Стена 2' }),
      undergroundWall({ id: 'wall-3', name: 'Стена 3' }),
    ];
    await open(undergroundLedger({ parts }));
    expect(button('Принять все: 3')).toBeEnabled();
    editWall();
    expect(button('Принять все: 3')).toBeDisabled();
  });
});

describe('форма не теряет введённое', () => {
  it('раздел свернули и открыли: ввод цел, на свёрнутом - пометка', async () => {
    await open(undergroundLedger({ parts: [undergroundWall()] }));
    editWall();
    const header = button(/^Стены в грунте/);
    expect(header).not.toHaveTextContent('незаконченная правка');
    fireEvent.click(header);
    expect(header).toHaveAttribute('aria-expanded', 'false');
    expect(header).toHaveTextContent('незаконченная правка');
    expect(source().closest('.hidden')).not.toBeNull();
    expect(unloadBlocked()).toBe(true);
    fireEvent.click(header);
    expect(source()).toHaveValue('Мой лист');
    expect(source().closest('.hidden')).toBeNull();
  });

  it('раздел без формы сворачивается как раньше', async () => {
    await open(undergroundLedger({ parts: [undergroundWall()] }));
    fireEvent.click(button(/^Стены в грунте/));
    expect(screen.queryByRole('listitem', { name: 'Стена по оси А' })).toBeNull();
    expect(button(/^Стены в грунте/)).not.toHaveTextContent('незаконченная правка');
  });

  it.each([
    ['других участков нет', []],
    ['другие участки остались', [undergroundWall({ id: 'wall-2', name: 'Стена 2' })]],
  ])('участок удалил другой, %s: ввод цел и уходит новым участком', async (_name, rest) => {
    await open(undergroundLedger({ parts: [undergroundWall({ decision: 'accepted' }), ...rest] }));
    editWall();
    await refuse(undergroundLedger({ sha256: NEXT_SHA, parts: rest }));
    expect(screen.getByText(/Этот участок удалили/)).toBeInTheDocument();
    expect(source()).toHaveValue('Мой лист');
    api.createCadUndergroundPart.mockResolvedValue({ data: undergroundLedger() });
    fireEvent.click(button('Сохранить'));
    await waitFor(() => expect(api.createCadUndergroundPart).toHaveBeenCalled());
    expect(api.createCadUndergroundPart.mock.calls[0]?.[0]).toMatchObject({
      // Участок появится заново непроверенным: прежнее решение относилось к удалённому.
      body: { seen_sha256: NEXT_SHA, source_note: 'Мой лист', decision: null },
    });
  });

  it('окно сузили во время обводки: лист свободен, поля целы', async () => {
    const { rerender } = await open(undergroundLedger({ parts: [undergroundWall()] }));
    editWall();
    fireEvent.click(button('Обвести заново'));
    expect(button('Сохранить')).toBeDisabled();
    mocks.compact.current = true;
    rerender();
    expect(button('Сохранить')).toBeEnabled();
    expect(source()).toHaveValue('Мой лист');
    mocks.compact.current = false;
    rerender();
    expect(screen.queryByRole('button', { name: 'провести' })).toBeNull();
    expect(button('Обвести заново')).toBeEnabled();
  });

  it('окно сузили, пока отмечали стык: он не заперт', async () => {
    const { rerender } = await open(undergroundLedger());
    fireEvent.click(button('Добавить стык'));
    fireEvent.click(button('Первый лист: отметить 2 точки'));
    mocks.compact.current = true;
    rerender();
    expect(button('Отмена')).toBeEnabled();
    expect(button('Первый лист: отметить 2 точки')).toBeDisabled();
    expect(screen.getByText('Стык отмечают на компьютере.')).toBeInTheDocument();
  });
});

describe('уход со страницы', () => {
  const click = (name: string, init = {}) => {
    const link = screen.getByRole('link', { name });
    const event = createEvent.click(link, { button: 0, ...init });
    // Настоящий переход в jsdom не нужен: важно, остановил ли его страж.
    let stopped = false;
    const watch = (seen: Event) => {
      stopped = seen.defaultPrevented;
      seen.preventDefault();
    };
    document.addEventListener('click', watch, { once: true });
    fireEvent(link, event);
    return stopped;
  };

  it('незаконченный ввод: сначала вопрос, переход - после ответа', async () => {
    await open(undergroundLedger({ parts: [undergroundPart(), undergroundWall()] }));
    editWall();
    expect(click('Проекты')).toBe(true);
    expect(screen.getByRole('dialog')).toHaveTextContent('участок');
    expect(mocks.push).not.toHaveBeenCalled();
    fireEvent.click(button('Остаться'));
    expect(source()).toHaveValue('Мой лист');
    expect(click('Объёмы')).toBe(true);
    fireEvent.click(button('Не сохранять'));
    expect(mocks.push).toHaveBeenCalledExactlyOnceWith(mocks.links.volumes);
    expect(unloadBlocked()).toBe(false);
  });

  it('терять нечего или открывают соседнюю вкладку: вопроса нет', async () => {
    await open(undergroundLedger({ parts: [undergroundWall()] }));
    expect(click('Проекты')).toBe(false);
    editWall();
    expect(click('Объёмы', { ctrlKey: true })).toBe(false);
    expect(mocks.push).not.toHaveBeenCalled();
  });
});
