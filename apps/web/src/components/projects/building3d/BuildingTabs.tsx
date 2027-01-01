import Link from 'next/link';
import { ifcCheckHref, ifcExportHref } from '@/lib/project-sections';

interface BuildingTabsProps {
  readonly projectId: string;
  readonly volume: string | null;
  readonly frame: 'building' | 'volume';
  readonly checking: boolean;
  readonly exporting: boolean;
}

export function BuildingTabs({ projectId, volume, frame, checking, exporting }: BuildingTabsProps) {
  const root = '/projects/' + projectId + '/building3d';
  const suffix = volume ? '&volume=' + encodeURIComponent(volume) + '&frame=' + frame : '';
  return (
    <nav
      aria-label="Здание и IFC"
      className="flex flex-none justify-center gap-1 border-b border-border bg-surface px-2"
    >
      {(
        [
          ['3D-модель', root + (volume ? '?source=masks' + suffix : ''), !checking && !exporting],
          ['Проверка IFC', ifcCheckHref(projectId) + suffix, checking],
          ['Получить IFC', ifcExportHref(projectId) + suffix, exporting && !checking],
        ] as const
      ).map(([label, href, active]) => (
        <Link
          key={label}
          prefetch={false}
          scroll={false}
          href={href}
          aria-current={active ? 'page' : undefined}
          className={
            'flex min-h-[44px] items-center justify-center whitespace-nowrap border-b-2 px-2 text-xs font-medium md:px-4 md:text-sm ' +
            (active ? 'border-accent text-accent' : 'border-transparent text-muted hover:text-text')
          }
        >
          {label}
        </Link>
      ))}
    </nav>
  );
}
