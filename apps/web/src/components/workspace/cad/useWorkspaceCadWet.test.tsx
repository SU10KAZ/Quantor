import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { FC, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ readCadWetRooms: vi.fn() }));
const media = vi.hoisted(() => ({ compact: false }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...api,
}));
vi.mock('@/lib/use-compact', () => ({ useCompact: () => media.compact }));
vi.mock('./useWallSnapIndex', () => ({ useWallSnapIndex: () => null }));

import { WET_PARAMS, wetRoom, wetSheet } from '@/components/cad/wet/wet-fixtures';
import { cadToNormalized } from '@/lib/cad/frame';
import { wetKeys } from '@/lib/cad/wet-queries';
import { Camera } from '@/lib/viewer/camera';

import { useWorkspaceCadWet } from './useWorkspaceCadWet';

const FRAME = { originX: 100, originY: 500, mmPerPt: 10 };
const PAGE = { width: 1000, height: 1000 };
type Input = Parameters<typeof useWorkspaceCadWet>[0];

const SEED = {
  mark: '9',
  name: '',
  roomClass: null,
  owner: null,
  markId: null,
  kitchenOnly: false,
  replaces: null,
};
const SQUARE: [number, number][] = [
  [0.1, 0.1],
  [0.2, 0.1],
  [0.2, 0.2],
  [0.1, 0.2],
];

const render = (patch: Partial<Input> = {}) => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 30_000 } },
  });
  const wrapper: FC<{ children: ReactNode }> = ({ children }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const input: Input = {
    params: WET_PARAMS,
    preview: null,
    frame: FRAME,
    pageSize: PAGE,
    camera: new Camera(),
    viewportSize: () => ({ width: 800, height: 600 }),
    load: true,
    open: true,
    blocked: false,
    onShowPlan: vi.fn(),
    ...patch,
  };
  const hook = renderHook((props: Input) => useWorkspaceCadWet(props), {
    wrapper,
    initialProps: input,
  });
  return { ...hook, client, input };
};

beforeEach(() => {
  vi.clearAllMocks();
  media.compact = false;
  api.readCadWetRooms.mockResolvedValue({ data: wetSheet() });
});

describe('раздел «Мокрые помещения»: состояние', () => {
  it('есть у плана этажа; вне раздела чертёж не меняется', async () => {
    const { result, rerender, input } = render();
    await waitFor(() => expect(result.current.side).not.toBeNull());
    expect(result.current.painter(true)).not.toBeNull();
    rerender({ ...input, open: false });
    expect(result.current.painter(true)).toBeNull();
    expect(result.current.picker).toBeNull();
  });

  it('не план этажа и конструкции не считались: раздела нет', async () => {
    api.readCadWetRooms.mockResolvedValue({ data: wetSheet({ status: 'not_floor', rooms: [] }) });
    const first = render();
    await waitFor(() => expect(api.readCadWetRooms).toHaveBeenCalled());
    expect(first.result.current.side).toBeNull();
    api.readCadWetRooms.mockRejectedValue({ detail: { code: 'NOT_FOUND' } });
    const second = render();
    await waitFor(() => expect(api.readCadWetRooms).toHaveBeenCalledTimes(2));
    expect(second.result.current.side).toBeNull();
  });

  it('другой отказ чтения виден в разделе', async () => {
    api.readCadWetRooms.mockRejectedValue({ detail: { code: 'INTERNAL_ERROR' } });
    const { result } = render();
    await waitFor(() => expect(result.current.side?.loadError).toBeTruthy());
    expect(result.current.side?.data).toBeNull();
  });

  it('щелчок по плану выбирает помещение; после пересчёта выбор снят', async () => {
    const { result, client } = render();
    await waitFor(() => expect(result.current.picker).not.toBeNull());
    const [x, y] = cadToNormalized(FRAME, PAGE, 1000, 1000);
    const id = result.current.picker?.index.hit({ x, y }, 0.001) ?? null;
    expect(id).toBe('r1');
    act(() => result.current.picker?.onPick(id));
    expect(result.current.side?.activeId).toBe('r1');
    act(() => {
      client.setQueryData(
        wetKeys.view(WET_PARAMS),
        wetSheet({ walls_sha256: 'sha-2', rooms: [wetRoom({ mark: '205' })] }),
      );
    });
    await waitFor(() => expect(result.current.side?.data?.walls_sha256).toBe('sha-2'));
    expect(result.current.side?.activeId).toBeNull();
  });
});

describe('ручная обводка', () => {
  it('рисование, контур, стороны щелчком и отмена', async () => {
    const { result } = render();
    await waitFor(() => expect(result.current.side).not.toBeNull());
    act(() => result.current.side?.manual.onStart(SEED));
    expect(result.current.capture).not.toBeNull();
    expect(result.current.picker).toBeNull();
    act(() => result.current.capture?.onComplete(SQUARE));
    expect(result.current.capture).toBeNull();
    expect(result.current.side?.manual.contour?.sides).toEqual(['wall', 'wall', 'wall', 'wall']);
    act(() => result.current.picker?.onPick('1'));
    expect(result.current.side?.manual.contour?.sides[1]).toBe('door');
    act(() => result.current.picker?.onPick('1'));
    act(() => result.current.side?.manual.onSideChange(3, 'door'));
    expect(result.current.side?.manual.contour?.sides).toEqual(['wall', 'open', 'wall', 'door']);
    act(() => result.current.side?.manual.onCancel());
    expect(result.current.side?.manual.seed).toBeNull();
  });

  it('другой лист начатую обводку не получает', async () => {
    const { result, rerender, input } = render();
    await waitFor(() => expect(result.current.side).not.toBeNull());
    act(() => result.current.side?.manual.onStart(SEED));
    act(() => result.current.capture?.onComplete(SQUARE));
    rerender({ ...input, params: { ...WET_PARAMS, pageIndex: 1 } });
    await waitFor(() => expect(result.current.side).not.toBeNull());
    expect(result.current.side?.manual.seed).toBeNull();
  });

  it('узкий экран, нет масштаба, лист занят: причина названа', async () => {
    media.compact = true;
    const narrow = render();
    await waitFor(() => expect(narrow.result.current.side).not.toBeNull());
    expect(narrow.result.current.side?.manual.disabledReason).toMatch(/на широком экране/);
    media.compact = false;
    const bare = render({ frame: null });
    await waitFor(() => expect(bare.result.current.side).not.toBeNull());
    expect(bare.result.current.side?.manual.disabledReason).toMatch(/Масштаб/);
    const busy = render({ blocked: true });
    await waitFor(() => expect(busy.result.current.side).not.toBeNull());
    expect(busy.result.current.side?.manual.disabledReason).toMatch(/закончите начатое/);
    expect(busy.result.current.picker).toBeNull();
  });
});
