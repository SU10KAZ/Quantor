import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import type { FC, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ readCadRoof: vi.fn(), putCadRoofDecision: vi.fn() }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...api,
}));

import { ROOF_PARAMS, roofSheet } from '@/components/cad/roof/roof-fixtures';
import { roofKeys, usePutCadRoofDecision } from '@/lib/cad/roof-queries';

import { useWorkspaceCadRoof } from './useWorkspaceCadRoof';

const FRAME = { originX: 100, originY: 500, mmPerPt: 10 };
const PAGE = { width: 1000, height: 1000 };

type Input = Parameters<typeof useWorkspaceCadRoof>[0];

const INPUT: Input = {
  params: ROOF_PARAMS,
  frame: FRAME,
  pageSize: PAGE,
  load: true,
  open: true,
  wallsStamp: 'a',
};

const render = (initial: Partial<Input> = {}) => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 30_000 } },
  });
  const wrapper: FC<{ children: ReactNode }> = ({ children }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook((props: Input) => useWorkspaceCadRoof(props), {
    wrapper,
    initialProps: { ...INPUT, ...initial },
  });
};

const loaded = () => waitFor(() => expect(api.readCadRoof).toHaveBeenCalled());

describe('раздел «Кровля»: состояние', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.readCadRoof.mockResolvedValue({ data: roofSheet() });
  });

  it('раздел и рисование есть у листа кровли', async () => {
    const { result } = render();
    await waitFor(() => expect(result.current.side).not.toBeNull());
    expect(result.current.painter(true)).not.toBeNull();
  });

  it('не кровля: раздела и слоя нет', async () => {
    api.readCadRoof.mockResolvedValue({
      data: roofSheet({ status: 'not_roof', is_roof_sheet: false, areas: [] }),
    });
    const { result } = render();
    await loaded();
    expect(result.current.side).toBeNull();
    expect(result.current.painter(true)).toBeNull();
  });

  it('вне раздела «Кровля» чертёж не меняется', async () => {
    const { result } = render({ open: false });
    await waitFor(() => expect(result.current.side).not.toBeNull());
    expect(result.current.painter(true)).toBeNull();
  });

  it('без вида и до открытия CAD запросов нет', () => {
    render({ params: null });
    render({ load: false });
    expect(api.readCadRoof).not.toHaveBeenCalled();
  });

  it('новый расчёт конструкций перечитывает ведомость, тот же - нет', async () => {
    const { result, rerender } = render({ wallsStamp: undefined });
    await waitFor(() => expect(result.current.side).not.toBeNull());
    // Первый известный отпечаток - не смена.
    rerender({ ...INPUT, wallsStamp: 'a' });
    rerender({ ...INPUT, wallsStamp: 'a' });
    expect(api.readCadRoof).toHaveBeenCalledTimes(1);
    rerender({ ...INPUT, wallsStamp: 'b' });
    await waitFor(() => expect(api.readCadRoof).toHaveBeenCalledTimes(2));
  });

  it('пересчёт закончился, пока был открыт другой лист', async () => {
    const other = { ...ROOF_PARAMS, pageIndex: 1 };
    const { rerender } = render();
    await loaded();
    rerender({ ...INPUT, params: other, wallsStamp: 'z' });
    await waitFor(() => expect(api.readCadRoof).toHaveBeenCalledTimes(2));
    rerender({ ...INPUT, wallsStamp: 'b' });
    await waitFor(() => expect(api.readCadRoof).toHaveBeenCalledTimes(3));
  });
});

describe('решение по участку: переключение листа во время записи', () => {
  it('ответ листа A ложится в кэш листа A, кэш листа B не тронут', async () => {
    const other = { ...ROOF_PARAMS, pageIndex: 1 };
    const client = new QueryClient();
    client.setQueryData(roofKeys.view(ROOF_PARAMS), roofSheet());
    client.setQueryData(roofKeys.view(other), roofSheet({ page_index: 1 }));
    let answer: (value: unknown) => void = () => undefined;
    api.putCadRoofDecision.mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    const wrapper: FC<{ children: ReactNode }> = ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    // Параметры вида меняются под тем же хуком, как при переключении листа.
    const { result, rerender } = renderHook(
      (params: typeof ROOF_PARAMS) => ({ params, put: usePutCadRoofDecision() }),
      { wrapper, initialProps: ROOF_PARAMS },
    );
    result.current.put.mutate({
      params: result.current.params,
      areaId: 'r1',
      body: { decision: 'accepted', template_id: null, walls_sha256: 'sha-1' },
    });
    await waitFor(() => expect(api.putCadRoofDecision).toHaveBeenCalled());
    rerender(other);
    answer({ data: roofSheet({ accepted_m2: 50 }) });
    await waitFor(() => expect(result.current.put.isSuccess).toBe(true));

    expect(client.getQueryData(roofKeys.view(ROOF_PARAMS))).toMatchObject({ accepted_m2: 50 });
    expect(client.getQueryData(roofKeys.view(other))).toMatchObject({
      page_index: 1,
      accepted_m2: 0,
    });
  });
});
