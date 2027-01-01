'use client';

import type { CadProjectCountsRead, ProjectSummary } from '@quantor/api-client';
import Link from 'next/link';
import { useState, type FC } from 'react';

import { Skeleton, StatusBadge } from '@/components/ui';
import { DOCUMENTS_FORMS, SHEETS_FORMS, countOf, formatWhen, projectStatus } from '@/lib/format';
import { progressSegments, progressTitle } from '@/lib/project-progress';
import { ifcCheckHref, ifcExportHref, PROJECT_SECTION_LABELS } from '@/lib/project-sections';
import { useShown } from '@/lib/use-shown';

import { HouseThumbnail } from './overview/HouseThumbnail';
import { SheetStatesBar } from './SheetStatesBar';

interface IProjectCardProps {
  readonly project: ProjectSummary;
  readonly counts: CadProjectCountsRead | null;
  /** Счётчики ещё не пришли: их место занято. */
  readonly waiting: boolean;
  readonly cadEnabled: boolean;
  readonly ifcEnabled?: boolean;
  readonly onShown: () => void;
}

/** Проект карточкой: модель, имя, сколько листов принято и когда проект менялся. */
export const ProjectCard: FC<IProjectCardProps> = ({
  project,
  counts,
  waiting,
  onShown,
  cadEnabled,
  ifcEnabled,
}) => {
  const [shown, setShown] = useState(false);
  const card = useShown<HTMLLIElement>(() => {
    setShown(true);
    onShown();
  });
  const status = projectStatus(project.last_job);
  const showModel = cadEnabled && project.sheet_count > 0;
  const checked = counts !== null && counts.sheets_total > 0 ? counts : null;
  const about = [
    countOf(project.document_count, DOCUMENTS_FORMS),
    project.status === 'archived' ? 'в архиве' : null,
  ].filter((part) => part !== null);

  return (
    <li ref={card} className={showModel ? 'min-w-0 q-ifc-item' : 'min-w-0'}>
      <Link
        href={`/projects/${project.id}`}
        // Уход вглубь: страница проекта въезжает справа, список уходит влево.
        transitionTypes={['nav-forward']}
        className="q-card group flex h-full flex-col overflow-hidden rounded-[var(--radius-lg)] border border-border bg-surface transition-colors duration-[var(--dur-fast)] hover:border-border-control"
      >
        <span className="q-shot flex h-[200px] flex-none items-center justify-center border-b border-border bg-surface-muted sm:h-[280px] xl:h-[400px]">
          <HouseThumbnail
            projectId={project.id}
            hasSheets={project.sheet_count > 0 && counts !== null}
            enabled={shown && checked !== null}
            // Счётчики приходят порцией раньше, чем до карточки докрутят: снимок ждёт показа.
            waiting={waiting || (checked !== null && !shown)}
          />
        </span>
        <span className="q-card-body flex flex-1 flex-col px-[var(--s-6)] py-[var(--s-6)]">
          <span className="line-clamp-2 text-lg font-semibold [overflow-wrap:anywhere] group-hover:text-accent">
            {project.name}
          </span>
          <span className="mt-[var(--s-2)] flex min-h-[24px] flex-wrap items-center gap-x-[var(--s-4)] gap-y-[var(--s-2)] text-sm text-muted">
            {about.join(', ')}
            {status && <StatusBadge tone={status.tone}>{status.label}</StatusBadge>}
          </span>
          <span className="mt-auto flex items-baseline justify-between gap-[var(--s-4)] pt-[var(--s-6)] text-md">
            {waiting ? (
              <Skeleton className="h-[16px] w-[150px]" />
            ) : (
              <span className={checked ? 'font-medium' : 'text-muted'}>
                {checked
                  ? progressTitle(checked)
                  : project.sheet_count > 0
                    ? countOf(project.sheet_count, SHEETS_FORMS)
                    : 'Листов пока нет'}
              </span>
            )}
            <span className="flex-none text-sm text-muted">{formatWhen(project.updated_at)}</span>
          </span>
          {/* Место полосы занято и без неё: карточки ряда одной высоты, ответ ничего не сдвигает. */}
          <span className="mt-[var(--s-4)] block h-[8px]">
            {checked && (
              <SheetStatesBar
                segments={progressSegments(checked)}
                className="h-[8px] rounded-[3px]"
              />
            )}
          </span>
        </span>
      </Link>
      {showModel && (
        <div className="q-ifc-links">
          <Link
            className={ifcEnabled ? 'q-ifc-go min-w-11 flex-none!' : 'q-ifc-go'}
            href={`/projects/${project.id}/building3d`}
            prefetch={false}
            aria-label="3D-модель здания"
            aria-description={project.name}
            title={`3D-модель · ${project.name}`}
          >
            {ifcEnabled ? '3D' : '3D-модель'}
          </Link>
          {ifcEnabled && (
            <>
              <Link
                className="q-ifc-go"
                prefetch={false}
                href={ifcCheckHref(project.id)}
                aria-label={`${PROJECT_SECTION_LABELS.ifc} · ${project.name}`}
              >
                {PROJECT_SECTION_LABELS.ifc}
              </Link>
              <Link
                className="q-ifc-go q-ifc-get"
                prefetch={false}
                href={ifcExportHref(project.id)}
                aria-label={'Получить IFC · ' + project.name}
              >
                Получить IFC
              </Link>
            </>
          )}
        </div>
      )}
    </li>
  );
};
