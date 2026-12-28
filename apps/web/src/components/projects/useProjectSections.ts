'use client';

import { CAD_FEATURE } from '@/lib/cad/access';
import { useCadProjectRemarks } from '@/lib/cad/remark-thread-queries';
import { useProjectSheetsHref } from '@/lib/project-open-target';
import { projectSections, type IProjectSection } from '@/lib/project-sections';
import { useFeatures } from '@/lib/queries';

interface IProjectSectionsState {
  readonly sections: readonly IProjectSection[];
  /** Незакрытые замечания проекта: открытые и ждущие проверки. */
  readonly remarks: number;
}

/** Разделы проекта для шапки и нижней полосы; `sheetsHref` не передан - адрес «Листов» находится сам. */
export const useProjectSections = (
  projectId: string,
  sheetsHref?: string | null,
): IProjectSectionsState => {
  const features = useFeatures();
  const foundSheetsHref = useProjectSheetsHref(projectId, sheetsHref === undefined);
  const counts = useCadProjectRemarks(projectId, features[CAD_FEATURE] === true).data?.counts;
  return {
    sections: projectSections(
      projectId,
      features,
      sheetsHref === undefined ? foundSheetsHref : sheetsHref,
    ),
    remarks: counts ? counts.open + counts.fixed : 0,
  };
};
