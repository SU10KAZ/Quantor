'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { use } from 'react';

import { ProjectIfc } from '@/components/projects/ProjectIfc';
import { TopBar } from '@/components/shell/TopBar';
import { isIfcEnabled, ifcCheckHref, ifcExportHref } from '@/lib/project-sections';
import { useFeatures, useMeta, useProject } from '@/lib/queries';

const IfcPage = ({ params }: { params: Promise<{ projectId: string }> }) => {
  const { projectId } = use(params);
  const project = useProject(projectId);
  const meta = useMeta();
  const features = useFeatures();
  const enabled = isIfcEnabled(features);
  const checking = useSearchParams().get('check') === '1';
  return (
    <>
      <TopBar project={{ id: projectId, name: project.data?.name }} section="ifc" ownHeading />
      <main className="q-ifc-page touch-scope">
        <Link href={'/projects/' + projectId}>← К обзору проекта</Link>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h1>{checking ? 'Проверка IFC' : 'Получить IFC'}</h1>
          {enabled && (
            <Link
              className={checking ? 'q-ifc-go' : 'q-ifc-go lg:!hidden'}
              href={checking ? ifcExportHref(projectId) : ifcCheckHref(projectId)}
            >
              {checking ? 'Получить IFC' : 'Проверка IFC'}
            </Link>
          )}
        </div>
        <p>{project.data?.name}</p>
        {enabled ? (
          <ProjectIfc
            key={projectId + String(checking)}
            checking={checking}
            projectId={projectId}
          />
        ) : (
          <p role="status">{meta.isPending ? 'Загружаем настройки…' : 'Выгрузка IFC недоступна'}</p>
        )}
      </main>
    </>
  );
};
export default IfcPage;
