import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  compact: { current: false },
  search: { current: '' },
  api: {
    readCadUnderground: vi.fn(),
    createCadUndergroundPart: vi.fn(),
    replaceCadUndergroundPart: vi.fn(),
    putCadUndergroundDecisions: vi.fn(),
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
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useMeta: () => ({ isSuccess: true }),
  useFeatures: () => ({ 'cad.export': true }),
  useProject: () => ({ data: { name: 'Объект' } }),
}));
vi.mock('@/components/shell/TopBar', () => ({ TopBar: () => null }));
vi.mock('./useSheetNames', () => ({
  useSheetDocuments: () => [],
  useSheetName: () => ({ document: 'КР', page: 'стр. 1', full: 'КР, стр. 1', workspaceHref: '/w' }),
  pageName: () => 'стр. 1',
}));
/** Лист заменён кнопкой: она «проводит» линию, рядом - подсказка просьбы. */
vi.mock('./UndergroundPlan', () => ({
  UndergroundPlan: ({ request }: { request: IPlanRequest | null }) => (
    <div data-testid="plan">
      {request && (
        <button
          type="button"
          title={request.hint}
          onClick={() =>
            request.onDone({
              sheet: { revision_id: 'r1', page_index: 0 },
              points: [
                [0.1, 0.5],
                [0.5, 0.5],
              ],
            })
          }
        >
          провести
        </button>
      )}
    </div>
  ),
}));

import type { IPlanRequest, Ledger } from './types';
import {
  undergroundAbsent,
  undergroundLedger,
  undergroundTemplate,
  undergroundWall,
} from './underground-fixtures';
import { UndergroundScreen } from './UndergroundScreen';

const { api } = mocks;

const open = async (ledger: Ledger) => {
  api.readCadUnderground.mockResolvedValue({ data: ledger });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <UndergroundScreen projectId="p1" />
    </QueryClientProvider>,
  );
  await screen.findByRole('region', { name: 'Итог' });
  await screen.findByRole('listitem', { name: 'Рулонная' });
};
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const toggle = () => screen.getByRole('checkbox', { name: 'Здесь по проекту нет' });
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByRole('textbox', { name: label }), { target: { value } });
const plain = (element: HTMLElement) => element.textContent?.replace(/\s/g, ' ') ?? '';
const GROUND = 'Отметки земли: отметка 1, м';

beforeEach(() => {
  vi.resetAllMocks();
  mocks.compact.current = false;
  mocks.search.current = 'kind=wall';
  api.listCadWaterproofingTemplates.mockResolvedValue({ data: [undergroundTemplate()] });
});

describe('«здесь по проекту нет»: форма', () => {
  it('поля размеров скрыты, введённое переживает переключение туда-обратно', async () => {
    await open(undergroundLedger());
    fireEvent.click(button('Добавить: стена'));
    type(GROUND, '158,400');
    fireEvent.click(screen.getByRole('checkbox', { name: /^Допущение/ }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Состав' }), { target: { value: 't1' } });
    fireEvent.click(toggle());
    for (const name of [GROUND, 'Низ стены, м']) {
      expect(screen.queryByRole('textbox', { name })).toBeNull();
    }
    expect(screen.queryByRole('checkbox', { name: /^Допущение/ })).toBeNull();
    expect(screen.queryByRole('combobox', { name: 'Состав' })).toBeNull();
    expect(screen.getByText('Лист или разрез, где видно, что стены нет')).toBeInTheDocument();
    fireEvent.click(toggle());
    expect(screen.getByRole('textbox', { name: GROUND })).toHaveValue('158,400');
    expect(screen.getByRole('checkbox', { name: /^Допущение/ })).toBeChecked();
    expect(screen.getByRole('combobox', { name: 'Состав' })).toHaveValue('t1');
  });

  it('без источника не сохраняется; ведут по контуру плиты; уходит только место', async () => {
    api.createCadUndergroundPart.mockResolvedValue({
      data: undergroundLedger({ parts: [undergroundAbsent()] }),
    });
    // У прошлой стены есть состав: новой он подставляется, а месту без стены не нужен.
    await open(undergroundLedger({ parts: [undergroundWall({ template_id: 't1' })] }));
    fireEvent.click(button('Добавить: стена'));
    type(GROUND, '158,400');
    fireEvent.click(toggle());
    fireEvent.click(button('Обвести на листе'));
    expect(button('провести')).toHaveAttribute('title', expect.stringContaining('контуру плиты'));
    expect(toggle()).toBeDisabled();
    fireEvent.click(button('провести'));
    fireEvent.click(button('Сохранить'));
    expect(screen.getByRole('textbox', { name: 'Источник' })).toBeInvalid();
    expect(api.createCadUndergroundPart).not.toHaveBeenCalled();
    type('Источник', 'Разрез 1-1');
    fireEvent.click(button('Сохранить'));
    await waitFor(() => expect(api.createCadUndergroundPart).toHaveBeenCalledTimes(1));
    expect(api.createCadUndergroundPart.mock.calls[0]?.[0].body).toMatchObject({
      source_note: 'Разрез 1-1',
      assumption: false,
      template_id: null,
    });
    expect(api.createCadUndergroundPart.mock.calls[0]?.[0].body.params).toEqual({
      kind: 'wall',
      location: 'facade',
      absent: true,
    });
  });

  it('у существующей отметки переключатель включён, правка имени его сохраняет', async () => {
    const parts = [undergroundAbsent()];
    api.replaceCadUndergroundPart.mockResolvedValue({ data: undergroundLedger({ parts }) });
    await open(undergroundLedger({ parts }));
    fireEvent.click(button('Изменить: Стена по оси В'));
    expect(toggle()).toBeChecked();
    type('Название участка', 'Проезд');
    fireEvent.click(button('Сохранить'));
    await waitFor(() => expect(api.replaceCadUndergroundPart).toHaveBeenCalled());
    expect(api.replaceCadUndergroundPart.mock.calls[0]?.[0].body).toMatchObject({
      name: 'Проезд',
      params: { absent: true },
    });
  });

  it('переключатель есть у края и нет у полки', async () => {
    mocks.search.current = 'kind=edge';
    await open(undergroundLedger());
    fireEvent.click(button('Добавить: край плиты'));
    fireEvent.click(toggle());
    expect(screen.queryByRole('textbox', { name: 'Высота, мм' })).toBeNull();
    expect(screen.getByText('Лист или разрез, где видно, что края нет')).toBeInTheDocument();
    fireEvent.click(button('Отмена'));
    fireEvent.click(button('Добавить: полка плиты'));
    expect(screen.queryByRole('checkbox', { name: 'Здесь по проекту нет' })).toBeNull();
  });
});

describe('«здесь по проекту нет»: карточка, итог, принятие', () => {
  it('принято: длина вместо площади, итог о нём молчит', async () => {
    const part = undergroundAbsent({ decision: 'accepted' });
    await open(undergroundLedger({ parts: [part] }));
    const card = screen.getByRole('listitem', { name: part.name });
    expect(plain(card)).toContain('По проекту нет · длина 8,5 м');
    expect(within(card).getByText('принято')).toBeInTheDocument();
    for (const text of ['м²', 'не вошло', 'Состав']) expect(plain(card)).not.toContain(text);
    expect(button('Вернуть на проверку: Стена по оси В')).toBeEnabled();
    expect(plain(screen.getByRole('region', { name: 'Итог' }))).toBe('Принятопока ничего');
  });

  it('без масштаба длина «не определена», в «Не определено» итога место не попадает', async () => {
    const part = undergroundAbsent({
      length_m: null,
      area_m2: null,
      reasons: ['calibration_missing'],
    });
    await open(undergroundLedger({ parts: [part] }));
    expect(plain(screen.getByRole('listitem', { name: part.name }))).toContain(
      'По проекту нет · длина не определена',
    );
    expect(plain(screen.getByRole('region', { name: 'Итог' }))).not.toContain('Не определено');
  });

  it('«Принять все» называет, сколько среди выбранного «по проекту нет»', async () => {
    const wall = undergroundWall();
    const parts = [wall, undergroundAbsent()];
    api.putCadUndergroundDecisions.mockResolvedValue({ data: undergroundLedger({ parts }) });
    await open(undergroundLedger({ parts }));
    const all = button('Принять все: 2');
    expect(all).toHaveAccessibleDescription('из них «по проекту нет»: 1');
    fireEvent.click(all);
    await waitFor(() => expect(api.putCadUndergroundDecisions).toHaveBeenCalled());
    expect(api.putCadUndergroundDecisions.mock.calls[0]?.[0]).toMatchObject({
      body: { part_ids: ['wall-1', 'absent-1'], decision: 'accepted' },
    });
  });

  it('пропуск стен: рядом подсказка, что делать, если их нет', async () => {
    await open(undergroundLedger({ warnings: [{ code: 'walls_gap', value_m: 8.5 }] }));
    expect(screen.getByRole('region', { name: 'Что мешает полноте' })).toHaveTextContent(
      'отметьте «Здесь по проекту нет»',
    );
  });
});
