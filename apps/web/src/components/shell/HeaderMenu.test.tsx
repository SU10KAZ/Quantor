import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { HeaderMenu } from './HeaderMenu';

const mount = () =>
  render(
    <>
      <HeaderMenu label="Ещё" trigger="…">
        <button type="button" role="menuitem">
          Первый
        </button>
        <button type="button" role="menuitem" disabled>
          Выключен
        </button>
        <button type="button" role="menuitemradio" aria-checked="false">
          Переключатель
        </button>
        <button type="button" role="menuitem">
          Последний
        </button>
      </HeaderMenu>
      <p>мимо</p>
    </>,
  );

const trigger = () => screen.getByRole('button', { name: 'Ещё' });
const press = (key: string) => fireEvent.keyDown(document.activeElement ?? document.body, { key });
const item = (name: string) => screen.getByText(name);

describe('меню шапки', () => {
  it('открывается с фокусом на первом пункте, стрелки ходят по кругу мимо выключенного', () => {
    mount();
    expect(trigger()).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(trigger());
    expect(trigger()).toHaveAttribute('aria-expanded', 'true');
    expect(item('Первый')).toHaveFocus();
    press('ArrowDown');
    expect(item('Переключатель')).toHaveFocus();
    press('End');
    expect(item('Последний')).toHaveFocus();
    press('ArrowDown');
    expect(item('Первый')).toHaveFocus();
    press('ArrowUp');
    expect(item('Последний')).toHaveFocus();
    press('Home');
    expect(item('Первый')).toHaveFocus();
  });

  it('Esc закрывает, возвращает фокус и до страницы не доходит', () => {
    const onPage = vi.fn();
    document.addEventListener('keydown', onPage);
    mount();
    fireEvent.click(trigger());
    press('Escape');
    expect(screen.queryByRole('menu')).toBeNull();
    expect(trigger()).toHaveFocus();
    expect(onPage).not.toHaveBeenCalled();
    document.removeEventListener('keydown', onPage);
  });

  it('нажатие мимо закрывает', () => {
    mount();
    fireEvent.click(trigger());
    fireEvent.pointerDown(screen.getByText('мимо'));
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('пункт закрывает меню, переключатель - нет', () => {
    mount();
    fireEvent.click(trigger());
    fireEvent.click(item('Переключатель'));
    expect(screen.getByRole('menu')).toBeInTheDocument();
    fireEvent.click(item('Последний'));
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('стрелка вниз на кнопке открывает меню', () => {
    mount();
    trigger().focus();
    press('ArrowDown');
    expect(item('Первый')).toHaveFocus();
  });
});
