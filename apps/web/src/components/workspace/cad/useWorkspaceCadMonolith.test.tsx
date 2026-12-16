import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { expect, it, vi } from 'vitest';

import { useWorkspaceCadMonolith } from './useWorkspaceCadMonolith';

const api = vi.hoisted(() => ({ sheets: vi.fn(), masks: vi.fn(), update: vi.fn() }));
vi.mock('@quantor/api-client', () => ({
  readCadMonolithSheets: api.sheets,
  readCadMonolithSheetMasks: api.masks,
  updateCadMonolithSheet: api.update,
  createCadMonolithJob: vi.fn(),
}));

it('примерка не заменяет маску, отключает приёмку и связывает замечание с опубликованным срезом', async () => {
  const client = new QueryClient();
  const sheet = {
    page_index: 1,
    has_masks: true,
    updated_at: 'v1',
    qa_notes: ['Проверить масштаб'],
  };
  const original = [
    [20.2, 10],
    [50, 10],
    [50, 30],
    [20.2, 30],
    [20.2, 10],
  ];
  const source = [
    [20, 10],
    [50, 10],
    [50, 30],
    [20, 30],
  ];
  api.sheets.mockResolvedValue({
    data: {
      revision_id: 'r',
      sheets: [sheet],
      published_job_id: 'published',
      latest_job: { stage_mode: 'auto_masks', job_id: 'failed', status: 'failed' },
    },
  });
  api.masks.mockResolvedValue({
    data: {
      revision_id: 'r',
      page_index: 1,
      page_size_pt: [100, 100],
      rotation: 0,
      elements: [
        {
          id: 'm',
          element_class: 'review',
          polygons_pt: [[original]],
          details: {
            primitive_review: {
              schema: 'cad_monolith.primitive_review.v1',
              ambiguous: 0,
              source_ring_pt: source,
              edge_match: true,
              edge_count: 4,
              edges: [0, 1, 2, 3].map((side) => ({ side, primitive: `1:10:0:${side}` })),
            },
          },
        },
      ],
    },
  });
  api.update.mockResolvedValue({ data: sheet });
  const { result } = renderHook(
    () =>
      useWorkspaceCadMonolith({
        projectId: 'p',
        revisionId: 'r',
        pageIndex: 0,
        load: true,
        onOpenPage: vi.fn(),
        onFit: vi.fn(),
      }),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
  await waitFor(() => expect(result.current.side?.masks?.elements).toHaveLength(1));
  act(() => result.current.side?.onFocusMask?.('m'));
  act(() => result.current.side?.onSourcePreview?.(true));
  expect(result.current.paintData?.masks.elements[0]?.polygons_pt).toEqual([[source]]);
  expect(result.current.side?.masks?.elements[0]?.polygons_pt).toEqual([[original]]);
  expect(result.current.sourceSnap?.points[0]).toEqual([0.2, 0.1]);
  expect(result.current.sourceSnap?.selected).toEqual({ snapshot_id: 'published', mask_id: 'm' });
  act(() => result.current.side?.onSetStatus('approved'));
  expect(api.update).not.toHaveBeenCalled();
  act(() => result.current.side?.onNote?.('Сместить грань'));
  await waitFor(() =>
    expect(api.update).toHaveBeenCalledWith(
      expect.objectContaining({
        body: {
          mask_status: 'needs_review',
          expected_updated_at: 'v1',
          qa_notes: [
            'Проверить масштаб',
            'm: Сместить грань · срез published · рёбра PDF 1:10:0:0, 1:10:0:1, 1:10:0:2, 1:10:0:3',
          ],
        },
      }),
    ),
  );
  await waitFor(() => expect(result.current.sourceSnap).toBeUndefined());
  expect(result.current.paintData?.masks.elements[0]?.polygons_pt).toEqual([[original]]);
});
