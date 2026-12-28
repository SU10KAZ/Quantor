import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  listCadWaterproofingTemplates: vi.fn(),
  putCadWetRoomDecisions: vi.fn(),
  createCadWetManualRoom: vi.fn(),
  deleteCadWetRoom: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...api,
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => true }));

import { WetPanel } from './WetPanel';
import type { IWorkspaceCadWet, IWetContour, IWetSeed } from './types';
import { WET_PARAMS, wetExpl, wetManual, wetSheet, wetTemplate } from './wet-fixtures';
import { explAbsentText, explText } from './wet-texts';

const SEED: IWetSeed = {
  mark: '1-2/3',
  name: 'С/У',
  roomClass: 'bathroom',
  owner: 'apartment',
  markId: null,
  kitchenOnly: false,
  replaces: null,
};
const CONTOUR: IWetContour = {
  points: [
    [0.1, 0.1],
    [0.2, 0.1],
    [0.2, 0.2],
  ],
  sides: ['wall', 'door', 'wall'],
};
const PATH = { project_id: 'p1', job_id: 'j1', page_index: 0, view: 1 };

const renderPanel = (patch: Partial<IWorkspaceCadWet>) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <WetPanel
        data={wetSheet()}
        loadError={null}
        onReload={vi.fn()}
        params={WET_PARAMS}
        activeId={null}
        onSelect={vi.fn()}
        manual={wetManual()}
        {...patch}
      />
    </QueryClientProvider>,
  );
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const plain = (element: HTMLElement) => element.textContent?.replace(/\s/g, ' ') ?? '';

beforeEach(() => {
  vi.clearAllMocks();
  api.listCadWaterproofingTemplates.mockResolvedValue({ data: [wetTemplate()] });
  api.putCadWetRoomDecisions.mockResolvedValue({ data: wetSheet() });
  api.createCadWetManualRoom.mockResolvedValue({ data: wetSheet() });
  api.deleteCadWetRoom.mockResolvedValue({ data: wetSheet() });
});

describe('мокрые помещения: есть в экспликации, нет на плане', () => {
  it('помещение экспликации, которого нет на плане: сказано простыми словами, без места', () => {
    const onStart = vi.fn();
    const onSelect = vi.fn();
    renderPanel({
      data: wetSheet({
        rooms: [],
        expl_unplaced: [
          wetExpl(),
          wetExpl({ id: 'expl-002', mark: '1-2/4', covered: true, unresolved: false }),
          wetExpl({ id: 'expl-003', mark: '1-2/5', name: 'Кухня-столовая', whole_kitchen: true }),
        ],
        warnings: [{ code: 'expl_unplaced', room_ids: [] }],
      }),
      onSelect,
      manual: wetManual({ onStart }),
    });
    const list = screen.getByRole('list', { name: 'В экспликации есть, на плане не найдено' });
    expect(screen.getByText('Проверить: 2')).toBeInTheDocument();
    expect(screen.queryByText('Мокрых помещений на листе нет.')).toBeNull();
    // Предупреждение сказано карточкой, общей строкой не повторяется.
    expect(screen.queryByText(/Есть замечание к листу/)).toBeNull();
    const [card, kitchen] = within(list).getAllByRole('listitem');
    expect(within(list).getAllByRole('listitem')).toHaveLength(2);
    if (!card || !kitchen) throw new Error('нет карточек');
    expect(plain(card)).toContain('1-2/3 · С/У');
    expect(plain(card)).toContain('по экспликации 3,25 м²');
    expect(plain(card)).toContain('Номер «1-2/3» и вид в форме оставьте как есть.');
    expect(plain(kitchen)).toContain('только кухонную зону');
    expect(plain(card)).not.toMatch(/марк|строк|ключ/i);
    expect(within(card).queryByRole('button', { name: /Показать на плане/ })).toBeNull();

    fireEvent.click(button('Обвести на плане: 1-2/3 · С/У'));
    expect(onStart).toHaveBeenLastCalledWith(SEED);
    fireEvent.click(button('Обвести на плане: 1-2/5 · Кухня-столовая'));
    expect(onStart).toHaveBeenLastCalledWith(
      expect.objectContaining({ roomClass: 'kitchen', kitchenOnly: true, markId: null }),
    );
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('помещение экспликации: «Не считать» и «Вернуть»', async () => {
    renderPanel({
      data: wetSheet({
        expl_unplaced: [
          wetExpl(),
          wetExpl({ id: 'expl-002', mark: '1-2/4', decision: 'excluded', unresolved: false }),
        ],
      }),
    });
    fireEvent.click(button('Не считать: 1-2/3 · С/У'));
    await waitFor(() => expect(api.putCadWetRoomDecisions).toHaveBeenCalled());
    expect(api.putCadWetRoomDecisions.mock.calls[0]?.[0].body).toEqual({
      walls_sha256: 'sha-1',
      decisions: [{ room_id: 'expl-001', decision: 'excluded' }],
    });
    fireEvent.click(button('Не считаем: 1'));
    await waitFor(() => expect(button('Вернуть: 1-2/4 · С/У')).toBeEnabled());
    fireEvent.click(button('Вернуть: 1-2/4 · С/У'));
    await waitFor(() =>
      expect(api.deleteCadWetRoom).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { ...PATH, room_id: 'expl-002' },
          query: { walls_sha256: 'sha-1' },
        }),
      ),
    );
  });

  it('помещение экспликации на телефоне: обвести нельзя, не считать - можно', () => {
    renderPanel({
      data: wetSheet({ expl_unplaced: [wetExpl()] }),
      manual: wetManual({ disabledReason: 'Обвести помещение можно на компьютере.' }),
    });
    expect(button('Обвести на плане: 1-2/3 · С/У')).toBeDisabled();
    expect(button('Не считать: 1-2/3 · С/У')).toBeEnabled();
    expect(screen.getByText('Обвести помещение можно на компьютере.')).toBeInTheDocument();
  });

  it('форма по помещению экспликации: номер, название и вид подставлены', async () => {
    renderPanel({
      manual: wetManual({
        seed: SEED,
        contour: CONTOUR,
      }),
    });
    await screen.findByRole('listitem', { name: 'Обмазочная' });
    expect(screen.getByRole('textbox', { name: 'Марка' })).toHaveValue('1-2/3');
    fireEvent.click(button('Сохранить'));
    await waitFor(() => expect(api.createCadWetManualRoom).toHaveBeenCalled());
    expect(api.createCadWetManualRoom.mock.calls[0]?.[0].body).toMatchObject({
      mark: '1-2/3',
      name: 'С/У',
      room_class: 'bathroom',
      mark_id: null,
    });
  });

  it('помещения квартир, которых на плане нет: справка строкой, только когда они есть', () => {
    renderPanel({});
    expect(screen.queryByText(/В экспликации есть ещё/)).toBeNull();
    renderPanel({ data: wetSheet({ expl_absent_rows: 12 }) });
    expect(plain(screen.getByText(/В экспликации есть ещё/))).toBe(
      'В экспликации есть ещё 12 помещений, которых нет на этом плане. Обычно это другие секции — проверьте, что они есть на своих листах.',
    );
  });

  it.each([
    [1, '1 помещение, которого', 'оно есть на своём листе'],
    [2, '2 помещения, которых', 'они есть на своих листах'],
    [5, '5 помещений, которых', 'они есть на своих листах'],
    [11, '11 помещений, которых', 'они есть на своих листах'],
    [21, '21 помещение, которого', 'оно есть на своём листе'],
  ])('склонение справки: %i', (count, which, check) => {
    expect(explAbsentText(count)).toContain(`ещё ${which} нет на этом плане.`);
    expect(explAbsentText(count)).toContain(`проверьте, что ${check}.`);
  });

  it('подсказка: вид не назван или номера нет', () => {
    const item = wetExpl({ room_class: 'unknown' });
    expect(explText(item)).toBe(
      'Обведите помещение на плане. Номер «1-2/3» в форме оставьте как есть.',
    );
    // Без номера сервер контур к помещению не отнесёт.
    expect(explText({ ...item, mark: '' })).toContain('После этого нажмите здесь «Не считать»');
  });
});
