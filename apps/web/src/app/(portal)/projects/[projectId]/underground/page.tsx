'use client';

import { Suspense, use } from 'react';

import { UndergroundScreen } from '@/components/cad/underground/UndergroundScreen';

/** Подземная гидроизоляция объекта (ADR-0073). Закрыто флагом `cad.export`. */

interface IPageProps {
  params: Promise<{ projectId: string }>;
}

const UndergroundPage = ({ params }: IPageProps) => {
  const { projectId } = use(params);
  return <UndergroundScreen projectId={projectId} />;
};

// useSearchParams требует границы приостановки: без неё маршрут не предрендерится.
const UndergroundRoute = ({ params }: IPageProps) => (
  <Suspense fallback={null}>
    <UndergroundPage params={params} />
  </Suspense>
);

export default UndergroundRoute;
