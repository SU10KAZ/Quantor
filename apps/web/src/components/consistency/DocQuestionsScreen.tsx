'use client';

import type { FC } from 'react';

import { TopBar } from '@/components/shell/TopBar';
import { EmptyState, ErrorState, SkeletonRows } from '@/components/ui';
import { consistencyAccess } from '@/lib/consistency/access';
import { useDocQuestions } from '@/lib/consistency/doc-question-queries';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';
import { PROJECT_MORE_LABELS } from '@/lib/project-sections';
import { useFeatures, useMeta, useProject } from '@/lib/queries';

import { DocQuestionsTable } from './DocQuestionsTable';
import { DocSearchSummaryPanel } from './DocSearchSummaryPanel';

/**
 * Экран «Вопросы к документации» (ADR-0043, шаг 2, В4). Закрыт флагом `project.consistency`:
 * при выключенном флаге страницы нет, пока мета не пришла — заглушка загрузки.
 */

interface IScreenProps {
  readonly projectId: string;
}

const MAIN = 'min-w-0 flex-1 px-[var(--s-5)] py-[var(--s-6)] md:px-[var(--s-7)]';

export const DocQuestionsScreen: FC<IScreenProps> = ({ projectId }) => {
  const meta = useMeta();
  const access = consistencyAccess(meta.isSuccess, useFeatures());
  const project = useProject(projectId);
  const questions = useDocQuestions(projectId, access === 'open');

  const shown = { id: projectId, name: project.data?.name };
  const bar = (
    <TopBar project={shown} title={PROJECT_MORE_LABELS.questions} titleClassName="max-w-[1200px]" />
  );

  if (access === 'pending') {
    return (
      <>
        {bar}
        <main className={MAIN}>
          <SkeletonRows rows={6} />
        </main>
      </>
    );
  }

  if (access === 'hidden') {
    return (
      <>
        <TopBar project={shown} ownHeading />
        <main className={MAIN}>
          <EmptyState title="Страница не найдена" />
        </main>
      </>
    );
  }

  return (
    <>
      {bar}
      <main className={`${MAIN} md:py-[var(--s-7)]`}>
        <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-[var(--s-5)]">
          <p className="max-w-[80ch] text-sm text-muted">
            Размеры и параметры, которые нужны расчёту и не заданы в чертежах явно. Поиск даёт
            кандидатов с цитатой и страницей — ответом они становятся после подтверждения человеком.
            «Нет в проекте» — это не ноль.
          </p>
          {questions.isPending && <SkeletonRows rows={6} />}
          {questions.isError && (
            <ErrorState
              title="Вопросы не загрузились"
              code={extractCode(questions.error)}
              description={
                extractMessage(questions.error) ?? errorMessage(extractCode(questions.error))
              }
              onRetry={() => void questions.refetch()}
            />
          )}
          {questions.data && (
            <>
              <DocSearchSummaryPanel projectId={projectId} data={questions.data} />
              <DocQuestionsTable projectId={projectId} questions={questions.data.questions} />
            </>
          )}
        </div>
      </main>
    </>
  );
};
