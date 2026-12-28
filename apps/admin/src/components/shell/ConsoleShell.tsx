'use client';

import type { SessionResponse } from '@quantor/api-client';
import { ThemeToggle } from '@quantor/ui';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useRef, type ReactNode } from 'react';

import { Glyph } from '@/components/common/Glyph';
import { PendingRequestsLink } from '@/components/shell/PendingRequestsLink';
import { PendingUsersBadge } from '@/components/shell/PendingUsersBadge';
import { env } from '@/lib/env';

const GROUPS = [
  ['', [['dashboard', 'Обзор']]],
  [
    'Доступ',
    [
      ['users', 'Пользователи и доступ'],
      ['workspaces', 'Пространства'],
    ],
  ],
  [
    'Мониторинг',
    [
      ['jobs', 'Задания и воркеры'],
      ['health', 'Состояние системы'],
      ['audit', 'Журнал'],
    ],
  ],
  [
    'Конфигурация',
    [
      ['settings', 'Настройки'],
      ['feature-flags', 'Флаги возможностей'],
      ['integrations', 'Интеграции'],
      ['model-providers', 'Провайдеры моделей'],
    ],
  ],
] as const;

export const ConsoleShell = ({
  session,
  children,
}: {
  session: SessionResponse;
  children: ReactNode;
}) => {
  const pathname = usePathname();
  const drawer = useRef<HTMLDialogElement>(null);
  const actor = session.user?.display_name || session.user?.email || 'Администратор';
  const initials = actor
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((word) => word[0])
    .join('')
    .toUpperCase();
  const close = () => drawer.current?.close();

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 1024px)');
    const onResize = () => {
      if (desktop.matches) close();
    };
    desktop.addEventListener('change', onResize);
    return () => desktop.removeEventListener('change', onResize);
  }, []);

  const navigation = (
    <nav aria-label="Разделы управления" className="console-nav">
      <div className="brand">
        <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
          <path
            fill="currentColor"
            fillRule="evenodd"
            d="M16 1 29 8.5v15L16 31 3 23.5v-15z M16 7 8 11.5v9l8 4.5 8-4.5v-9z"
          />
          <path d="M15 15h6l10 15h-6z" fill="var(--nav-mark)" />
        </svg>
        Quantor
        <button
          type="button"
          className="nav-toggle ml-auto lg:hidden"
          aria-label="Закрыть меню"
          onClick={close}
        >
          <Glyph name="close" />
        </button>
      </div>
      <div className="scroll-area min-h-0 flex-1">
        {GROUPS.map(([group, items]) => (
          <div key={group} className="nav-group">
            {group && <h2>{group}</h2>}
            {items.map(([id, label]) => (
              <Link
                prefetch={false}
                key={id}
                href={'/' + id}
                onClick={close}
                aria-current={pathname.split('/')[1] === id ? 'page' : undefined}
              >
                <Glyph name={id} />
                {label}
                {id === 'users' && <PendingUsersBadge />}
              </Link>
            ))}
          </div>
        ))}
      </div>
      <a href={env.portalUrl} className="portal-link">
        <Glyph name="portal" />В портал
      </a>
    </nav>
  );

  return (
    <div className="flex h-dvh">
      <div className="hidden lg:block">{navigation}</div>
      <dialog
        ref={drawer}
        className="nav-drawer"
        aria-label="Меню управления"
        onClick={(e) => {
          if (e.target === e.currentTarget) close();
        }}
      >
        {navigation}
      </dialog>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="console-bar">
          <button
            type="button"
            onClick={() => drawer.current?.showModal()}
            aria-haspopup="dialog"
            aria-label="Разделы"
            className="nav-toggle lg:hidden"
          >
            <Glyph name="menu" size={22} />
          </button>
          <span className="hidden font-semibold sm:block">Управление платформой</span>
          <span className="font-semibold sm:hidden">Quantor</span>
          <div className="flex-1" />
          <PendingRequestsLink />
          <ThemeToggle />
          <div className="hidden items-center gap-3 border-l border-border pl-4 sm:flex">
            <span
              className="grid size-8 place-items-center rounded-full bg-accent-soft text-xs font-semibold text-accent"
              aria-hidden="true"
            >
              {initials}
            </span>
            <span className="max-w-[220px] truncate text-sm font-medium" title={actor}>
              {actor}
            </span>
          </div>
        </header>
        <main className="scroll-area console-main min-h-0 flex-1">{children}</main>
      </div>
    </div>
  );
};
