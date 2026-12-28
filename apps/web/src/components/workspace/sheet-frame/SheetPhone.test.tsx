import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { SheetPhoneBar } from './SheetPhone';

const mount = (patch: Partial<ComponentProps<typeof SheetPhoneBar>> = {}) => {
  const props: ComponentProps<typeof SheetPhoneBar> = {
    position: 2,
    total: 3,
    listOpen: false,
    onList: vi.fn(),
    onPrevious: vi.fn(),
    onNext: vi.fn(),
    scene: { on: false, onToggle: vi.fn() },
    onDone: null,
    ...patch,
  };
  render(<SheetPhoneBar {...props} />);
  return props;
};
const button = (name: string) => screen.getByRole('button', { name });

describe('нижний ряд телефона', () => {
  it('список, соседние листы и 3D', () => {
    const props = mount();
    expect(screen.getByText('2 / 3')).toBeInTheDocument();
    for (const [name, action] of [
      ['Листы', props.onList],
      ['Лист назад', props.onPrevious],
      ['Лист вперёд', props.onNext],
      ['Показать 3D', props.scene?.onToggle],
    ] as const) {
      fireEvent.click(button(name));
      expect(action).toHaveBeenCalledTimes(1);
    }
  });

  it.each([
    [1, 'Лист назад', 'Лист вперёд'],
    [3, 'Лист вперёд', 'Лист назад'],
  ])('лист %i из 3: на краю листать некуда', (position, closed, open) => {
    mount({ position });
    expect(button(closed)).toBeDisabled();
    expect(button(open)).toBeEnabled();
  });

  it('открыта панель: на месте 3D - как её закрыть', () => {
    const onClick = vi.fn();
    mount({ onDone: { label: 'К чертежу', onClick } });
    expect(screen.queryByRole('button', { name: 'Показать 3D' })).toBeNull();
    fireEvent.click(button('К чертежу'));
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('у листа 3D нет - кнопки нет', () => {
    mount({ scene: null });
    expect(screen.getAllByRole('button')).toHaveLength(3);
  });
});
