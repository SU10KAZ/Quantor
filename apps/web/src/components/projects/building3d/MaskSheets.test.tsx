import type {
  CadMaskSourceRead,
  CadMonolithFrameRead,
  CadMonolithSheetRead,
} from '@quantor/api-client';
import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { manualMaskReview } from '@/lib/cad/manual-mask-review';

import { MaskSheets } from './MaskSheets';

it('отличает открытые рамки от закрытых и диагностики, открывает PDF и выгружает текст с координатами', () => {
  const sheet: CadMonolithSheetRead = {
    id: 'one',
    revision_id: 'r',
    page_index: 1,
    title: null,
    sheet_kind: 'horizontal',
    elevation_m: null,
    building_keys: [],
    extraction_mode: 'vector_hatch',
    mask_status: 'needs_review',
    has_masks: true,
    counts: { slab: 1 },
    areas_m2: {},
    qa_notes: ['Проверить масштаб'],
    updated_at: 'v1',
    review_frames: [{ bbox_norm: [0.1, 0.2, 0.5, 0.8], comment: 'Пропущен "проём"; у оси А' }],
  };
  const sources: CadMaskSourceRead[] = [
    {
      filename: 'План.pdf',
      revision_id: 'r',
      sha256: 'a'.repeat(64),
      job_id: 'j',
      sheets: [
        sheet,
        {
          ...sheet,
          id: 'two',
          page_index: 2,
          review_frames: sheet.review_frames?.map((f) => ({ ...f, resolved: true })),
        },
        { ...sheet, id: 'three', page_index: 3, counts: { beam: 2 }, review_frames: [] },
      ],
    },
  ];
  const onOpen = vi.fn();
  const { rerender } = render(
    <MaskSheets sources={sources} revision="r" preview={null} onOpen={onOpen} onStairs={vi.fn()} />,
  );
  fireEvent.change(screen.getByLabelText('Очередь проверки'), { target: { value: 'beam' } });
  expect(screen.getByText(/Показано: 1 из 3/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Проверить лист · 3' }));
  expect(onOpen).toHaveBeenLastCalledWith('r', 3, 'plan');
  expect(location.search).toContain('filter=beam');
  expect(location.hash).toBe('#sheet-r-3');
  fireEvent.click(screen.getByRole('button', { name: 'На доработке · 1' }));
  expect(screen.getByText(/Показано: 1 из 3/)).toBeVisible();
  fireEvent.click(screen.getByText('Перепроверить лист 1 →'));
  expect(onOpen).toHaveBeenCalledWith('r', 1, 'plan');
  fireEvent.change(screen.getByLabelText('Очередь проверки'), { target: { value: 'notes' } });
  expect(screen.getByText(/Показано: 2 из 3/)).toBeVisible();
  const csv = manualMaskReview({ sources, preview: null }, 'r');
  expect(csv).toContain('№1 [0.1, 0.2, 0.5, 0.8] Пропущен ""проём""; у оси А');
  expect(csv).toContain('№1 ✓');
  const pending = (snapshot_id: string): CadMonolithFrameRead => ({
    bbox_norm: [0.1, 0.1, 0.2, 0.2],
    comment: 'Сверить край',
    snapshot_id,
  });
  const old = { ...sheet, page_index: 7, review_frames: [pending('before')] };
  const updated = [
    {
      ...sources[0]!,
      sheets: [
        ...sources[0]!.sheets.slice(1),
        old,
        { ...old, id: 'mixed', page_index: 8, review_frames: [pending('before'), pending('j')] },
        { ...old, id: 'missing', page_index: 9, has_masks: false },
        { ...old, id: 'done', page_index: 10, mask_status: 'approved' as const },
      ],
    },
  ];
  rerender(
    <MaskSheets sources={updated} revision="r" preview={null} onOpen={onOpen} onStairs={vi.fn()} />,
  );
  fireEvent.change(screen.getByLabelText('Очередь проверки'), { target: { value: '' } });
  fireEvent.click(screen.getByText('Перепроверить лист 7 →'));
  expect(onOpen).toHaveBeenLastCalledWith('r', 7, 'plan');
  fireEvent.click(screen.getByRole('button', { name: 'Повторная сверка · 1' }));
  expect(screen.getByText(/Показано: 1 из 6/)).toBeVisible();
  expect(manualMaskReview({ sources: updated, preview: null }, 'r')).toContain('Повторная сверка');
});
