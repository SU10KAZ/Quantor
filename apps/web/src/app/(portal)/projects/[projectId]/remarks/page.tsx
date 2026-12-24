'use client';

import { Suspense, use } from 'react';

import { RemarksScreen } from '@/components/remarks/RemarksScreen';

/** Замечания CAD по всему проекту (ADR-0066). Закрыто флагом `cad.export`. */

interface IPageProps {
  params: Promise<{ projectId: string }>;
}

const RemarksPage = ({ params }: IPageProps) => {
  const { projectId } = use(params);
  return <RemarksScreen projectId={projectId} />;
};

// useSearchParams требует границы приостановки: без неё маршрут не предрендерится.
const RemarksRoute = ({ params }: IPageProps) => (
  <Suspense fallback={null}>
    <RemarksPage params={params} />
  </Suspense>
);

export default RemarksRoute;
