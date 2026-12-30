'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import type { ComponentType, FC, SVGProps } from 'react';

import { useProjectSections } from '@/components/projects/useProjectSections';
import { cx } from '@/components/ui';
import {
  IconBim,
  IconEye,
  IconHome,
  IconProjects,
  IconQueue,
  IconRemarks,
  IconSettings,
  IconSheet,
  IconVolumes,
} from '@/components/ui/icons';
import { QUEUE_ACCESS_PERMISSION } from '@/lib/jobs/permissions';
import { projectRoute, type IProjectRoute, type ProjectSectionKey } from '@/lib/project-sections';
import { useHasPermission } from '@/lib/session';
import { isWorkspacePath } from '@/lib/workspace-path';

/**
 * Навигация на телефоне (<768px): туда дотягивается большой палец. В проекте - его разделы,
 * вне проекта - страницы портала.
 */

type Icon = ComponentType<SVGProps<SVGSVGElement>>;

const SECTION_ICONS: Readonly<Record<ProjectSectionKey, Icon>> = {
  summary: IconHome,
  sheets: IconSheet,
  building: IconBim,
  ifc: IconEye,
  volumes: IconVolumes,
  remarks: IconRemarks,
};

interface ITab {
  readonly href: string;
  readonly label: string;
  /** Полное имя, когда подпись сокращена. */
  readonly name?: string;
  readonly Icon: Icon;
  readonly active: boolean;
  readonly count?: number;
}

interface ITabBarProps {
  readonly label: string;
  readonly tabs: readonly ITab[];
}

const TabBar: FC<ITabBarProps> = ({ label, tabs }) => (
  <nav
    aria-label={label}
    style={{ viewTransitionName: 'shell-bottomnav' }}
    className="safe-bottom sticky bottom-0 z-30 flex flex-none border-t border-border bg-surface md:hidden"
  >
    {tabs.map(({ href, label: text, name, Icon, active, count = 0 }) => (
      <Link
        key={href}
        href={href}
        aria-label={name}
        aria-current={active ? 'page' : undefined}
        className={cx(
          'press relative flex min-h-[var(--h-bottom-nav)] min-w-0 flex-1 touch-manipulation flex-col items-center justify-center gap-[var(--s-2)] focus-visible:-outline-offset-2',
          active ? 'font-medium text-accent' : 'text-muted',
        )}
      >
        <Icon width={20} height={20} />
        <span className="text-micro">{text}</span>
        {count > 0 && (
          <span className="tabular absolute top-[5px] left-[calc(50%+12px)] text-micro leading-none text-muted">
            {count}
          </span>
        )}
      </Link>
    ))}
  </nav>
);

const ProjectTabs: FC<IProjectRoute> = ({ projectId, section }) => {
  const { sections, remarks } = useProjectSections(projectId);
  return (
    <TabBar
      label="Разделы проекта"
      tabs={sections.map(({ key, label, shortLabel, href }) => ({
        href,
        label: shortLabel ?? label,
        name: shortLabel && label,
        Icon: SECTION_ICONS[key],
        active: key === section,
        count: key === 'remarks' ? remarks : 0,
      }))}
    />
  );
};

const PortalTabs: FC<{ readonly pathname: string }> = ({ pathname }) => {
  const canSeeQueue = useHasPermission(QUEUE_ACCESS_PERMISSION);
  const tab = (href: string, label: string, Icon: Icon): ITab => ({
    href,
    label,
    Icon,
    active: pathname === href || pathname.startsWith(`${href}/`),
  });
  return (
    <TabBar
      label="Разделы портала"
      tabs={[
        tab('/projects', 'Проекты', IconProjects),
        ...(canSeeQueue ? [tab('/queue', 'Очередь', IconQueue)] : []),
        tab('/settings', 'Настройки', IconSettings),
      ]}
    />
  );
};

export const BottomNav: FC = () => {
  const pathname = usePathname() ?? '';
  // У рабочей области внизу свои кнопки, а разделы - в шапке.
  if (isWorkspacePath(pathname)) return null;
  const route = projectRoute(pathname);
  return route ? <ProjectTabs {...route} /> : <PortalTabs pathname={pathname} />;
};
