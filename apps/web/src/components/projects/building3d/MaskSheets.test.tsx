import type { CadMaskSourceRead, CadMonolithSheetRead } from '@quantor/api-client';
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
        { ...sheet, id: 'three', page_index: 3, review_frames: [] },
      ],
    },
  ];
  const onOpen = vi.fn();
  render(
    <MaskSheets sources={sources} revision="r" preview={null} onOpen={onOpen} onStairs={vi.fn()} />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'На доработке · 1' }));
  expect(screen.getByText(/Показано: 1 из 3/)).toBeVisible();
  fireEvent.click(screen.getByText('Перепроверить лист 1 →'));
  expect(onOpen).toHaveBeenCalledWith('r', 1, 'plan');
  fireEvent.change(screen.getByLabelText('Очередь проверки'), { target: { value: 'notes' } });
  expect(screen.getByText(/Показано: 2 из 3/)).toBeVisible();
  const csv = manualMaskReview({ sources, preview: null }, 'r');
  expect(csv).toContain('№1 [0.1, 0.2, 0.5, 0.8] Пропущен ""проём""; у оси А');
  expect(csv).toContain('№1 ✓');
});
