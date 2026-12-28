import * as client from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { FC, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import * as queries from '@/lib/queries';
import { Camera } from '@/lib/viewer/camera';

import { sourceDetail, sourceRow } from './fixtures';
import { useWorkspaceSources } from './useWorkspaceSources';

vi.mock('@/lib/queries', async (importOriginal) => ({
  ...(await importOriginal<typeof queries>()),
  useFeatures: vi.fn(),
}));
vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof client>()),
  readTenderSourceSheets: vi.fn(),
  readTenderSourceSheet: vi.fn(),
}));

const camera = new Camera();

const mount = () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper: FC<{ children: ReactNode }> = ({ children }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  return renderHook(
    ({ pageIndex }) =>
      useWorkspaceSources({
        projectId: 'p1',
        revisionId: 'r1',
        pageIndex,
        page: { pageIndex, width: 1000, height: 500 },
        camera,
        viewportSize: () => ({ width: 800, height: 600 }),
      }),
    { wrapper, initialProps: { pageIndex: 0 } },
  );
};

const answer = (value: unknown) => Promise.resolve(value) as never;

describe('useWorkspaceSources', () => {
  beforeEach(() => {
    vi.mocked(queries.useFeatures).mockReturnValue({ 'tender.exchange': true });
    vi.mocked(client.readTenderSourceSheets).mockReset();
    vi.mocked(client.readTenderSourceSheet).mockReset();
    vi.mocked(client.readTenderSourceSheets).mockImplementation(() =>
      answer({ data: { sheets: [sourceRow()] } }),
    );
    vi.mocked(client.readTenderSourceSheet).mockImplementation(() =>
      answer({ data: sourceDetail(), response: { status: 200 } }),
    );
  });

  it('без флага запросов нет', () => {
    vi.mocked(queries.useFeatures).mockReturnValue({});
    const { result } = mount();
    expect(result.current.active).toBe(false);
    expect(result.current.painter).toBeNull();
    expect(client.readTenderSourceSheets).not.toHaveBeenCalled();
  });

  it('подписи листов, сети и отметки на открытом листе', async () => {
    const { result } = mount();
    await waitFor(() => expect(result.current.painter).not.toBeNull());
    expect(result.current.pages.get(0)).toMatchObject({
      label: 'Секция 1, Секция 2 и ещё 1',
      badges: [{ label: 'ЭОМ · план', tone: 'accent' }],
      views: [{ view_key: 'r1:0:1', label: 'Секция 1' }],
      calcs: 1,
    });
    expect(result.current.active).toBe(true);
    const picker = result.current.picker;
    // Линия сети: кадр листа - мм от левого верхнего угла.
    expect(picker?.hit({ x: 0.7, y: 0.8 }, 0.005)?.object.kind).toBe('polyline');
  });

  it('щелчок по отметке выбирает наименьшую, по линии открывает плашку; смена листа сбрасывает', async () => {
    const { result, rerender } = mount();
    await waitFor(() => expect(result.current.picker).not.toBeNull());
    const click = (x: number, y: number) =>
      act(() => {
        const picker = result.current.picker;
        picker?.onPick(picker.hit({ x, y }, 0.005), { x: 1, y: 2 });
      });

    click(0.14, 0.26);
    expect(result.current.panel.selectedMarkId).toBe('v-1:1');
    expect(result.current.picker?.popover).toBeNull();

    click(0.7, 0.8);
    expect(result.current.panel.selectedMarkId).toBeNull();
    expect(result.current.picker?.popover).not.toBeNull();

    click(0.14, 0.26);
    rerender({ pageIndex: 1 });
    expect(result.current.panel.selectedMarkId).toBeNull();
    expect(result.current.active).toBe(false);
    expect(result.current.painter).toBeNull();
    rerender({ pageIndex: 0 });
    expect(result.current.panel.selectedMarkId).toBeNull();
    expect(client.readTenderSourceSheet).toHaveBeenCalledTimes(1);
  });

  it('видимость по расчётам и общий переключатель; выбор из панели включает и переводит камеру', async () => {
    const fit = vi.spyOn(camera, 'fitRect');
    const { result } = mount();
    await waitFor(() => expect(result.current.painter).not.toBeNull());

    act(() => result.current.panel.onCalcVisible('calc-1', false));
    expect(result.current.painter).toBeNull();
    expect(result.current.picker).toBeNull();
    act(() => result.current.panel.onCalcVisible('calc-1', true));
    act(() => result.current.panel.onOverlayChange(false));
    expect(result.current.painter).toBeNull();

    act(() => result.current.panel.onSelectMark('v-1:0'));
    expect(result.current.panel.overlayOn).toBe(true);
    expect(result.current.panel.selectedMarkId).toBe('v-1:0');
    expect(result.current.painter).not.toBeNull();
    expect(fit).toHaveBeenCalledWith(
      { x: 100, y: 100, width: 200, height: 100 },
      { width: 800, height: 600 },
      3,
    );
  });

  it('404 у листа - данных нет, не ошибка', async () => {
    vi.mocked(client.readTenderSourceSheet).mockImplementation(() =>
      answer({ error: { detail: { code: 'NOT_FOUND' } }, response: { status: 404 } }),
    );
    const { result } = mount();
    await waitFor(() => expect(client.readTenderSourceSheet).toHaveBeenCalled());
    await waitFor(() => expect(result.current.active).toBe(false));
    expect(result.current.panel.isError).toBe(false);
    expect(client.readTenderSourceSheet).toHaveBeenCalledTimes(1);
  });
});
