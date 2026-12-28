'use client';

import Link from 'next/link';
import { use } from 'react';

import { ProjectIfc } from '@/components/projects/ProjectIfc';
import { TopBar } from '@/components/shell/TopBar';
import { CAD_FEATURE } from '@/lib/cad/access';
import { useFeatures, useMeta, useProject } from '@/lib/queries';

const IfcPage = ({ params }: { params: Promise<{ projectId: string }> }) => {
  const { projectId } = use(params);
  const project = useProject(projectId);
  const meta = useMeta();
  const features = useFeatures();
  const enabled = features[CAD_FEATURE] === true && features['cad.ifc_export'] === true;
  return (
    <>
      <TopBar project={{ id: projectId, name: project.data?.name }} section="summary" />
      <main className="q-ifc-page touch-scope">
        <Link href={'/projects/' + projectId}>← К обзору проекта</Link>
        <h1>Получить IFC</h1>
        <p>{project.data?.name}</p>
        {enabled ? (
          <ProjectIfc key={projectId} projectId={projectId} />
        ) : (
          <p role="status">{meta.isPending ? 'Загружаем настройки…' : 'Выгрузка IFC недоступна'}</p>
        )}
      </main>
    </>
  );
};
export default IfcPage;
