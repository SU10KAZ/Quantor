'use client';

import type { FC } from 'react';

import { TopBar } from '@/components/shell/TopBar';
import { EmptyState, SkeletonRows } from '@/components/ui';
import { VolumesScreen } from '@/components/volumes/VolumesScreen';
import { cadAccess } from '@/lib/cad/access';
import { useFeatures, useMeta, useProject } from '@/lib/queries';

/** Страница раздела «Объёмы» (адрес `/vor`): шапка и доступ. Закрыто флагом `cad.export`. */

interface IScreenProps {
  readonly projectId: string;
}

const MAIN = 'min-w-0 flex-1 px-[var(--s-5)] py-[var(--s-6)] md:px-[var(--s-7)]';

export const VorFillScreen: FC<IScreenProps> = ({ projectId }) => {
  const meta = useMeta();
  const access = cadAccess(meta.isSuccess, useFeatures());
  const project = useProject(projectId);
  const shown = { id: projectId, name: project.data?.name };

  if (access === 'open') {
    return (
      <>
        <TopBar project={shown} section="volumes" ownHeading />
        <VolumesScreen projectId={projectId} />
      </>
    );
  }
  if (access === 'pending') {
    return (
      <>
        <TopBar project={shown} section="volumes" />
        <main className={MAIN}>
          <SkeletonRows rows={6} />
        </main>
      </>
    );
  }
  return (
    <>
      <TopBar project={shown} ownHeading />
      <main className={MAIN}>
        <EmptyState title="Страница не найдена" />
      </main>
    </>
  );
};
