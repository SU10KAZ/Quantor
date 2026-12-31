'use client';

import Link from 'next/link';
import type { FC } from 'react';

import { cx } from '@/components/ui';
import { PROJECT_MORE_LABELS, PROJECT_SECTION_LABELS } from '@/lib/project-sections';

interface IRemarkTabsProps {
  readonly projectId: string;
  readonly current: 'list' | 'questions' | 'ifc' | 'clashes';
  readonly ifc?: boolean;
  readonly canAsk?: boolean;
  /** Флаг `cad.clashes`: без него вкладки нет. */
  readonly clashes?: boolean;
}

/** Замечания к построению и вопросы к документации - в одном разделе. */
export const RemarkTabs: FC<IRemarkTabsProps> = ({
  projectId,
  current,
  ifc = false,
  canAsk = true,
  clashes = false,
}) => {
  const base = `/projects/${projectId}/remarks`;
  const clashTab = {
    key: 'clashes',
    label: 'Коллизии АР↔КР',
    href: `${base}?tab=clashes`,
  } as const;
  const tabs = [
    { key: 'list', label: ifc ? 'Обсуждения' : PROJECT_SECTION_LABELS.remarks, href: base },
    ...(ifc ? [{ key: 'ifc', label: 'Рамки КР', href: base + '?tab=ifc' }] : []),
    ...(clashes ? [clashTab] : []),
    ...(canAsk
      ? [{ key: 'questions', label: PROJECT_MORE_LABELS.questions, href: `${base}?tab=questions` }]
      : []),
  ] as const;
  return (
    <nav aria-label="Что показать" className="flex min-w-0 flex-wrap gap-x-[var(--s-4)]">
      {tabs.map(({ key, label, href }) => (
        <Link
          key={key}
          href={href}
          aria-current={key === current ? 'page' : undefined}
          className={cx(
            'press flex min-h-[36px] touch-manipulation items-center border-b-2 text-sm max-lg:min-h-[44px]',
            key === current
              ? 'border-accent font-semibold text-text'
              : 'border-transparent text-muted hover:text-text',
          )}
        >
          {label}
        </Link>
      ))}
    </nav>
  );
};
