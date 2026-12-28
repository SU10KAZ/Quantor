import type * as ApiClient from '@quantor/api-client';
import type { CadMonolithSheetRead, CadPipelineSheetRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ICadViewParams } from '@/lib/cad/view-queries';

import type { IWorkspaceCadMonolith } from './types';
import { useSheetApproval } from './useSheetApproval';

const mocks = vi.hoisted(() => ({ approve: vi.fn() }));
vi.mock('@quantor/api-client', async (original) => ({
  ...(await original<typeof ApiClient>()),
  approveCadView: mocks.approve,
}));

type View = CadPipelineSheetRead['views'][number];

const view = (number: number, patch: Partial<View> = {}): View =>
  ({ view: number, has_dxf: true, approved: false, open_remarks: 0, ...patch }) as View;

const sheet = (page: number, views: View[], label: string | null = null): CadPipelineSheetRead =>
  ({
    page_index: page,
    page_label: label,
    convert: { job_id: `j${page}`, status: 'succeeded' },
    state: 'review',
    views,
  }) as CadPipelineSheetRead;

const params = (pageIndex: number, number = 1, jobId = `j${pageIndex}`): ICadViewParams => ({
  projectId: 'p',
  revisionId: 'r',
  jobId,
  attempt: 1,
  pageIndex,
  view: number,
});

const mount = (sheets: CadPipelineSheetRead[], at: ICadViewParams | null) => {
  const onOpen = vi.fn();
  const onOpenRemarks = vi.fn();
  const client = new QueryClient();
  const hook = renderHook(
    (props: { at: ICadViewParams | null }) =>
      useSheetApproval({ sheets, params: props.at, onOpen, onOpenRemarks }),
    {
      initialProps: { at },
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
  return { ...hook, onOpen, onOpenRemarks };
};

describe('useSheetApproval', () => {
  beforeEach(() => {
    mocks.approve.mockReset();
    mocks.approve.mockResolvedValue({ data: { id: 'd' } });
  });

  it('одобряет показанный вид и открывает следующий непроверенный лист', async () => {
    const { result, onOpen, rerender } = mount(
      [sheet(5, [view(1)]), sheet(6, [view(1, { approved: true })]), sheet(7, [view(1)], '8а')],
      params(5),
    );
    expect(result.current?.nextLabel).toBe('лист 8а');
    act(() => result.current?.onApprove());
    expect(onOpen).not.toHaveBeenCalled();
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    expect(onOpen.mock.calls[0]?.[0]).toMatchObject({ pageIndex: 7, view: 1, named: false });
    expect(mocks.approve.mock.calls[0]?.[0]).toMatchObject({ body: { attempt: 1 } });
    rerender({ at: params(7) });
    expect(result.current?.justApproved).toBe('Лист 6');
    act(() => result.current?.onBack());
    expect(onOpen.mock.calls[1]?.[0]).toMatchObject({ pageIndex: 5, view: 1 });
  });

  it('второй вид листа идёт раньше следующего листа', () => {
    const { result } = mount([sheet(5, [view(1), view(2)]), sheet(6, [view(1)])], params(5));
    expect(result.current?.nextLabel).toBe('вид 2');
  });

  it('человек ушёл с листа до ответа: его не перебрасывает', async () => {
    let answer: (value: unknown) => void = () => undefined;
    mocks.approve.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const { result, onOpen, rerender } = mount(
      [sheet(5, [view(1)]), sheet(6, [view(1)]), sheet(7, [view(1)])],
      params(5),
    );
    act(() => result.current?.onApprove());
    await waitFor(() => expect(result.current?.pending).toBe(true));
    rerender({ at: params(7) });
    await act(async () => answer({ data: { id: 'd' } }));
    await waitFor(() => expect(result.current?.pending).toBe(false));
    expect(onOpen).not.toHaveBeenCalled();
    expect(result.current?.justApproved).toBeNull();
  });

  it('два вида: пока ответ конвейера отстаёт, одобренный вид следующим не предлагается', async () => {
    const { result, onOpen, rerender } = mount(
      [sheet(5, [view(1), view(2)]), sheet(6, [view(1)])],
      params(5),
    );
    act(() => result.current?.onApprove());
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    expect(onOpen.mock.calls[0]?.[0]).toMatchObject({ pageIndex: 5, view: 2, named: true });
    rerender({ at: params(5, 2) });
    expect(result.current?.nextLabel).toBe('лист 7');
    expect(result.current?.justApproved).toBe('Лист 6, вид 1');
  });

  it('пометка не всплывает на том же листе другого прогона', async () => {
    const { result, onOpen, rerender } = mount(
      [sheet(5, [view(1)]), sheet(6, [view(1)])],
      params(5),
    );
    act(() => result.current?.onApprove());
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    rerender({ at: params(6) });
    expect(result.current?.justApproved).toBe('Лист 6');
    rerender({ at: params(6, 1, 'other') });
    expect(result.current).toBeNull();
  });

  it('открытые замечания запрещают одобрение и открываются отсюда', () => {
    const { result, onOpenRemarks } = mount([sheet(5, [view(1, { open_remarks: 2 })])], params(5));
    expect(result.current?.block).toContain('открытые замечания (2)');
    expect(result.current?.hasOpenRemarks).toBe(true);
    act(() => result.current?.onOpenRemarks());
    expect(onOpenRemarks).toHaveBeenCalledTimes(1);
  });

  it('отказ сервера показан, перехода нет', async () => {
    mocks.approve.mockRejectedValue(new Error('сеть'));
    const { result, onOpen } = mount([sheet(5, [view(1)]), sheet(6, [view(1)])], params(5));
    act(() => result.current?.onApprove());
    await waitFor(() => expect(result.current?.error).toBeTruthy());
    expect(onOpen).not.toHaveBeenCalled();
  });

  it('проверенный вид: только переход, без запроса', () => {
    const { result, onOpen } = mount(
      [sheet(5, [view(1, { approved: true })]), sheet(6, [view(1)])],
      params(5),
    );
    expect(result.current?.reviewed).toBe(true);
    act(() => result.current?.onNext());
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(mocks.approve).not.toHaveBeenCalled();
  });

  it('нет решения: вида нет, нет DXF, прежний прогон по ссылке, листа нет в очереди', () => {
    const rows = [sheet(5, [view(1)]), sheet(6, [view(1, { has_dxf: false })])];
    expect(mount(rows, null).result.current).toBeNull();
    expect(mount(rows, params(6)).result.current).toBeNull();
    expect(mount(rows, params(5, 1, 'old')).result.current).toBeNull();
    expect(mount(rows, params(9)).result.current).toBeNull();
  });

  it('конструкции, зоны или трассы упали: вид принимают; упал сам расчёт листа - нет', async () => {
    const row = sheet(5, [
      view(1, {
        walls: { status: 'failed' } as View['walls'],
        zones: { status: 'cancelled' } as View['zones'],
      }),
    ]);
    const failed: CadPipelineSheetRead = { ...row, state: 'failed' };
    const { result } = mount([failed], params(5));
    expect(result.current?.block).toBeNull();
    act(() => result.current?.onApprove());
    await waitFor(() => expect(mocks.approve).toHaveBeenCalledTimes(1));

    const convert = { job_id: 'j5', status: 'failed' } as CadPipelineSheetRead['convert'];
    expect(mount([{ ...failed, convert }], params(5)).result.current).toBeNull();
  });

  const maskSheet = (
    page: number,
    patch: Partial<CadMonolithSheetRead> = {},
  ): CadMonolithSheetRead =>
    ({
      id: `m${page}`,
      page_index: page + 1,
      mask_status: 'ready',
      has_masks: true,
      ...patch,
    }) as CadMonolithSheetRead;
  /** Лист КР прежнего задания: шагов сверки у него нет. */
  const maskState = (row: CadMonolithSheetRead) =>
    ({
      sheet: row,
      visible: true,
      masks: { elements: [{}] },
      masksLoading: false,
      masksError: null,
      updating: false,
      updateError: null,
      onSetStatus: vi.fn((_status: string, after?: () => void) => after?.()),
    }) as unknown as IWorkspaceCadMonolith;
  const mountMixed = (
    sheets: CadPipelineSheetRead[],
    rows: CadMonolithSheetRead[],
    at: ICadViewParams | null,
    mask: IWorkspaceCadMonolith | null,
  ) => {
    const onOpen = vi.fn();
    const client = new QueryClient();
    const masks = new Map(rows.map((row) => [row.page_index - 1, row]));
    const hook = renderHook(
      () => useSheetApproval({ sheets, masks, mask, params: at, onOpen, onOpenRemarks: vi.fn() }),
      {
        wrapper: ({ children }) => (
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
      },
    );
    return { ...hook, onOpen };
  };

  it('после листа АР предлагает лист КР, которого в конвейере нет', async () => {
    const { result, onOpen } = mountMixed(
      [sheet(5, [view(1)]), sheet(7, [view(1)])],
      [maskSheet(6)],
      params(5),
      null,
    );
    expect(result.current?.nextLabel).toBe('лист 7');
    act(() => result.current?.onApprove());
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    expect(onOpen.mock.calls[0]?.[0]).toMatchObject({ pageIndex: 6, named: false });
  });

  it('лист КР без шагов сверки принимается прежним способом и ведёт на лист АР', () => {
    const mask = maskState(maskSheet(5));
    // Вид CAD у этого листа есть, но решают по контурам: одобрение вида не вызывается.
    const { result, onOpen } = mountMixed(
      [sheet(5, [view(1)]), sheet(7, [view(1)])],
      [mask.sheet],
      params(5),
      mask,
    );
    expect(result.current).toMatchObject({ byMask: true, block: null, nextLabel: 'лист 8' });
    act(() => result.current?.onApprove());
    expect(mask.onSetStatus).toHaveBeenCalledWith('approved', expect.any(Function));
    expect(mocks.approve).not.toHaveBeenCalled();
    expect(onOpen.mock.calls[0]?.[0]).toMatchObject({ pageIndex: 7 });
  });

  it.each<[string, Partial<IWorkspaceCadMonolith>]>([
    ['Контуры строятся', { jobActive: true }],
    ['Контуров на листе нет', { masks: null }],
    ['недоступны', { masksError: 'сеть' }],
    ['загружаются', { masksLoading: true }],
    ['Контуры скрыты', { visible: false }],
  ])('лист КР нельзя принять: %s', (text, patch) => {
    const mask = { ...maskState(maskSheet(5)), ...patch };
    const { result } = mountMixed([], [mask.sheet], null, mask);
    expect(result.current?.block).toContain(text);
    act(() => result.current?.onApprove());
    expect(mask.onSetStatus).not.toHaveBeenCalled();
  });

  it('очередь пропускает принятые, недостроенные и идущие листы обоих разделов', () => {
    const { result } = mountMixed(
      [
        sheet(5, [view(1)]),
        { ...sheet(6, [view(1)]), state: 'running' },
        { ...sheet(7, [view(1)]), state: 'failed' },
      ],
      [
        maskSheet(8, { mask_status: 'approved' }),
        maskSheet(9, { has_masks: false }),
        maskSheet(10),
      ],
      params(5),
      null,
    );
    expect(result.current?.nextLabel).toBe('лист 11');
  });
});
