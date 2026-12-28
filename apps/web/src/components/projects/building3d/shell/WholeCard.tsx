'use client';

import Link from 'next/link';
import type { FC, ReactNode } from 'react';

import { Button } from '@/components/ui';

import { useBuildingChrome } from './building-chrome';

interface IWholeCardProps {
  /** Итоги показанной модели, если сервер их считает. */
  readonly children?: ReactNode;
}

/** Карточка всего здания: сколько листов принято, что проверить и где смотреть объёмы. */
export const WholeCard: FC<IWholeCardProps> = ({ children }) => {
  const { progress, onOpenSheet, volumesHref } = useBuildingChrome();
  const next = progress?.next ?? null;
  return (
    <section
      aria-label="Всё здание"
      className="flex min-w-0 flex-col gap-[var(--s-5)] p-[var(--s-5)]"
    >
      <div>
        <h2 className="text-xl font-semibold">Всё здание</h2>
        {progress !== null && progress.total > 0 && (
          <p className="tabular mt-[var(--s-1)] text-sm text-muted">
            Принято листов: {progress.done} из {progress.total}
          </p>
        )}
      </div>
      {children}
      <p className="text-sm text-muted">Нажмите на этаж на модели или в списке</p>
      <div className="flex flex-wrap gap-[var(--s-3)]">
        {progress !== null && progress.review > 0 && next !== null && onOpenSheet !== null && (
          <Button onClick={() => onOpenSheet(next)}>Проверить, {progress.review}</Button>
        )}
        {volumesHref !== null && (
          <Link
            href={volumesHref}
            className="press flex min-h-[44px] items-center px-[var(--s-2)] text-sm text-accent hover:underline lg:min-h-[var(--h-ctl)]"
          >
            Объёмы
          </Link>
        )}
      </div>
    </section>
  );
};
