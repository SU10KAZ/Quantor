'use client';

import Link from 'next/link';
import type { FC, ReactNode } from 'react';

import { ProjectSections } from '@/components/projects/ProjectSections';
import { cx, ThemeToggle } from '@/components/ui';
import { IconChevronLeft } from '@/components/ui/icons';
import {
  PROJECT_SECTION_LABELS,
  type IProjectLink,
  type ProjectSectionKey,
} from '@/lib/project-sections';

import { AccountMenu } from './AccountMenu';
import { ProjectMoreMenu } from './ProjectMoreMenu';
import { QuantorMark } from './QuantorMark';

/**
 * Шапка портала, одна на все страницы.
 *
 * В проекте: знак, имя проекта, пять разделов, действия, «Ещё» и учётная запись. Вне проекта вместо
 * имени и разделов - заголовок страницы.
 *
 * Разделы не сжимаются и не прокручиваются: сокращается имя проекта, а действия, пока им мало места,
 * стоят второй строкой. Ниже 768px разделы уходят в нижнюю полосу (`BottomNav`); у рабочей области
 * её нет, поэтому там они остаются строкой под шапкой.
 *
 * Заголовок `h1` на странице ровно один: в разделе проекта он скрыт (раздел уже подчёркнут в шапке),
 * на странице из «Ещё» стоит над содержимым.
 */

interface ITopBarProps {
  /** Проект открытой страницы; имени ещё нет - многоточие. */
  readonly project?: { readonly id: string; readonly name: string | undefined };
  /** Раздел проекта; нет - страница из «Ещё» или вне проекта, ей нужен `title`. */
  readonly section?: ProjectSectionKey;
  readonly title?: string;
  /** У страницы свой `h1`: шапка второго не ставит. */
  readonly ownHeading?: boolean;
  /** Куда вернуться со страницы вне проекта. */
  readonly back?: IProjectLink;
  /** Адрес «Листов», когда он известен странице; иначе шапка находит его сама. */
  readonly sheetsHref?: string;
  /** Ширина и отступ заголовка страницы из «Ещё»: он стоит по краю её содержимого. */
  readonly titleClassName?: string;
  readonly status?: ReactNode;
  /** Короткая сводка у заголовка: сколько проектов, документов. */
  readonly summary?: ReactNode;
  readonly actions?: ReactNode;
}

export const TopBar: FC<ITopBarProps> = ({
  project,
  section,
  title,
  ownHeading = false,
  back,
  sheetsHref,
  titleClassName,
  status,
  summary,
  actions,
}) => {
  const heading = title ?? (section ? PROJECT_SECTION_LABELS[section] : null);
  // Страница из «Ещё»: заголовок и её пометка - над содержимым, а не в шапке.
  const extra = project !== undefined && section === undefined;
  const hasActions = Boolean(actions) || (Boolean(status) && !extra);

  return (
    <>
      <header
        // Имя перехода закрепляет шапку: контент едет, шапка стоит (см. base.css).
        style={{ viewTransitionName: 'shell-topbar' }}
        className={cx(
          'safe-top sticky top-0 z-30 grid flex-none grid-cols-[minmax(0,1fr)_auto] border-b border-border bg-surface',
          project && 'md:grid-cols-[minmax(8rem,auto)_auto_1fr_auto]',
          !project && 'lg:grid-cols-[auto_1fr_auto]',
        )}
      >
        <div className="flex h-[var(--h-topbar)] min-w-0 items-center gap-[var(--s-2)] pl-[var(--s-3)] md:pl-[var(--s-5)] lg:gap-[var(--s-4)]">
          <Link
            href="/projects"
            aria-label="Quantor — к списку проектов"
            title="К списку проектов"
            transitionTypes={['nav-back']}
            className="press grid size-10 flex-none place-items-center rounded-[var(--radius-lg)] max-lg:size-11"
          >
            <QuantorMark />
          </Link>
          {project ? (
            <Link
              href={`/projects/${project.id}`}
              title={project.name}
              transitionTypes={section === 'summary' ? undefined : ['nav-back']}
              className="min-w-0 truncate rounded-[var(--radius-sm)] py-[10px] text-md font-semibold text-text hover:text-accent max-lg:py-[12px] focus-visible:-outline-offset-2 md:mr-[var(--s-4)] xl:mr-[var(--s-6)]"
            >
              {project.name ?? '…'}
            </Link>
          ) : (
            <>
              {back && (
                <Link
                  href={back.href}
                  transitionTypes={['nav-back']}
                  className="press flex min-h-10 flex-none items-center gap-[var(--s-2)] rounded-[var(--radius-sm)] pr-[var(--s-3)] text-md text-muted hover:text-text max-lg:min-h-[44px]"
                >
                  <IconChevronLeft width={16} height={16} />
                  {back.label}
                </Link>
              )}
              <h1 className="m-0 truncate text-md font-semibold">{heading}</h1>
              {summary && (
                <span className="ml-[var(--s-3)] hidden flex-none text-sm whitespace-nowrap text-muted sm:inline">
                  {summary}
                </span>
              )}
            </>
          )}
        </div>

        {project && (
          <div
            className={cx(
              'md:col-start-2 md:row-start-1 md:block',
              section === 'sheets'
                ? 'max-md:col-span-full max-md:row-start-2 max-md:border-t max-md:border-border max-md:px-[var(--s-3)]'
                : 'hidden',
            )}
          >
            <ProjectSections projectId={project.id} current={section} sheetsHref={sheetsHref} />
          </div>
        )}

        {hasActions && (
          <div
            className={cx(
              // Перенос, а не прокрутка вбок: на 360px поиск и сортировка в одну строку не помещаются.
              'col-span-full flex min-w-0 flex-wrap items-center gap-[var(--s-4)] border-t border-border px-[var(--s-5)] py-[var(--s-4)] empty:hidden sm:justify-end',
              // На листе действия короткие и встают в строку раньше: высота нужна чертежу.
              project && section !== 'sheets'
                ? 'xl:col-span-1 xl:col-start-3 xl:row-start-1 xl:flex-nowrap xl:border-t-0 xl:py-0'
                : 'lg:col-span-1 lg:row-start-1 lg:flex-nowrap lg:border-t-0 lg:py-0',
              section === 'sheets' && 'lg:col-start-3',
              !project && 'lg:col-start-2',
            )}
          >
            {!extra && status}
            {actions}
          </div>
        )}

        <div
          className={cx(
            'col-start-2 row-start-1 flex h-[var(--h-topbar)] items-center pr-[var(--s-3)] md:pr-[var(--s-5)] lg:gap-[var(--s-2)]',
            project ? 'md:col-start-4' : 'lg:col-start-3',
          )}
        >
          {project && (
            <ProjectMoreMenu projectId={project.id} current={extra ? title : undefined} />
          )}
          {section !== 'sheets' && <ThemeToggle className="hidden xl:grid" />}
          <AccountMenu />
        </div>
      </header>

      {project && section && !ownHeading && <h1 className="visually-hidden">{heading}</h1>}
      {extra && !ownHeading && (
        <div className="flex-none px-[var(--s-5)] pt-[var(--s-6)] md:px-[var(--s-7)] md:pt-[var(--s-7)]">
          <div
            className={cx(
              'mx-auto flex w-full flex-wrap items-center gap-[var(--s-4)]',
              titleClassName,
            )}
          >
            <h1 className="m-0 text-xl font-semibold">{heading}</h1>
            {status}
          </div>
        </div>
      )}
    </>
  );
};
