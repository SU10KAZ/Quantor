'use client';

import Link from 'next/link';
import type { FC, ReactNode } from 'react';

import { EmptyState, ErrorState } from '@/components/ui';
import { errorMessage } from '@/lib/errors';

interface IViewportAreaProps {
  revisionId: string | null;
  failure: string | null;
  loading: boolean;
  contentError: boolean;
  projectId: string;
  onRetry: () => void;
  /** Строка над холстом (вкладка CAD); холст остаётся один. */
  top?: ReactNode;
  children: ReactNode;
}

export const ViewportArea: FC<IViewportAreaProps> = ({
  revisionId,
  failure,
  loading,
  contentError,
  projectId,
  onRetry,
  top = null,
  children,
}) => {
  if (!revisionId) {
    return (
      <div className="grid h-full place-items-center p-[var(--s-7)]">
        <EmptyState
          title="Лист не выбран"
          description="Откройте лист со страницы проекта: в адресе не указано, какой файл показать."
          action={
            <Link
              href={`/projects/${projectId}`}
              className="text-sm text-accent underline underline-offset-4"
            >
              К обзору проекта
            </Link>
          }
        />
      </div>
    );
  }

  if (contentError || failure) {
    return (
      <div className="grid h-full place-items-center p-[var(--s-7)]">
        <ErrorState
          title="Документ не открылся"
          code={failure}
          description={failure ? errorMessage(failure) : 'Файл недоступен в хранилище.'}
          onRetry={onRetry}
        />
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      {top}
      <div className="relative min-h-0 flex-1">
        {children}
        {loading && (
          <div className="pointer-events-none absolute inset-0 grid place-items-center">
            <span className="rounded-[var(--radius-sm)] bg-surface px-[var(--s-5)] py-[var(--s-3)] text-xs text-muted">
              Открываем документ…
            </span>
          </div>
        )}
      </div>
    </div>
  );
};
