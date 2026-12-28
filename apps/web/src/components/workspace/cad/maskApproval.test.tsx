import type { CadPipelineSheetRead } from '@quantor/api-client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { DecisionBar } from '../sheet-frame/decision-fixture';
import { MASK_APPROVAL_HINT } from './mask-approval';
import { MaskAcceptance } from './MaskAcceptance';
import { useSheetApproval } from './useSheetApproval';
import { useWorkspaceCadMonolith } from './useWorkspaceCadMonolith';

const api = vi.hoisted(() => ({ sheets: vi.fn(), masks: vi.fn(), update: vi.fn() }));
vi.mock('@quantor/api-client', () => ({
  readCadFrameReview: async () => ({ data: { status: 'idle', entries: [], holds: [] } }),
  readCadMonolithSheets: api.sheets,
  readCadMonolithSheetMasks: api.masks,
  updateCadMonolithSheet: api.update,
  createCadMonolithJob: vi.fn(),
  listCadMonolithVolumes: vi.fn(),
}));

const KR = {
  id: 's',
  revision_id: 'r',
  page_index: 1,
  mask_status: 'needs_review',
  updated_at: 'v1',
  has_masks: true,
  counts: { slab: 1 },
  qa_notes: [],
  review_frames: [
    { comment: 'Край плиты', snapshot_id: 'old', bbox_norm: [0, 0, 0.5, 0.5] },
    { comment: 'Закрытое', snapshot_id: 'old', resolved: true, bbox_norm: [0, 0, 0.5, 0.5] },
  ],
};
/** Лист АР, которого нет среди листов КР. */
const AR = {
  page_index: 3,
  page_label: '12а',
  state: 'review',
  convert: { job_id: 'j3' },
  views: [{ view: 1, has_dxf: true, approved: false, open_remarks: 0 }],
} as unknown as CadPipelineSheetRead;

const report = (job: object = {}) => ({
  data: {
    revision_id: 'r',
    published_job_id: 'j',
    latest_job: { stage_mode: 'auto_masks', job_id: 'j', status: 'succeeded', ...job },
    sheets: [KR],
  },
});

/** Лист КР без DXF: строка над чертежом и правая панель - как на странице. */
const mount = (canApprove = true) => {
  const onOpen = vi.fn();
  function Screen() {
    const state = useWorkspaceCadMonolith({
      projectId: 'p',
      revisionId: 'r',
      pageIndex: 0,
      load: true,
      onOpenPage: vi.fn(),
      onFit: vi.fn(),
    });
    const approval = useSheetApproval({
      sheets: [AR],
      masks: state.sheetsByPageIndex,
      mask: state.side,
      volumeRunning: state.jobActive,
      publication: state.publication,
      params: null,
      onOpen,
      onOpenRemarks: vi.fn(),
    });
    return (
      <>
        <DecisionBar
          approval={approval && { ...approval, canApprove }}
          mask={state.side}
          canApprove={canApprove}
        />
        {state.side?.review && (
          <aside>
            <MaskAcceptance {...state.side} review={state.side.review} canEdit={canApprove} />
          </aside>
        )}
      </>
    );
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Screen />
    </QueryClientProvider>,
  );
  return onOpen;
};

const accept = () => screen.getByRole('button', { name: 'Принять и дальше' });
const check = () => screen.getByRole('button', { name: 'Проверить лист' });
const passSteps = async () => {
  const start = await screen.findByText('Начать со сверки осей');
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  for (let i = 0; i < 4; i++) fireEvent.click(screen.getByText('Сверено · далее →'));
};

describe('приёмка листа КР кнопкой в строке листа', () => {
  beforeEach(() => {
    api.sheets.mockReset().mockResolvedValue(report());
    api.masks.mockReset().mockResolvedValue({
      data: {
        revision_id: 'r',
        page_index: 1,
        elements: [{ id: 'p', element_class: 'slab', polygons_pt: [] }],
      },
    });
    api.update.mockReset().mockResolvedValue({ data: { ...KR, mask_status: 'approved' } });
  });

  it('до сверки - «Проверить лист», пока идут шаги - ничего, потом приёмка перечисляет замечания, шлёт прежний PATCH и ведёт на лист АР', async () => {
    const onOpen = mount();
    const start = await screen.findByText('Начать со сверки осей');
    await waitFor(() => expect(start).toBeEnabled());
    expect(check()).toBeEnabled();
    fireEvent.click(start);
    for (let step = 1; step <= 4; step++) {
      // Главная кнопка сейчас одна - шаг сверки в панели.
      expect(screen.queryByRole('button', { name: /^(Принять|Проверить) / })).toBeNull();
      expect(screen.queryByRole('group', { name: 'Приёмка закроет замечания' })).toBeNull();
      fireEvent.click(screen.getByText('Сверено · далее →'));
    }
    expect(api.update).not.toHaveBeenCalled();

    const closes = screen.getByRole('group', { name: 'Приёмка закроет замечания' });
    expect(closes).toHaveTextContent('№1 · Край плиты');
    expect(closes).not.toHaveTextContent('Закрытое');
    expect(screen.getByText(MASK_APPROVAL_HINT)).toBeVisible();
    // Кнопка принятия одна - в строке листа, в панели только шаги.
    expect(screen.getAllByRole('button', { name: /Принять/ })).toEqual([accept()]);
    expect(screen.getByRole('complementary')).not.toContainElement(accept());

    fireEvent.click(accept());
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    expect(onOpen.mock.calls[0]?.[0]).toMatchObject({ pageIndex: 3, view: 1, jobId: 'j3' });
    expect(api.update).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        path: { project_id: 'p', revision_id: 'r', page_index: 1 },
        body: { mask_status: 'approved', expected_updated_at: 'v1' },
      }),
    );
  });

  it('отказ сервера виден, перехода нет, кнопка снова доступна', async () => {
    api.update.mockRejectedValue(new Error('сеть'));
    const onOpen = mount();
    await passSteps();
    fireEvent.click(accept());
    expect(await screen.findByRole('alert')).not.toBeEmptyDOMElement();
    expect(onOpen).not.toHaveBeenCalled();
    expect(accept()).toBeEnabled();
  });

  it('идёт построение тома: принять нельзя', async () => {
    api.sheets.mockResolvedValue(report({ job_id: 'next', status: 'running' }));
    mount();
    await waitFor(() => expect(screen.getByRole('note')).toHaveTextContent('Контуры строятся'));
    expect(check()).toBeDisabled();
  });

  it('роль без права кнопки не видит', async () => {
    mount(false);
    await passSteps();
    expect(screen.queryByRole('button', { name: /Принять|Проверить/ })).toBeNull();
    expect(screen.queryByRole('group', { name: 'Приёмка закроет замечания' })).toBeNull();
  });
});
