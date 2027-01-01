import type { CadMaskSourceRead } from '@quantor/api-client';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { useBuildingMasks } from '@/lib/cad/useBuildingMasks';

import { IfcQueue } from './IfcQueue';

const open = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(location.search),
}));
vi.mock('@/lib/overview/use-open-sheet', () => ({
  useOpenSheet: () => ({ open, pending: null }),
}));
vi.mock('@/lib/session', () => ({ useHasPermission: () => false }));

const show = (sources: CadMaskSourceRead[]) => {
  window.history.replaceState(null, '', '/projects/p/building3d?check=1');
  const masks = { data: { sources } } as ReturnType<typeof useBuildingMasks>;
  render(<IfcQueue projectId="p" masks={masks} />);
};

afterEach(() => {
  window.history.replaceState(null, '', '/');
  open.mockClear();
});

it('пока нет контуров, ведёт прямо к обзору проекта', () => {
  show([]);
  expect(screen.getByRole('link', { name: 'Открыть обзор' })).toHaveAttribute(
    'href',
    '/projects/p',
  );
  expect(screen.queryByRole('link', { name: 'Все листы КР' })).toBeNull();
});

it('читатель видит отбор и может открыть любой повтор без кнопки приёмки', () => {
  show([
    {
      filename: 'КР.pdf',
      revision_id: 'a',
      job_id: 'j',
      sha256: 'a'.repeat(64),
      sheets: [1, 2, 3].map((page) => ({
        id: String(page),
        revision_id: 'a',
        page_index: page,
        title: null,
        sheet_kind: 'horizontal',
        extraction_mode: 'vector_fill',
        building_keys: ['1'],
        elevation_m: page * 3,
        has_axes: true,
        scale_confirmed: true,
        has_mask_3d: true,
        has_masks: true,
        mask_status: page === 3 ? 'needs_review' : 'ready',
        qa_notes: [],
        counts: { slab: 1 },
        areas_m2: { slab: 100 },
        updated_at: 'v1',
      })),
    },
  ]);
  expect(screen.getByText('Только просмотр')).toBeVisible();
  expect(screen.queryByRole('button', { name: /Проверить лист/ })).toBeNull();
  expect(screen.getAllByRole('listitem')).toHaveLength(2);
  expect(screen.getAllByRole('listitem')[0]).toHaveTextContent('Стр. 3');
  expect(screen.queryByRole('button', { name: /Открыть лист 2/ })).toBeNull();
  fireEvent.change(screen.getByLabelText('Состояние листа'), { target: { value: 'all' } });
  fireEvent.click(screen.getByRole('button', { name: /Открыть лист 2/ }));
  expect(open).toHaveBeenCalledWith(expect.objectContaining({ page_index: 1 }));
  expect(location.search).toContain('status=all');
});

it('группа причин раскрывает остальные непринятые листы и позволяет открыть любой из них', async () => {
  show([
    {
      filename: 'КР.pdf',
      revision_id: 'a',
      job_id: 'j',
      sha256: 'a'.repeat(64),
      sheets: [1, 2, 3].map((page) => ({
        id: String(page),
        revision_id: 'a',
        page_index: page,
        title: null,
        sheet_kind: 'horizontal',
        extraction_mode: 'vector_fill',
        building_keys: [],
        elevation_m: page * 3,
        has_axes: true,
        scale_confirmed: true,
        has_mask_3d: true,
        has_masks: true,
        mask_status: 'needs_review',
        qa_notes: ['Сверьте зону ' + page],
        counts: { slab: 1, review: page },
        areas_m2: { slab: 100 + page },
        updated_at: 'v1',
      })),
    },
  ]);
  expect(screen.getAllByRole('listitem')).toHaveLength(1);
  expect(screen.getByText('Стр. 3')).toBeVisible();
  expect(screen.getByText(/Групп замечаний · 1/)).toHaveTextContent('Листов в группах · 3');
  fireEvent.click(screen.getByText(/Корпус не определён/));
  fireEvent.click(await screen.findByRole('button', { name: 'Открыть лист 2' }));
  expect(open).toHaveBeenCalledWith(expect.objectContaining({ page_index: 1 }));
  expect(location.search).toContain('status=focus');
  fireEvent.change(screen.getByLabelText('Состояние листа'), { target: { value: 'risks' } });
  expect(screen.getAllByRole('listitem')).toHaveLength(3);
  expect(screen.getByRole('status')).toHaveTextContent('Принято 0 из 3');
});
