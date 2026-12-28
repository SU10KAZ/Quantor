'use client';

import { useSearchParams } from 'next/navigation';
import { useState, type FC } from 'react';

import { TopBar } from '@/components/shell/TopBar';
import { EmptyState, ErrorState, SkeletonRows, cx } from '@/components/ui';
import { CadDraftsContext, useCadDraftGuard } from '@/components/workspace/cad/cad-drafts';
import { cadAccess } from '@/lib/cad/access';
import { useUnderground } from '@/lib/cad/underground-queries';
import { extractCode } from '@/lib/errors';
import { PROJECT_MORE_LABELS } from '@/lib/project-sections';
import { useFeatures, useMeta, useProject } from '@/lib/queries';
import { useHasPermission } from '@/lib/session';

import type { PartKind, SheetRef } from './types';
import { KIND_LABELS, undergroundErrorText } from './underground-texts';
import { UndergroundLeaveGuard } from './UndergroundLeaveGuard';
import { UndergroundWorkspace } from './UndergroundWorkspace';

interface IScreenProps {
  readonly projectId: string;
}

const MAIN = 'flex min-w-0 flex-1 flex-col lg:min-h-0 lg:overflow-hidden';
const PAD = 'px-[var(--s-5)] py-[var(--s-5)] md:px-[var(--s-6)]';

const isKind = (value: string | null): value is PartKind =>
  value !== null && Object.hasOwn(KIND_LABELS, value);

const sheetOf = (revision: string | null, page: string | null): SheetRef | null => {
  const position = Number(page ?? '1');
  return revision !== null && revision !== '' && Number.isInteger(position) && position >= 1
    ? { revision_id: revision, page_index: position - 1 }
    : null;
};

/**
 * Подземная гидроизоляция объекта (ADR-0073): одна на объект, обводят её один раз. Адрес принимает
 * вид и лист: `?kind=wall&revision=…&page=12` - так сюда ведут строки ВОР.
 */
export const UndergroundScreen: FC<IScreenProps> = ({ projectId }) => {
  const params = useSearchParams();
  const meta = useMeta();
  const access = cadAccess(meta.isSuccess, useFeatures());
  const project = useProject(projectId);
  const ledger = useUnderground(projectId, access === 'open');
  const canWrite = useHasPermission('document.upload');
  // Набранное бросили - формы начинаются заново, даже если переход не состоялся.
  const [session, setSession] = useState(0);
  const draftGuard = useCadDraftGuard(() => setSession((current) => current + 1));

  if (access !== 'open') {
    return (
      <main className={cx(MAIN, PAD)}>
        {access === 'pending' ? (
          <SkeletonRows rows={6} />
        ) : (
          <EmptyState title="Страница не найдена" />
        )}
      </main>
    );
  }

  const kind = params.get('kind');
  return (
    <CadDraftsContext value={draftGuard.drafts}>
      <UndergroundLeaveGuard draftGuard={draftGuard} />
      <TopBar
        project={{ id: projectId, name: project.data?.name }}
        title={PROJECT_MORE_LABELS.underground}
      />
      <main className={MAIN}>
        {ledger.data ? (
          <UndergroundWorkspace
            key={session}
            projectId={projectId}
            ledger={ledger.data}
            canWrite={canWrite}
            initialKind={isKind(kind) ? kind : null}
            initialSheet={sheetOf(params.get('revision'), params.get('page'))}
          />
        ) : (
          <div className={PAD}>
            {ledger.isError ? (
              <ErrorState
                title="Данные не загрузились"
                code={extractCode(ledger.error)}
                description={undergroundErrorText(ledger.error)}
                onRetry={() => void ledger.refetch()}
              />
            ) : (
              <SkeletonRows rows={6} />
            )}
          </div>
        )}
      </main>
    </CadDraftsContext>
  );
};
