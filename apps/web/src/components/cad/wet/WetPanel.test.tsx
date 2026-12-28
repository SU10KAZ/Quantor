import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  canWrite: { current: true },
  api: {
    listCadWaterproofingTemplates: vi.fn(),
    createCadWaterproofingTemplate: vi.fn(),
    updateCadWaterproofingTemplate: vi.fn(),
    deleteCadWaterproofingTemplate: vi.fn(),
    putCadWetRoomDecisions: vi.fn(),
    createCadWetManualRoom: vi.fn(),
    deleteCadWetRoom: vi.fn(),
    deleteCadWetRoomLostDecisions: vi.fn(),
  },
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...mocks.api,
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => mocks.canWrite.current }));

import { WetPanel } from './WetPanel';
import type { IWorkspaceCadWet } from './types';
import {
  WET_PARAMS,
  wetExpl,
  wetManual,
  wetMark,
  wetRoom,
  wetSheet,
  wetSum,
  wetTemplate,
  wetTotals,
} from './wet-fixtures';

const renderPanel = (patch: Partial<IWorkspaceCadWet> = {}) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const props: IWorkspaceCadWet = {
    data: wetSheet(),
    loadError: null,
    onReload: vi.fn(),
    params: WET_PARAMS,
    activeId: null,
    onSelect: vi.fn(),
    manual: wetManual(),
    ...patch,
  };
  const tree = (next: IWorkspaceCadWet) => (
    <QueryClientProvider client={client}>
      <WetPanel {...next} />
    </QueryClientProvider>
  );
  const view = render(tree(props));
  return {
    props,
    update: (next: Partial<IWorkspaceCadWet>) => view.rerender(tree({ ...props, ...next })),
  };
};

const PATH = { project_id: 'p1', job_id: 'j1', page_index: 0, view: 1 };
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const plain = (element: HTMLElement) => element.textContent?.replace(/\s/g, ' ') ?? '';
const templatesLoaded = () => screen.findByRole('listitem', { name: 'Обмазочная' });

beforeEach(() => {
  vi.clearAllMocks();
  mocks.canWrite.current = true;
  const { api } = mocks;
  api.listCadWaterproofingTemplates.mockResolvedValue({ data: [wetTemplate()] });
  api.createCadWaterproofingTemplate.mockResolvedValue({ data: wetTemplate() });
  api.putCadWetRoomDecisions.mockResolvedValue({ data: wetSheet() });
  api.createCadWetManualRoom.mockResolvedValue({ data: wetSheet() });
  api.deleteCadWetRoom.mockResolvedValue({ data: wetSheet() });
  api.deleteCadWetRoomLostDecisions.mockResolvedValue({ data: wetSheet() });
});

describe('мокрые помещения: показ', () => {
  it('итог с основаниями; пустых строк нет, неизвестный завод не показан нулём', () => {
    renderPanel({
      data: wetSheet({
        incomplete: true,
        totals: wetTotals({
          accepted: wetSum(3, 12, 6),
          requirement: wetSum(2, 8, 4),
          assumption: wetSum(1, 4, 2),
          unreviewed: wetSum(1, 4, null),
        }),
      }),
    });
    const total = plain(screen.getByRole('region', { name: 'Итог листа' }));
    expect(total).toContain('18 м²');
    expect(total).toContain('3 помещения · пол 12 м² + стены 6 м²');
    expect(total).toContain('По требованию проекта');
    expect(total).not.toContain('По решению владельца');
    expect(total).toContain('Итог неполный');
    const outside = plain(screen.getByLabelText('В итог не вошло'));
    expect(outside).toContain('Не проверено');
    // Завода у непроверенного ещё нет: назван пол, а не «всего».
    expect(outside).toContain('пол 4 м²');
    expect(outside).not.toMatch(/(^|\D)0 м²/);
  });

  it('не посчитано - сказано словами, нулей и кнопок принятия нет', () => {
    renderPanel({
      data: wetSheet({
        rooms: [],
        status: null,
        totals: wetTotals({ accepted: null }),
        warnings: [{ code: 'rooms_not_computed', room_ids: [] }],
      }),
    });
    expect(screen.getByText('Не посчитано: пересчитайте конструкции листа')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Итог листа' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Принять/ })).toBeNull();
  });

  it('сводка движка при посчитанных помещениях не показана', () => {
    const message = 'помещений 54, проверить 12; марок без замкнутого контура: 2';
    renderPanel({ data: wetSheet({ status: 'partial', message }) });
    expect(screen.getByText('Помещения посчитаны не полностью')).toBeInTheDocument();
    expect(screen.queryByText(message)).toBeNull();
  });

  it('расчёт без результата: причина движка и сервера показана', () => {
    const empty = { rooms: [], totals: wetTotals({ accepted: null }) };
    const { update } = renderPanel({
      data: wetSheet({ ...empty, status: 'not_floor', message: 'на виде нет марок помещений' }),
    });
    expect(screen.getByText('на виде нет марок помещений')).toBeInTheDocument();
    update({
      data: wetSheet({
        ...empty,
        status: 'missing',
        message: 'на виде нет стен: помещения не построены',
        warnings: [{ code: 'rooms_not_computed', room_ids: [] }],
      }),
    });
    expect(screen.getByText('на виде нет стен: помещения не построены')).toBeInTheDocument();
  });

  it('ведомость не прочиталась: причина и повтор', () => {
    const { props } = renderPanel({ data: null, loadError: 'Сервер недоступен.' });
    expect(screen.getByRole('alert')).toHaveTextContent('Сервер недоступен.');
    fireEvent.click(button('Повторить'));
    expect(props.onReload).toHaveBeenCalled();
  });

  it('без права записи - только просмотр', async () => {
    mocks.canWrite.current = false;
    renderPanel({
      activeId: 'r1',
      data: wetSheet({ unplaced: [wetMark()], expl_unplaced: [wetExpl()], lost_decisions: 2 }),
    });
    await templatesLoaded();
    expect(screen.queryByRole('combobox')).toBeNull();
    expect(screen.getByRole('listitem', { name: '1-2/3 · С/У' })).toBeInTheDocument();
    for (const name of [
      /Принять/,
      /Исключить/,
      /Обвести/,
      /Не считать/,
      /Удалить/,
      /Изменить/,
      /состав$/,
    ]) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(plain(screen.getByRole('listitem', { name: '101 · С/у' }))).toContain('двери 0,8 м');
  });

  it('место принято и на другом виде листа: сказано, на каком', () => {
    renderPanel({
      data: wetSheet({
        rooms: [wetRoom({ decision: 'accepted', conflict: true, overlaps_views: [2] })],
      }),
    });
    expect(screen.getByText(/Уже принято на другом виде листа \(вид 2\)/)).toBeInTheDocument();
    expect(screen.queryByText(/два решения/)).toBeNull();
  });

  it('незнакомое предупреждение сервера не роняет раздел', () => {
    renderPanel({
      data: wetSheet({ warnings: [{ code: 'level_missing' as 'frame_missing', room_ids: [] }] }),
    });
    expect(screen.getByText(/Есть замечание к листу/)).toBeInTheDocument();
  });
});

describe('мокрые помещения: решения', () => {
  it('«Принять все» шлёт только помещения без замечаний, с видом, владельцем и составом', async () => {
    renderPanel({
      data: wetSheet({
        rooms: [
          wetRoom(),
          wetRoom({ id: 'r2', mark: '102' }),
          wetRoom({ id: 'r3', mark: '103', status: 'check', reasons: ['gap_unknown'] }),
          wetRoom({ id: 'r4', mark: '104', decision: 'excluded' }),
        ],
      }),
    });
    await templatesLoaded();
    fireEvent.click(button('Принять все: 2'));
    await waitFor(() =>
      expect(mocks.api.putCadWetRoomDecisions).toHaveBeenCalledWith(
        expect.objectContaining({
          path: PATH,
          body: {
            walls_sha256: 'sha-1',
            decisions: ['r1', 'r2'].map((room_id) => ({
              room_id,
              decision: 'accepted',
              room_class: 'bathroom',
              owner: 'apartment',
              template_id: 't1',
            })),
          },
        }),
      ),
    );
  });

  it('владелец не определён: пока его не выбрали, принять нельзя', async () => {
    renderPanel({ data: wetSheet({ rooms: [wetRoom({ owner: null, auto_owner: null })] }) });
    await templatesLoaded();
    expect(button('Принять все: 1')).toBeDisabled();
    fireEvent.change(screen.getByRole('combobox', { name: /Чьи помещения/ }), {
      target: { value: 'mop' },
    });
    fireEvent.click(button('Принять все: 1'));
    await waitFor(() => expect(mocks.api.putCadWetRoomDecisions).toHaveBeenCalled());
    expect(mocks.api.putCadWetRoomDecisions.mock.calls[0]?.[0].body.decisions[0].owner).toBe('mop');
  });

  it('составов несколько: человек выбирает; нет ни одного - так и сказано', async () => {
    mocks.api.listCadWaterproofingTemplates.mockResolvedValue({
      data: [wetTemplate(), wetTemplate({ id: 't2', name: 'Рулонная' })],
    });
    const { update } = renderPanel();
    await templatesLoaded();
    expect(button('Принять все: 1')).toBeDisabled();
    fireEvent.change(screen.getByRole('combobox', { name: /^Состав:/ }), {
      target: { value: 't2' },
    });
    expect(button('Принять все: 1')).toBeEnabled();

    update({ data: wetSheet({ rooms: [wetRoom({ owner: 'tenant' })] }) });
    expect(button('Принять без состава: 1')).toBeEnabled();
    expect(screen.getByText(/Подходящего состава нет/)).toBeInTheDocument();
  });

  it('составы не прочитались: принимать нельзя', async () => {
    mocks.api.listCadWaterproofingTemplates.mockRejectedValue({ detail: { code: 'INTERNAL' } });
    renderPanel();
    expect(await screen.findByText(/Не удалось загрузить составы/)).toBeInTheDocument();
    expect(button('Принять все: 1')).toBeDisabled();
  });

  it('больше 200 помещений - двумя заходами', async () => {
    const rooms = Array.from({ length: 230 }, (_, at) => wetRoom({ id: `r${at}`, mark: `${at}` }));
    renderPanel({ data: wetSheet({ rooms }) });
    await templatesLoaded();
    fireEvent.click(button('Принять 200 из 230'));
    await waitFor(() => expect(mocks.api.putCadWetRoomDecisions).toHaveBeenCalled());
    expect(mocks.api.putCadWetRoomDecisions.mock.calls[0]?.[0].body.decisions).toHaveLength(200);
  });

  it('помещение с замечанием принимают по одному; исключение - без вида, владельца и состава', async () => {
    renderPanel({
      activeId: 'r1',
      data: wetSheet({
        rooms: [wetRoom({ status: 'check', reasons: ['gap_unknown'], openings: [] })],
      }),
    });
    await templatesLoaded();
    expect(screen.getByText('Проверьте проёмы по чертежу.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Принять все/ })).toBeNull();
    fireEvent.click(button('Принять: 101 · С/у'));
    await waitFor(() => expect(mocks.api.putCadWetRoomDecisions).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(button('Исключить: 101 · С/у')).toBeEnabled());
    fireEvent.click(button('Исключить: 101 · С/у'));
    await waitFor(() => expect(mocks.api.putCadWetRoomDecisions).toHaveBeenCalledTimes(2));
    expect(mocks.api.putCadWetRoomDecisions.mock.calls[1]?.[0].body.decisions).toEqual([
      { room_id: 'r1', decision: 'excluded' },
    ]);
  });

  it('масштаб не подтверждён: принимать нельзя, ручной контур удалить можно', async () => {
    renderPanel({
      activeId: 'm1',
      data: wetSheet({
        rooms: [wetRoom(), wetRoom({ id: 'm1', kind: 'manual', mark: '7', area_m2: null })],
        warnings: [{ code: 'frame_missing', room_ids: [] }],
      }),
    });
    await templatesLoaded();
    expect(button('Принять все: 1')).toBeDisabled();
    fireEvent.click(button(/Удалить контур: 7/));
    fireEvent.click(button('Удалить контур'));
    await waitFor(() =>
      expect(mocks.api.deleteCadWetRoom).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { ...PATH, room_id: 'm1' },
          query: { walls_sha256: 'sha-1' },
        }),
      ),
    );
  });

  it('расчёт обновился (409): причина и кнопка «Обновить»', async () => {
    mocks.api.putCadWetRoomDecisions.mockRejectedValue({ detail: { code: 'CAD_WET_OUTDATED' } });
    const { props } = renderPanel();
    await templatesLoaded();
    fireEvent.click(button('Принять все: 1'));
    fireEvent.click(await screen.findByRole('button', { name: 'Обновить' }));
    expect(props.onReload).toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Обновить' })).toBeNull();
  });

  it('решения без помещения удаляются после вопроса', async () => {
    renderPanel({ data: wetSheet({ lost_decisions: 2 }) });
    fireEvent.click(button('Удалить решения без помещения'));
    expect(mocks.api.deleteCadWetRoomLostDecisions).not.toHaveBeenCalled();
    fireEvent.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Удалить' }));
    await waitFor(() => expect(mocks.api.deleteCadWetRoomLostDecisions).toHaveBeenCalled());
  });
});

describe('мокрые помещения: ручной контур', () => {
  const contour = {
    points: [
      [0.1, 0.1],
      [0.2, 0.1],
      [0.2, 0.2],
      [0.1, 0.2],
    ] as [number, number][],
    sides: ['wall', 'door', 'wall', 'open'] as const,
  };
  const seed = {
    mark: '109',
    name: 'Постирочная',
    roomClass: 'laundry',
    owner: 'mop',
    markId: 'mark-001',
    kitchenOnly: false,
    replaces: null,
  } as const;

  it('марка без контура: «Обвести» передаёт, что о ней известно', () => {
    const onStart = vi.fn();
    renderPanel({
      data: wetSheet({ unplaced: [wetMark()] }),
      manual: wetManual({ onStart }),
    });
    fireEvent.click(button('Обвести: 109 · Постирочная'));
    expect(onStart).toHaveBeenCalledWith(seed);
  });

  it('«Не считать» и «Вернуть» идут по id марки', async () => {
    renderPanel({
      data: wetSheet({
        unplaced: [
          wetMark(),
          wetMark({ id: 'mark-002', mark: '110', decision: 'excluded', unresolved: false }),
        ],
      }),
    });
    fireEvent.click(button('Не считать: 109 · Постирочная'));
    await waitFor(() => expect(mocks.api.putCadWetRoomDecisions).toHaveBeenCalled());
    expect(mocks.api.putCadWetRoomDecisions.mock.calls[0]?.[0].body.decisions).toEqual([
      { room_id: 'mark-001', decision: 'excluded' },
    ]);
    expect(screen.queryByRole('button', { name: /Вернуть/ })).toBeNull();
    fireEvent.click(button('Не считаем: 1'));
    await waitFor(() => expect(button('Вернуть: 110 · Постирочная')).toBeEnabled());
    fireEvent.click(button('Вернуть: 110 · Постирочная'));
    await waitFor(() =>
      expect(mocks.api.deleteCadWetRoom).toHaveBeenCalledWith(
        expect.objectContaining({ path: { ...PATH, room_id: 'mark-002' } }),
      ),
    );
  });

  it('марка кухни целиком: обводят только кухонную зону', () => {
    renderPanel({
      manual: wetManual({
        seed: { ...seed, roomClass: 'kitchen', kitchenOnly: true },
        contour,
      }),
    });
    const select = screen.getByRole('combobox', { name: 'Вид помещения' });
    expect(within(select).getAllByRole('option')).toHaveLength(1);
  });

  it('сохраняются контур и только стороны без завода', async () => {
    const onCancel = vi.fn();
    renderPanel({ manual: wetManual({ seed, contour, onCancel }) });
    await templatesLoaded();
    fireEvent.click(button('Сохранить'));
    await waitFor(() => expect(onCancel).toHaveBeenCalled());
    expect(mocks.api.createCadWetManualRoom.mock.calls[0]?.[0].body).toEqual({
      walls_sha256: 'sha-1',
      mark: '109',
      name: 'Постирочная',
      contour: contour.points,
      edges: [
        { index: 1, kind: 'door' },
        { index: 3, kind: 'open' },
      ],
      room_class: 'laundry',
      owner: 'mop',
      template_id: 't1',
      mark_id: 'mark-001',
    });
  });

  it('линии пересекаются: сохранить нельзя', async () => {
    const [a, b, c, d] = contour.points as [
      [number, number],
      [number, number],
      [number, number],
      [number, number],
    ];
    renderPanel({ manual: wetManual({ seed, contour: { ...contour, points: [a, c, b, d] } }) });
    await templatesLoaded();
    expect(screen.getByText(/Линии контура пересекаются/)).toBeInTheDocument();
    expect(button('Сохранить')).toBeDisabled();
  });
});

describe('составы гидроизоляции', () => {
  it('новый состав из группы: вид и владелец подставлены, чисел нет', async () => {
    renderPanel({ data: wetSheet({ rooms: [wetRoom({ owner: 'tenant' })] }) });
    await templatesLoaded();
    fireEvent.click(button('Создать состав'));
    const form = within(screen.getByRole('form', { name: 'Новый состав' }));
    expect(form.getByRole('checkbox', { name: 'Санузлы и душевые' })).toBeChecked();
    expect(form.getByRole('checkbox', { name: 'Арендаторы' })).toBeChecked();
    for (const name of ['Число слоёв', 'Толщина, мм', 'Завод на стены, мм']) {
      expect(form.getByRole('textbox', { name })).toHaveValue('');
    }
    fireEvent.click(form.getByRole('button', { name: 'Создать состав' }));
    expect(form.getByText('Укажите высоту; 0 — на стены не заводится')).toBeInTheDocument();
    expect(mocks.api.createCadWaterproofingTemplate).not.toHaveBeenCalled();

    const fill = (name: string, value: string) =>
      fireEvent.change(form.getByRole('textbox', { name }), { target: { value } });
    fill('Название состава', 'Для арендаторов');
    fill('Работа', 'Гидроизоляция');
    fill('Материал', 'Мастика');
    fill('Число слоёв', '2');
    fill('Завод на стены, мм', '150');
    fireEvent.change(form.getByRole('combobox', { name: 'Основание' }), {
      target: { value: 'assumption' },
    });
    fireEvent.click(form.getByRole('button', { name: 'Создать состав' }));
    await waitFor(() =>
      expect(mocks.api.createCadWaterproofingTemplate).toHaveBeenCalledWith(
        expect.objectContaining({
          body: {
            scope: 'rooms',
            name: 'Для арендаторов',
            work: 'Гидроизоляция',
            material: 'Мастика',
            coats: 2,
            thickness_mm: null,
            upstand_mm: 150,
            basis: 'assumption',
            room_classes: ['bathroom'],
            owners: ['tenant'],
          },
        }),
      ),
    );
    await waitFor(() => expect(screen.queryByRole('form')).toBeNull());
  });

  it('название занято: отказ у поля названия, введённое цело', async () => {
    mocks.api.createCadWaterproofingTemplate.mockRejectedValue({
      detail: { code: 'CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN' },
    });
    mocks.api.updateCadWaterproofingTemplate.mockRejectedValue({
      detail: { code: 'CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN' },
    });
    renderPanel();
    await templatesLoaded();
    fireEvent.click(button('Изменить состав: Обмазочная'));
    fireEvent.click(button('Сохранить'));
    const field = screen.getByRole('textbox', { name: 'Название состава' });
    await waitFor(() => expect(field).toHaveAttribute('aria-invalid', 'true'));
    expect(field).toHaveValue('Обмазочная');
  });
});
