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
  fireEvent.click(screen.getByText('Сводка и выгрузка'));
  expect(screen.getByText(/Показано: 1 из 3/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Проверить лист 3 →' }));
  expect(onOpen).toHaveBeenLastCalledWith('r', 3, 'plan');
  expect(location.search).toContain('filter=beam');
  expect(location.hash).toBe('#sheet-r-3');
  fireEvent.change(screen.getByLabelText('Очередь проверки'), { target: { value: 'returned' } });
  expect(screen.getByText(/Показано: 1 из 3/)).toBeVisible();
  fireEvent.click(screen.getByText('Перепроверить лист 1 →'));
  expect(onOpen).toHaveBeenLastCalledWith('r', 1, 'plan', { index: 0, version: 'v1' });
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
  expect(onOpen).toHaveBeenLastCalledWith('r', 7, 'plan', { index: 0, version: 'v1' });
  fireEvent.change(screen.getByLabelText('Очередь проверки'), { target: { value: 'recheck' } });
  expect(screen.getByText(/Показано: 1 из 6/)).toBeVisible();
  expect(manualMaskReview({ sources: updated, preview: null }, 'r')).toContain('Повторная сверка');
});

const example = (patch: Partial<CadMonolithSheetRead> = {}): CadMonolithSheetRead => ({
  id: 's1',
  revision_id: 'r',
  page_index: 8,
  mask_status: 'needs_review',
  title: 'План плиты',
  building_keys: ['1'],
  sheet_kind: 'horizontal',
  extraction_mode: 'vector_fill',
  elevation_m: null,
  has_axes: true,
  scale_confirmed: false,
  has_masks: true,
  has_mask_3d: true,
  counts: { slab: 1, review: 68 },
  areas_m2: { slab: 20 },
  qa_notes: [],
  updated_at: 'v2',
  ...patch,
});
const queue = (sheets: CadMonolithSheetRead[], canWrite = true) => {
  const onOpen = vi.fn();
  render(
    <MaskSheets
      sources={[
        { filename: 'КР.pdf', revision_id: 'r', job_id: 'j', sha256: 'a'.repeat(64), sheets },
      ]}
      onOpen={onOpen}
      onStairs={vi.fn()}
      canWrite={canWrite}
      initialFilter="focus"
      revision={null}
      preview={null}
    />,
  );
  return onOpen;
};

it('показывает один совет, подробности и ненулевые счётчики раскрываются по запросу', () => {
  const onOpen = queue([example()]);
  expect(screen.getByText('Сверьте масштаб каждого вида')).toBeVisible();
  expect(screen.getByText(/Спорные фрагменты · 68/)).not.toBeVisible();
  expect(screen.queryByText(/Вырезы · 0/)).toBeNull();
  fireEvent.click(screen.getByText('Сведения о листе'));
  expect(screen.getByText(/Спорные фрагменты · 68/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '3D листа · 8' }));
  expect(onOpen).toHaveBeenCalledWith('r', 8, '3d');
});

it('не отправляет читателя на приёмку и не подменяет исходный PDF обещанием 3D', () => {
  const onOpen = queue([example({ has_mask_3d: false, scale_confirmed: true })], false);
  expect(screen.getByText('Проверьте привязку по высоте')).toBeVisible();
  expect(screen.queryByRole('button', { name: /Проверить лист|3D листа/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Открыть лист 8 →' }));
  expect(onOpen).toHaveBeenCalledWith('r', 8, 'plan');
});

it('после первого прохода предлагает остальные листы и открывает нужную нерешённую рамку', () => {
  const frame: CadMonolithFrameRead = {
    bbox_norm: [0.1, 0.2, 0.4, 0.6],
    comment: 'Уточнить край у оси А',
    snapshot_id: 'j',
  };
  const onOpen = queue([
    example({
      review_frames: [{ ...frame, resolved: true }, frame, { ...frame, comment: 'Сверить опору' }],
    }),
  ]);
  fireEvent.click(screen.getByRole('button', { name: 'Показать непринятые листы' }));
  fireEvent.click(screen.getByRole('button', { name: 'Перепроверить лист 8 →' }));
  expect(onOpen).toHaveBeenLastCalledWith('r', 8, 'plan', { index: 1, version: 'v2' });
  fireEvent.click(screen.getByText('Сведения о листе'));
  fireEvent.click(screen.getByRole('button', { name: 'К рамке №3' }));
  expect(onOpen).toHaveBeenLastCalledWith('r', 8, 'plan', { index: 2, version: 'v2' });
});

it('не придумывает привязку к рамке для счётчика возможных проёмов', () => {
  const onOpen = queue([example({ counts: { shaft_review: 2 }, scale_confirmed: true })]);
  expect(screen.getByText(/Найдите шахту/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Проверить лист 8 →' }));
  expect(onOpen).toHaveBeenCalledWith('r', 8, 'plan');
});

it('фильтр непринятых листов не создаёт ложное замечание о фрагментах', () => {
  queue([example({ counts: { slab: 1 }, scale_confirmed: true })]);
  fireEvent.change(screen.getByLabelText('Очередь проверки'), { target: { value: 'review' } });
  expect(screen.getByText('Сверьте плиту с PDF')).toBeVisible();
  expect(screen.queryByText('Проверьте спорные фрагменты')).toBeNull();
});
