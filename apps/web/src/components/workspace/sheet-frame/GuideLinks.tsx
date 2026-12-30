'use client';
import Link from 'next/link';
import { useFeatures } from '@/lib/queries';
import { ifcCheckHref, ifcExportHref, isIfcEnabled } from '@/lib/project-sections';

export function GuideLinks({ projectId }: { projectId: string }) {
  const enabled = isIfcEnabled(useFeatures());
  return (
    <nav
      className="flex flex-wrap justify-center gap-x-4 text-sm text-accent [&_a]:flex [&_a]:min-h-11 [&_a]:items-center"
      aria-label="После приёмки"
    >
      {enabled && <Link href={ifcCheckHref(projectId)}>К очереди</Link>}
      <Link href={'/projects/' + projectId + '/vor'}>Объёмы</Link>
      {enabled && <Link href={ifcExportHref(projectId)}>Получить IFC</Link>}
    </nav>
  );
}
