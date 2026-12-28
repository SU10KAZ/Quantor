import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ putCadWetRoomDecisions: vi.fn() }));

vi.mock('@quantor/api-client', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...api,
}));

import { WET_PARAMS, wetSheet } from '@/components/cad/wet/wet-fixtures';

import { usePutCadWetDecisions, wetKeys } from './wet-queries';

describe('решение по мокрому помещению', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.putCadWetRoomDecisions.mockResolvedValue({ data: wetSheet({ message: 'после записи' }) });
  });

  it('другие виды той же страницы перечитаются, открытый вид и другие страницы - нет', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const own = wetKeys.view(WET_PARAMS);
    const neighbour = wetKeys.view({ ...WET_PARAMS, view: 2 });
    const otherPage = wetKeys.view({ ...WET_PARAMS, pageIndex: 1, view: 2 });
    for (const key of [own, neighbour, otherPage]) client.setQueryData(key, wetSheet());

    const { result } = renderHook(() => usePutCadWetDecisions(), { wrapper });
    act(() =>
      result.current.mutate({
        params: WET_PARAMS,
        body: { walls_sha256: 'sha-1', decisions: [{ room_id: 'r1', decision: 'excluded' }] },
      }),
    );
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(client.getQueryState(neighbour)?.isInvalidated).toBe(true);
    expect(client.getQueryState(own)?.isInvalidated).toBe(false);
    expect(client.getQueryData(own)).toMatchObject({ message: 'после записи' });
    expect(client.getQueryState(otherPage)?.isInvalidated).toBe(false);
  });
});
