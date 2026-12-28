import type { SessionResponse } from '@quantor/api-client';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AccountMenu, accountInitials } from './AccountMenu';

const mocks = vi.hoisted(() => ({
  session: undefined as SessionResponse | undefined,
  pending: 0,
  logout: vi.fn(),
}));

vi.mock('@/lib/session', () => ({
  useSession: () => ({ data: mocks.session }),
  useLogout: () => ({ mutate: mocks.logout, isPending: false }),
}));
vi.mock('@/lib/access-requests', () => ({
  usePendingAccessRequests: (enabled: boolean) => ({ data: enabled ? mocks.pending : undefined }),
}));

const SESSION: SessionResponse = {
  authenticated: true,
  auth_mode: 'local',
  permissions: [],
  user: {
    id: 'u1',
    email: 'u1@example.test',
    display_name: 'Анна Климова',
    is_platform_admin: false,
  },
  workspaces: [],
};

const trigger = () => screen.getByRole('button', { name: /^Учётная запись/ });
const openMenu = () => {
  fireEvent.click(trigger());
  return screen.getByRole('menu', { name: 'Учётная запись' });
};
const itemNames = (menu: HTMLElement) =>
  within(menu)
    .getAllByRole('menuitem')
    .map((item) => item.textContent);

beforeEach(() => {
  mocks.session = SESSION;
  mocks.pending = 0;
  mocks.logout.mockReset();
  document.documentElement.removeAttribute('data-theme');
});

describe('меню учётной записи', () => {
  it('инициалы: два слова, одно слово, пусто', () => {
    expect(accountInitials('Анна Климова')).toBe('АК');
    expect(accountInitials('anna@example.test')).toBe('A');
    expect(accountInitials(' ')).toBe('?');
  });

  it('обычному пользователю: настройки, пароль и выход, без служебных страниц', () => {
    render(<AccountMenu />);
    const menu = openMenu();
    expect(screen.getByText('Анна Климова')).toBeInTheDocument();
    expect(screen.getByText('dev')).toBeInTheDocument();
    expect(itemNames(menu)).toEqual(['Настройки', 'Сменить пароль', 'Выйти']);
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Выйти' }));
    expect(mocks.logout).toHaveBeenCalledTimes(1);
  });

  it('администратору - очередь, промпты, заявки и управление платформой', () => {
    mocks.session = { ...SESSION, permissions: ['system.admin'] };
    mocks.pending = 3;
    render(<AccountMenu />);
    expect(trigger()).toHaveAccessibleName('Учётная запись: Анна Климова. Заявок на доступ: 3');
    const menu = openMenu();
    expect(itemNames(menu)).toEqual([
      'Настройки',
      'Очередь',
      'Промпты ИИ',
      'Сменить пароль',
      'Заявки на доступ3',
      'Управление платформой',
      'Выйти',
    ]);
    expect(within(menu).getByRole('menuitem', { name: 'Очередь' })).toHaveAttribute(
      'href',
      '/queue',
    );
  });

  it('сервер не ответил: настройки и тема доступны, выхода нет', () => {
    mocks.session = undefined;
    render(<AccountMenu />);
    const menu = openMenu();
    expect(itemNames(menu)).toEqual(['Настройки']);
    expect(within(menu).getAllByRole('menuitemradio')).toHaveLength(2);
  });

  it('тема меняется сразу, меню остаётся открытым', () => {
    render(<AccountMenu />);
    const menu = openMenu();
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'Тёмная' }));
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
    expect(within(menu).getByRole('menuitemradio', { name: 'Тёмная' })).toBeChecked();
    expect(within(menu).getByRole('menuitemradio', { name: 'Светлая' })).not.toBeChecked();
  });
});
