'use client';

import Link from 'next/link';
import type { FC } from 'react';

import { TopBar } from '@/components/shell/TopBar';
import { EmptyState, ErrorState, SkeletonRows } from '@/components/ui';
import { IconChevronLeft, IconChevronRight } from '@/components/ui/icons';
import { cadAccess } from '@/lib/cad/access';
import { QUEUE_ACCESS_PERMISSION } from '@/lib/jobs/permissions';
import { useFeatures, useMeta, useProject } from '@/lib/queries';
import { useSession } from '@/lib/session';

import { ProjectAiStages } from './ProjectAiStages';

const LINK =
  'inline-flex min-h-11 items-center gap-1 text-sm font-medium text-accent hover:underline';

const TASKS = [
  [
    'Оформление и координация',
    'При автозапуске ИИ разбирает подписи штриховок и предлагает, как совместить оси этажей. Движок проверяет привязку.',
    'Автоматически',
  ],
  [
    'Правщик и проверщик',
    'Правщик ищет пропуски и лишние контуры, проверщик сверяет результат. Можно повторить этап для подходящих видов или открыть отдельный лист.',
    'Автоматически или вручную',
  ],
  [
    'Монолит',
    'При автозапуске ИИ уточняет оформление нового тома. Геометрию строит движок. До публикации контуров на отдельных листах доступна команда «Доработать (ИИ)».',
    'При загрузке или вручную',
  ],
  [
    'Сопоставление ВОР',
    'При наличии ведомости и доступа к подсказкам ИИ предлагает связи по названиям позиций. Вы решаете, какие связи принять.',
    'Вручную',
  ],
] as const;

export const ProjectAgents: FC<{ projectId: string }> = ({ projectId }) => {
  const session = useSession();
  const meta = useMeta();
  const access = cadAccess(meta.isSuccess, useFeatures());
  const project = useProject(projectId);
  const permissions = session.data?.permissions ?? [];
  const canRun = permissions.includes('document.upload');
  const canOpen = permissions.includes('document.read');
  const canConfigure = permissions.includes(QUEUE_ACCESS_PERMISSION);
  const base = `/projects/${encodeURIComponent(projectId)}`;
  const error = [session, meta, project].find((item) => item.isError);

  return (
    <>
      <TopBar project={{ id: projectId, name: project.data?.name }} ownHeading />
      <main className="mx-auto w-full min-w-0 max-w-[1180px] flex-1 px-[var(--s-5)] pb-[var(--s-7)] md:px-[var(--s-7)]">
        <Link className={LINK} href={base} transitionTypes={['nav-back']}>
          <IconChevronLeft width={16} height={16} /> Обзор
        </Link>
        <h1 className="mb-[var(--s-5)] text-xl font-semibold text-text">Агенты и настройки</h1>
        {error ? (
          <ErrorState
            title="Не удалось проверить доступ к проекту"
            onRetry={() => void error.refetch()}
          />
        ) : session.isPending || project.isPending || access === 'pending' ? (
          <SkeletonRows rows={5} />
        ) : access !== 'open' || !permissions.includes('project.read') ? (
          <EmptyState
            title="Проверка чертежей недоступна"
            description="Для просмотра нужны доступ к проекту и включённый раздел CAD."
          />
        ) : (
          <>
            <p className="mb-[var(--s-4)] text-sm text-muted">
              Модель КР строит движок. Проверка её контуров проходит отдельно в разделе «Здание».{' '}
              {canOpen && (
                <Link className={LINK} href={base + '/building3d?source=masks&list=1&filter=focus'}>
                  Листы КР <IconChevronRight />
                </Link>
              )}
            </p>
            <ProjectAiStages projectId={projectId} canRun={canRun} canOpen={canOpen} />
            <h2 className="mb-[var(--s-3)] text-md font-semibold text-text">Задачи и навыки</h2>
            <dl className="m-0 divide-y divide-border rounded-[var(--radius-lg)] border border-border bg-surface px-[var(--s-5)] text-sm">
              {TASKS.map(([role, text, mode]) => (
                <div
                  key={role}
                  className="grid gap-1 py-[var(--s-4)] md:grid-cols-[minmax(12rem,1fr)_2fr] md:gap-6"
                >
                  <dt className="font-medium text-text">
                    {role}
                    <span className="block text-xs font-normal text-muted">{mode}</span>
                  </dt>
                  <dd className="m-0 max-w-[72ch] text-muted">
                    {text}
                    {role === 'Сопоставление ВОР' && canOpen && (
                      <div>
                        <Link href={`${base}/vor`} className={LINK}>
                          Объёмы <IconChevronRight />
                        </Link>
                      </div>
                    )}
                  </dd>
                </div>
              ))}
            </dl>
            <section className="mt-[var(--s-5)] rounded-[var(--radius-lg)] border border-border bg-surface px-[var(--s-5)] py-[var(--s-4)]">
              <h2 className="m-0 text-md font-semibold text-text">Настройки ИИ</h2>
              <p className="mt-2 max-w-[80ch] text-sm text-muted">
                Администратор на сервере задаёт доступ проекта, модели и материалы для проверки.
                Навыки среды разработки не запускаются из портала. Для пяти ролей CAD системный
                администратор может менять общие инструкции и смотреть статистику в разделе «Промпты
                ИИ».
              </p>
              {canConfigure && (
                <Link className={LINK} href="/ai-prompts">
                  Промпты ИИ <IconChevronRight />
                </Link>
              )}
            </section>
          </>
        )}
      </main>
    </>
  );
};
