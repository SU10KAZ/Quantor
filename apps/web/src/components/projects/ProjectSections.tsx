'use client';

import Link from 'next/link';
import type { FC } from 'react';

import { cx } from '@/components/ui';
import type { ProjectSectionKey } from '@/lib/project-sections';

import { useProjectSections } from './useProjectSections';

interface IProjectSectionsProps {
  readonly projectId: string;
  /** Открытый раздел; нет - страница из «Ещё», ничего не подчёркнуто. */
  readonly current?: ProjectSectionKey;
  /** Адрес раздела «Листы»; не передан - полоса находит сама, `null` - раздела нет. */
  readonly sheetsHref?: string | null;
}

/** Разделы проекта словами в шапке; от 768px - в её строке, на телефоне - строкой под ней. */
export const ProjectSections: FC<IProjectSectionsProps> = ({ projectId, current, sheetsHref }) => {
  const { sections, remarks } = useProjectSections(projectId, sheetsHref);
  return (
    <nav aria-label="Разделы проекта" className="flex h-full max-md:h-[44px]">
      {sections.map((section) => {
        const here = section.key === current;
        return (
          <Link
            key={section.key}
            href={section.href}
            aria-current={here ? 'page' : undefined}
            aria-label={section.shortLabel && section.label}
            className={cx(
              'relative flex h-full flex-none items-center gap-[var(--s-3)] px-[10px] text-md whitespace-nowrap transition-colors duration-[var(--dur-fast)] focus-visible:-outline-offset-2 lg:px-[14px]',
              'max-md:flex-auto max-md:justify-center max-md:px-[var(--s-2)] max-md:text-sm',
              here ? 'font-medium text-text' : 'text-muted hover:text-text',
            )}
          >
            {section.shortLabel ? (
              <>
                <span className="max-md:hidden">{section.label}</span>
                <span className="md:hidden">{section.shortLabel}</span>
              </>
            ) : (
              section.label
            )}
            {section.key === 'remarks' && remarks > 0 && (
              <span className="tabular text-xs font-normal text-muted">{remarks}</span>
            )}
            {here && (
              <span
                aria-hidden="true"
                className="absolute inset-x-[10px] bottom-0 h-[2px] bg-accent max-md:inset-x-[var(--s-2)] lg:inset-x-[14px]"
              />
            )}
          </Link>
        );
      })}
    </nav>
  );
};
