import Link from 'next/link';
import type { FC, ReactNode } from 'react';

import { HeaderMenu } from '@/components/shell/HeaderMenu';
import { IconChevronLeft, IconMore } from '@/components/ui/icons';

interface IBuildingBarProps {
  readonly title: string;
  /** Адрес модели; модели нет - `null`, возвращаться некуда. */
  readonly backHref: string | null;
  readonly menu: ReactNode;
}

/** Строка над списком или таблицей «Здания»: назад к модели и то же меню «Ещё». */
export const BuildingBar: FC<IBuildingBarProps> = ({ title, backHref, menu }) => (
  <div className="relative z-20 flex min-h-[48px] flex-none items-center gap-[var(--s-3)] border-b border-border bg-surface px-[var(--s-4)]">
    {backHref !== null && (
      <Link
        href={backHref}
        className="press flex min-h-[44px] flex-none items-center gap-[var(--s-1)] text-sm text-muted hover:text-text"
      >
        <IconChevronLeft className="size-4" />
        Здание
      </Link>
    )}
    <span className="min-w-0 flex-1 truncate text-md font-medium">{title}</span>
    <HeaderMenu label="Ещё по зданию" trigger={<IconMore />}>
      {menu}
    </HeaderMenu>
  </div>
);
