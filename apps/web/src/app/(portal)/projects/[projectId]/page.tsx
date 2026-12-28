'use client';

import { Suspense, use, ViewTransition } from 'react';

import { OverviewScreen } from '@/components/projects/overview/OverviewScreen';
import { TopBar } from '@/components/shell/TopBar';
import { useProject } from '@/lib/queries';

interface IPageProps {
  params: Promise<{ projectId: string }>;
}

/** «Обзор» проекта: что принято, что дальше, объёмы и документы. */
const ProjectPage = ({ params }: IPageProps) => {
  const { projectId } = use(params);
  const project = useProject(projectId);

  return (
    <>
      <TopBar project={{ id: projectId, name: project.data?.name }} section="summary" />
      <OverviewScreen projectId={projectId} project={project.data} />
    </>
  );
};

// useSearchParams требует границы приостановки: без неё маршрут не предрендерится.
const ProjectRoute = ({ params }: IPageProps) => (
  <Suspense fallback={null}>
    <ViewTransition
      enter={{ 'nav-forward': 'nav-forward', 'nav-back': 'nav-back', default: 'none' }}
      exit={{ 'nav-forward': 'nav-forward', 'nav-back': 'nav-back', default: 'none' }}
      default="none"
    >
      <ProjectPage params={params} />
    </ViewTransition>
  </Suspense>
);

export default ProjectRoute;
