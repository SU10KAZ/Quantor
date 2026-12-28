'use client';

import type { FC } from 'react';

import { DocQuestionsTable } from '@/components/consistency/DocQuestionsTable';
import { DocSearchSummaryPanel } from '@/components/consistency/DocSearchSummaryPanel';
import { ErrorState, SkeletonRows } from '@/components/ui';
import { useDocQuestions } from '@/lib/consistency/doc-question-queries';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';

/** «Вопросы к документации» внутри раздела замечаний: те же данные и таблица, что на своей странице. */
export const RemarkQuestions: FC<{ readonly projectId: string }> = ({ projectId }) => {
  const questions = useDocQuestions(projectId, true);
  return (
    <div className="touch-scope min-w-0 flex-1 px-[var(--s-5)] py-[var(--s-5)] md:px-[var(--s-6)] lg:min-h-0 lg:overflow-y-auto lg:overscroll-contain">
      <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-[var(--s-5)]">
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
    </div>
  );
};
