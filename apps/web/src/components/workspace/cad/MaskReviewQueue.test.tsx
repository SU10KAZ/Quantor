import type { CadMonolithSheetMasksRead } from '@quantor/api-client';
import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { expect, it, vi } from 'vitest';

import { MaskReviewQueue } from './MaskReviewQueue';

it('синхронизирует выбор контура с фильтром, причиной и обновлённым списком', () => {
  const vertical = (id: string) => ({
    id,
    element_class: 'review',
    details: { reason: 'outside_grid', origin: 'vertical', roi: 1, view: '1.1' },
    polygons_pt: [],
  });
  const masks: CadMonolithSheetMasksRead = {
    page_index: 1,
    revision_id: 'r',
    page_size_pt: [100, 100],
    rotation: 0,
    mask_status: 'ready',
    sheet_kind: 'plan',
    window_pt: null,
    elements: [vertical('a'), vertical('b'), { id: 's', element_class: 'slab', polygons_pt: [] }],
  };
  const fit = vi.fn();
  function Queue({ data }: { data: CadMonolithSheetMasksRead }) {
    const [focus, setFocus] = useState('');
    return <MaskReviewQueue masks={data} focusId={focus} onFocusMask={setFocus} onFitMask={fit} />;
  }
  const { rerender } = render(<Queue data={masks} />);
  const select = (label: string, value: string) =>
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  select('Группа контуров', 'vertical_review');
  const selection = () => screen.getByLabelText('Выделить один контур');
  expect(selection()).toHaveValue('a');
  fireEvent.click(screen.getByLabelText('Следующий контур'));
  expect(selection()).toHaveValue('b');
  expect(fit).toHaveBeenLastCalledWith('b');
  select('Причина и узел', 'a');
  expect(screen.queryByLabelText('Выделить один контур')).toBeNull();
  expect(fit).toHaveBeenLastCalledWith('a');
  select('Причина и узел', '');
  rerender(<Queue data={{ ...masks, elements: [vertical('c'), vertical('d')] }} />);
  expect(selection()).not.toHaveTextContent(' · a');
  fireEvent.click(screen.getByText('Начать проверку (2)'));
  expect(selection()).toHaveValue('c');
  expect(fit).toHaveBeenLastCalledWith('c');
  const slab = { id: 's', element_class: 'slab', polygons_pt: [] };
  rerender(<Queue data={{ ...masks, elements: [slab] }} />);
  fireEvent.click(screen.getByText('Показать контур'));
  expect(fit).toHaveBeenLastCalledWith('s');
});

it('выбор с плана мимо фильтра показывает все группы с этим контуром', () => {
  const element = (id: string, element_class: string) => ({
    id,
    element_class,
    polygons_pt: [],
  });
  const masks: CadMonolithSheetMasksRead = {
    page_index: 1,
    revision_id: 'r',
    page_size_pt: [100, 100],
    rotation: 0,
    mask_status: 'ready',
    sheet_kind: 'plan',
    window_pt: null,
    elements: [element('a', 'wall'), element('b', 'wall'), element('s', 'slab')],
  };
  const { rerender } = render(<MaskReviewQueue masks={masks} focusId="" />);
  fireEvent.change(screen.getByLabelText('Группа контуров'), { target: { value: 'wall' } });
  rerender(<MaskReviewQueue masks={masks} focusId="s" />);
  expect(screen.getByLabelText('Группа контуров')).toHaveValue('');
  expect(screen.getByLabelText('Выделить один контур')).toHaveValue('s');
});
