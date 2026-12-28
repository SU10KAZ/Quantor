'use client';

import type { CadProjectFloorsRead } from '@quantor/api-client';
import Link from 'next/link';
import type { FC } from 'react';

import { sheetPosition, workspaceCadHref } from '@/lib/cad/workspace-url';
import { useSheets } from '@/lib/queries';

import { TEXT_BUTTON } from './cells';

interface IReviewLinkProps {
  readonly projectId: string;
  readonly count: number;
  readonly next: NonNullable<CadProjectFloorsRead['next_review']>;
}

/** «Проверить листы, N»: открывает первый лист, который ждёт человека. */
export const ReviewLink: FC<IReviewLinkProps> = ({ projectId, count, next }) => {
  const sheets = useSheets(next.revision_id);
  const position = sheetPosition(sheets.data?.items ?? [], next.page_index) ?? next.page_index + 1;
  return (
    <Link
      href={workspaceCadHref(projectId, {
        revision: next.revision_id,
        position,
        job: null,
        view: null,
      })}
      className={TEXT_BUTTON}
    >
      Проверить листы, {count}
    </Link>
  );
};
