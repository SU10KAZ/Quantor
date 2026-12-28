import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { construction, constructionsRead, opening } from '@/lib/cad/constructions-fixtures';

import { SheetSummary } from './SheetSummary';

const base = construction({ id: 'x' });
const DATA = constructionsRead({
  constructions: ['a', 'b'].map((id) =>
    construction({ id, computed: { ...base.computed, status: 'height_missing' } }),
  ),
  openings: [opening({ id: 'd' })],
  summary: {
    ...constructionsRead().summary,
    height_missing_count: 2,
    door_openings_without_host: 1,
  },
});

const mount = (activeGroup: string | null = null, data = DATA) => {
  const onSelectGroup = vi.fn();
  render(<SheetSummary data={data} activeGroup={activeGroup} onSelectGroup={onSelectGroup} />);
  return onSelectGroup;
};

const attention = () => within(screen.getByRole('region', { name: 'Требует внимания' }));

describe('SheetSummary', () => {
  it('посчитанное - в «Итоге листа»', () => {
    mount();
    const total = within(screen.getByRole('region', { name: 'Итог листа' }));
    expect(total.getByText('Двери').nextSibling).toHaveTextContent('1 шт.');
  });

  it('щелчок по строке внимания выбирает её конструкции', () => {
    const onSelectGroup = mount();
    const row = attention().getByRole('button', { name: /Нет высоты/ });
    expect(row).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(row);
    expect(onSelectGroup).toHaveBeenCalledWith('status:height_missing', ['a', 'b']);
  });

  it('выбранная строка отмечена; строка без конструкций - не кнопка', () => {
    mount('status:height_missing');
    expect(attention().getByRole('button', { name: /Нет высоты/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(attention().getByText('Двери без стены')).toBeInTheDocument();
    expect(attention().queryByRole('button', { name: /Двери без стены/ })).toBeNull();
  });

  it('считать и спрашивать нечего - так и сказано', () => {
    mount(null, constructionsRead());
    expect(screen.getByText('Посчитанных конструкций на листе нет.')).toBeInTheDocument();
    expect(screen.getByText('По конструкциям вопросов нет.')).toBeInTheDocument();
  });
});
