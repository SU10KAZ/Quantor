'use client';

import Link from 'next/link';
import type { FC } from 'react';

import { Spinner, cx } from '@/components/ui';
import { IconUser } from '@/components/ui/icons';
import { usePendingAccessRequests } from '@/lib/access-requests';
import { env } from '@/lib/env';
import { QUEUE_ACCESS_PERMISSION } from '@/lib/jobs/permissions';
import { useLogout, useSession } from '@/lib/session';

import { BuildBadge } from './BuildBadge';
import { HeaderMenu, MENU_ITEM } from './HeaderMenu';
import { ThemeMenuGroup } from './ThemeMenuGroup';

/**
 * Меню учётной записи: кто вошёл, тема, настройки, служебные страницы и выход.
 *
 * Кнопка есть и без сеанса (сервер не ответил): иначе до настроек и темы было бы не добраться.
 *
 * Пункты администратора видны только при праве `system.admin`. Это удобство, а не защита: сами
 * страницы закрыты серверной проверкой.
 */

const ADMIN_PERMISSION = 'system.admin';

const SEPARATOR = 'mt-[var(--s-3)] border-t border-border pt-[var(--s-3)]';

/** «Анна Климова» - «АК», «anna@…» - «A». */
export const accountInitials = (label: string): string =>
  label
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((word) => word.charAt(0).toUpperCase())
    .join('') || '?';

export const AccountMenu: FC = () => {
  const { data } = useSession();
  const logout = useLogout();
  const session = data?.authenticated ? data : null;
  const isAdmin = session?.permissions?.includes(ADMIN_PERMISSION) ?? false;
  const canSeeQueue = session?.permissions?.includes(QUEUE_ACCESS_PERMISSION) ?? false;
  const { data: pendingRequests = 0 } = usePendingAccessRequests(isAdmin);

  const name = session ? session.user?.display_name || session.user?.email || null : null;
  const email = session?.user?.email;
  const workspaces = session?.workspaces ?? [];
  const current = workspaces.find((item) => item.id === session?.workspace_id);
  const label = name ? `Учётная запись: ${name}` : 'Учётная запись';

  return (
    <HeaderMenu
      label={pendingRequests > 0 ? `${label}. Заявок на доступ: ${pendingRequests}` : label}
      menuLabel="Учётная запись"
      title={name ?? 'Учётная запись'}
      trigger={
        <span className="relative grid size-8 place-items-center rounded-full bg-border text-xs font-medium text-text">
          {name ? accountInitials(name) : <IconUser width={16} height={16} />}
          {pendingRequests > 0 && (
            // Точка, а не число: на круге в 32 пикселя число не читается. Число - в меню.
            <span
              aria-hidden="true"
              className="absolute -top-[2px] -right-[2px] size-[10px] rounded-full border-2 border-surface bg-warning"
            />
          )}
        </span>
      }
      header={
        name && (
          <div className="mb-[var(--s-3)] flex flex-col gap-[2px] border-b border-border px-[var(--s-4)] pt-[var(--s-3)] pb-[var(--s-4)]">
            <span className="wrap-anywhere text-md font-medium">{name}</span>
            {email && email !== name && (
              <span className="wrap-anywhere text-xs text-muted">{email}</span>
            )}
            {current && (
              <span className="text-xs text-muted">
                {current.name} · {current.role}
              </span>
            )}
            {/* Одно пространство - не выбор: список нужен, только когда их несколько. */}
            {workspaces.length > 1 && (
              <ul aria-label="Рабочие пространства" className="mt-[var(--s-3)] text-xs text-muted">
                {workspaces.map((workspace) => (
                  <li
                    key={workspace.id}
                    className={cx(
                      'rounded-[var(--radius-xs)] px-[var(--s-3)] py-[var(--s-2)]',
                      workspace.id === session?.workspace_id && 'bg-surface-muted text-text',
                    )}
                  >
                    {workspace.name}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )
      }
      footer={
        <div className="px-[var(--s-4)] py-[var(--s-3)]">
          <BuildBadge />
        </div>
      }
    >
      <ThemeMenuGroup />
      <Link href="/settings" role="menuitem" tabIndex={-1} className={MENU_ITEM}>
        Настройки
      </Link>
      {canSeeQueue && (
        <Link href="/queue" role="menuitem" tabIndex={-1} className={MENU_ITEM}>
          Очередь
        </Link>
      )}
      {isAdmin && (
        <Link href="/ai-prompts" role="menuitem" tabIndex={-1} className={MENU_ITEM}>
          Промпты ИИ
        </Link>
      )}
      {session?.auth_mode === 'local' && (
        <a href="/account/password" role="menuitem" tabIndex={-1} className={MENU_ITEM}>
          Сменить пароль
        </a>
      )}

      {isAdmin && (
        <div role="none" className={SEPARATOR}>
          {pendingRequests > 0 && (
            <a
              href={`${env.adminUrl}/users`}
              role="menuitem"
              tabIndex={-1}
              className={cx(MENU_ITEM, 'bg-warning-soft text-warning')}
            >
              Заявки на доступ
              <span className="tabular font-semibold">{pendingRequests}</span>
            </a>
          )}
          <a href={env.adminUrl} role="menuitem" tabIndex={-1} className={MENU_ITEM}>
            Управление платформой
          </a>
        </div>
      )}

      {session && (
        <div role="none" className={SEPARATOR}>
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            data-keep-open=""
            onClick={() => logout.mutate()}
            disabled={logout.isPending}
            aria-busy={logout.isPending || undefined}
            className={cx(MENU_ITEM, 'text-danger hover:bg-danger-soft')}
          >
            {logout.isPending ? 'Выходим…' : 'Выйти'}
            {logout.isPending && <Spinner />}
          </button>
        </div>
      )}
    </HeaderMenu>
  );
};
