import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { sheetStatusOf } from '@/lib/sheet-status';

import { SheetStatusBadge } from './SheetStatusBadge';
import { SheetStatusMark } from './SheetStatusMark';

describe('значок состояния листа', () => {
  it('кольцо только у идущего расчёта, у остальных точка; рядом слово', () => {
    const { container, rerender } = render(<SheetStatusBadge status={sheetStatusOf('running')} />);
    expect(screen.getByText('Считается')).toBeInTheDocument();
    expect(container.querySelector('[data-mark]')).toHaveAttribute('data-mark', 'ring');
    for (const state of ['idle', 'review', 'done', 'failed'] as const) {
      rerender(<SheetStatusBadge status={sheetStatusOf(state)} />);
      expect(container.querySelector('[data-mark]')).toHaveAttribute('data-mark', 'dot');
    }
  });

  it('этап идёт прямо сейчас - вместо значка крутится кольцо', () => {
    const { container } = render(<SheetStatusBadge status={sheetStatusOf('running')} busy />);
    expect(container.querySelector('.spinner')).not.toBeNull();
    expect(container.querySelector('[data-mark]')).toBeNull();
  });

  it('значок без слова называет состояние сам, рядом со словом - молчит', () => {
    const { rerender } = render(<SheetStatusMark status={sheetStatusOf('review')} named />);
    expect(screen.getByRole('img', { name: 'Проверить' })).toHaveAttribute('title', 'Проверить');
    rerender(<SheetStatusMark status={sheetStatusOf('review')} />);
    expect(screen.queryByRole('img')).toBeNull();
  });
});
