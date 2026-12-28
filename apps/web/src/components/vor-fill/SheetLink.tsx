'use client';

import type { VorObjectSourceRead } from '@quantor/api-client';
import Link from 'next/link';
import type { FC } from 'react';

import { cx } from '@/components/ui';
import { IconSheet } from '@/components/ui/icons';

import { useSheetHref } from './useSheetHref';

interface ISheetLinkProps {
  readonly projectId: string;
  readonly source: VorObjectSourceRead;
  /** Группа, которую выбрать на листе; `null` - просто открыть лист. */
  readonly groupKey: string | null;
  readonly withIcon?: boolean;
  /** Вместо названия листа, когда оно уже стоит рядом. */
  readonly text?: string;
}

export const SheetLink: FC<ISheetLinkProps> = ({
  projectId,
  source,
  groupKey,
  withIcon = false,
  text,
}) => (
  <Link
    href={useSheetHref(projectId, source, groupKey)}
    title={source.note ?? undefined}
    className={cx(
      'inline-flex min-h-[44px] items-center text-accent underline-offset-4 [overflow-wrap:anywhere] hover:underline [-webkit-tap-highlight-color:transparent] [touch-action:manipulation] md:min-h-[24px]',
      withIcon && 'gap-[var(--s-3)]',
    )}
  >
    {withIcon && <IconSheet width={15} height={15} className="flex-none" />}
    {text ?? source.label}
  </Link>
);
