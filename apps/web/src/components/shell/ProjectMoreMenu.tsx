'use client';

import Link from 'next/link';
import type { FC } from 'react';

import { cx } from '@/components/ui';
import { IconMore } from '@/components/ui/icons';
import { projectMoreLinks } from '@/lib/project-sections';
import { useFeatures } from '@/lib/queries';
import { useHasPermission } from '@/lib/session';
import { TENDER_CALC_READ } from '@/lib/tender/access';

import { HeaderMenu, MENU_ITEM } from './HeaderMenu';

interface IProjectMoreMenuProps {
  readonly projectId: string;
  /** Название открытой страницы из «Ещё»: её пункт отмечен. */
  readonly current?: string;
}

/** «Ещё»: страницы проекта, нужные раз на проект. Открыть нечего - кнопки нет. */
export const ProjectMoreMenu: FC<IProjectMoreMenuProps> = ({ projectId, current }) => {
  const links = projectMoreLinks(projectId, useFeatures(), useHasPermission(TENDER_CALC_READ));
  if (links.length === 0) return null;
  return (
    <HeaderMenu
      label="Ещё"
      trigger={<IconMore />}
      triggerClassName={cx(
        'hover:bg-surface-muted hover:text-text',
        current === undefined ? 'text-muted' : 'bg-surface-muted text-text',
      )}
    >
      {links.map((link) => (
        <Link
          key={link.href}
          href={link.href}
          role="menuitem"
          tabIndex={-1}
          aria-current={link.label === current ? 'page' : undefined}
          className={cx(MENU_ITEM, link.label === current && 'bg-accent-soft font-medium')}
        >
          {link.label}
        </Link>
      ))}
    </HeaderMenu>
  );
};
