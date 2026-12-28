import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { FC } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  readCadWetRooms: vi.fn(),
  createCadWetManualRoom: vi.fn(),
  listCadWaterproofingTemplates: vi.fn(),
}));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...api,
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => true }));
vi.mock('@/lib/use-compact', () => ({ useCompact: () => false }));
vi.mock('./useWallSnapIndex', () => ({ useWallSnapIndex: () => null }));

import type { CadWetRoomRead, CadWetSheetRead } from '@quantor/api-client';

import {
  WET_PARAMS,
  wetMark,
  wetRoom,
  wetSheet,
  wetTemplate,
} from '@/components/cad/wet/wet-fixtures';
import { WetPanel } from '@/components/cad/wet/WetPanel';
import type { ICadFrame } from '@/lib/cad/frame';
import { wetKeys } from '@/lib/cad/wet-queries';
import { Camera } from '@/lib/viewer/camera';

import { useWorkspaceCadWet } from './useWorkspaceCadWet';

const FRAME: ICadFrame = { originX: 100, originY: 500, mmPerPt: 10 };
const PAGE = { width: 1000, height: 1000 };
const camera = new Camera();
const viewportSize = () => ({ width: 800, height: 600 });
const onShowPlan = () => undefined;
const SQUARE: [number, number][] = [
  [0.1, 0.1],
  [0.2, 0.1],
  [0.2, 0.2],
  [0.1, 0.2],
];

/** Раздел вместе со своим состоянием: контур «рисует» кнопка. */
const Sheet: FC<{ readonly frame: ICadFrame }> = ({ frame }) => {
  const { side, capture } = useWorkspaceCadWet({
    params: WET_PARAMS,
    preview: null,
    frame,
    pageSize: PAGE,
    camera,
    viewportSize,
    load: true,
    open: true,
    blocked: false,
    onShowPlan,
  });
  return (
    <>
      {capture && (
        <button type="button" onClick={() => capture.onComplete(SQUARE)}>
          замкнуть
        </button>
      )}
      <output data-testid="active">{side?.activeId ?? ''}</output>
      {side && <WetPanel {...side} />}
    </>
  );
};

const button = (name: string | RegExp) => screen.getByRole('button', { name });

const mount = async (first: CadWetSheetRead) => {
  api.readCadWetRooms.mockResolvedValue({ data: first });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 30_000 } },
  });
  const tree = (frame: ICadFrame) => (
    <QueryClientProvider client={client}>
      <Sheet frame={frame} />
    </QueryClientProvider>
  );
  const view = render(tree(FRAME));
  await screen.findByRole('listitem', { name: 'Обмазочная' });
  return {
    /** Стены пересчитали: пришла новая ведомость. */
    recalc: async (sheet: Partial<CadWetSheetRead>, frame = FRAME) => {
      act(() => {
        client.setQueryData(
          wetKeys.view(WET_PARAMS),
          wetSheet({ walls_sha256: 'sha-2', ...sheet }),
        );
      });
      view.rerender(tree(frame));
      await waitFor(() => expect(button('Сохранить')).toBeEnabled());
    },
  };
};

const save = async () => {
  fireEvent.click(button('Сохранить'));
  await waitFor(() => expect(api.createCadWetManualRoom).toHaveBeenCalled());
  return api.createCadWetManualRoom.mock.calls[0]?.[0].body;
};
const drawMark = (label: string) => {
  fireEvent.click(button(`Обвести: ${label}`));
  fireEvent.click(button('замкнуть'));
};
/** Помещение с неверным контуром: его обводят заново. */
const CHECK: Partial<CadWetRoomRead> = { status: 'check', reasons: ['area_mismatch'] };
const LOST = /Пометка на листе изменилась/;

beforeEach(() => {
  vi.clearAllMocks();
  api.createCadWetManualRoom.mockResolvedValue({ data: wetSheet({ walls_sha256: 'sha-2' }) });
  api.listCadWaterproofingTemplates.mockResolvedValue({ data: [wetTemplate()] });
});

describe('ручная обводка и пересчёт стен', () => {
  it('марка сменила номер в списке: уходит её новый id, введённое цело', async () => {
    const { recalc } = await mount(wetSheet({ unplaced: [wetMark()] }));
    drawMark('109 · Постирочная');
    fireEvent.change(screen.getByRole('textbox', { name: 'Название' }), {
      target: { value: 'Моё название' },
    });
    await recalc({
      unplaced: [
        // Прежний id теперь у чужой марки, а тот же номер есть и в условных обозначениях.
        wetMark({ mark: '205', mark_mm: [1000, 1000] }),
        wetMark({ id: 'mark-002', mark_mm: [9000, 4000] }),
        wetMark({ id: 'mark-003', mark_mm: [6010, 1000] }),
        wetMark({ id: 'mark-004', room_class: 'bathroom' }),
      ],
    });
    expect(screen.queryByText(LOST)).toBeNull();
    expect(await save()).toMatchObject({
      walls_sha256: 'sha-2',
      mark_id: 'mark-003',
      mark: '109',
      name: 'Моё название',
      contour: SQUARE,
    });
  });

  it('место марки сверяется на листе: у нового расчёта своё начало координат', async () => {
    const { recalc } = await mount(wetSheet({ unplaced: [wetMark()] }));
    drawMark('109 · Постирочная');
    await recalc(
      { unplaced: [wetMark({ id: 'mark-007', mark_mm: [5000, 1000] })] },
      { ...FRAME, originX: 200 },
    );
    expect(await save()).toMatchObject({ mark_id: 'mark-007' });
  });

  it('марка пропала: контур уходит без привязки, об этом сказано', async () => {
    const { recalc } = await mount(wetSheet({ unplaced: [wetMark()] }));
    drawMark('109 · Постирочная');
    await recalc({
      unplaced: [wetMark({ mark: '205' }), wetMark({ id: 'mark-002', mark_mm: [6000, 1400] })],
    });
    expect(screen.getByText(LOST)).toBeInTheDocument();
    expect(await save()).toMatchObject({ mark_id: null, contour: SQUARE });
  });

  it('прежний контур после пересчёта найден заново: открывается он, а не чужой', async () => {
    const { recalc } = await mount(wetSheet({ rooms: [wetRoom(CHECK)] }));
    fireEvent.click(button('Показать на плане: 101 · С/у'));
    fireEvent.click(button('Обвести вручную: 101 · С/у'));
    fireEvent.click(button('замкнуть'));
    const rooms = [
      wetRoom({ ...CHECK, mark: '205', mark_mm: [5000, 5000] }),
      wetRoom({ ...CHECK, id: 'r2' }),
    ];
    api.createCadWetManualRoom.mockResolvedValue({
      data: wetSheet({ walls_sha256: 'sha-2', rooms }),
    });
    await recalc({ rooms });
    expect(screen.getByText(/исключите прежний контур/)).toBeInTheDocument();
    expect(await save()).toMatchObject({ mark_id: null });
    await waitFor(() => expect(screen.getByTestId('active')).toHaveTextContent('r2'));
  });

  it('прежний контур пропал: ничего чужого не открывается, об этом сказано', async () => {
    const { recalc } = await mount(wetSheet({ rooms: [wetRoom(CHECK)] }));
    fireEvent.click(button('Показать на плане: 101 · С/у'));
    fireEvent.click(button('Обвести вручную: 101 · С/у'));
    fireEvent.click(button('замкнуть'));
    await recalc({ rooms: [wetRoom({ ...CHECK, mark: '205', mark_mm: [5000, 5000] })] });
    expect(screen.queryByText(/исключите прежний контур/)).toBeNull();
    expect(screen.getByText(/Прежний контур на листе изменился/)).toBeInTheDocument();
    await save();
    await waitFor(() => expect(screen.queryByRole('form')).toBeNull());
    expect(screen.getByTestId('active')).toBeEmptyDOMElement();
  });
});
