'use client';

import type { ProjectJobSummary } from '@quantor/api-client';
import { useMemo, useState, type FC } from 'react';

import { Button, EmptyState, SegmentedControl } from '@/components/ui';
import type { DocumentScope } from '@/lib/documentSections';
import { jobTypeLabel } from '@/lib/jobs/job-labels';
import type { IOverviewDocuments } from '@/lib/overview/use-overview-documents';
import { sourceSheetsByRevision, useTenderSourceSheets } from '@/lib/tender/sources';

import { CadQueueCard } from '../CadQueueCard';
import { CadScaleNeededCard } from '../CadScaleNeededCard';
import { DocumentSections } from '../DocumentSections';
import { ImportJobCard } from '../ImportJobCard';
import { ProjectBaseStatus } from '../ProjectBaseStatus';

interface IProjectProcessingProps {
  readonly projectId: string;
  readonly documents: IOverviewDocuments;
  readonly cadOn: boolean;
  readonly importJob: ProjectJobSummary | null;
  readonly onSelect: (documentId: string) => void;
}

/** Служебное по проекту: импорт, листы без масштаба, очередь, база TENDER и все файлы по разделам. */
export const ProjectProcessing: FC<IProjectProcessingProps> = ({
  projectId,
  documents,
  cadOn,
  importJob,
  onSelect,
}) => {
  const [scope, setScope] = useState<DocumentScope>('calc');
  const { grouped } = documents;
  const groups = scope === 'calc' ? grouped.calc : grouped.other;
  const otherScope: DocumentScope = scope === 'calc' ? 'other' : 'calc';
  const otherCount = scope === 'calc' ? grouped.otherCount : grouped.calcCount;
  // Листы-источники расчётов - одним запросом на проект.
  const sourceList = useTenderSourceSheets(projectId, null);
  const sourceSheets = useMemo(
    () => sourceSheetsByRevision(sourceList.data?.sheets ?? []),
    [sourceList.data],
  );
  const showJob = importJob !== null && ['queued', 'running', 'failed'].includes(importJob.status);

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-5)]">
      {showJob && (
        <section className="rounded-[var(--radius-md)] border border-border-strong bg-surface px-[var(--s-6)] py-[var(--s-5)]">
          <h3 className="m-0 mb-[var(--s-4)] text-sm font-medium">
            {jobTypeLabel(importJob.job_type)}
          </h3>
          <ImportJobCard job={importJob} />
        </section>
      )}

      {/* Блоки ниже ставят отступ сами, когда им есть что показать. */}
      <div className="flex flex-col [&>*]:mb-0! gap-[var(--s-5)] empty:hidden">
        {cadOn && <CadScaleNeededCard projectId={projectId} />}
        {cadOn && <CadQueueCard projectId={projectId} />}
        <ProjectBaseStatus projectId={projectId} />
      </div>

      {documents.items.length > 0 && (
        <section
          aria-label="Все документы"
          className="rounded-[var(--radius-md)] border border-border-strong bg-surface"
        >
          <header className="flex flex-wrap items-center justify-between gap-[var(--s-4)] border-b border-border px-[var(--s-6)] py-[var(--s-3)]">
            <h3 className="m-0 text-sm font-medium">Все документы</h3>
            <SegmentedControl<DocumentScope>
              label="Категория документов"
              value={scope}
              onChange={setScope}
              options={[
                { value: 'calc', label: `Для расчёта: ${grouped.calcCount}` },
                { value: 'other', label: `Прочие: ${grouped.otherCount}` },
              ]}
            />
          </header>
          <div className="px-[var(--s-6)]">
            {groups.length > 0 ? (
              <DocumentSections
                key={projectId}
                projectId={projectId}
                documents={documents.items}
                groups={groups}
                revisionsOf={(id) => documents.revisions.get(id)}
                onSelect={onSelect}
                onToggleCalc={documents.onToggleCalc}
                togglingId={documents.togglingId}
                activityByDocument={documents.activity}
                summaryByDocument={scope === 'calc' ? documents.counts : undefined}
                sourceSheets={sourceSheets}
              />
            ) : (
              <div className="py-[var(--s-6)]">
                <EmptyState
                  compact
                  title={scope === 'calc' ? 'Документов для расчёта нет' : 'Прочих документов нет'}
                  action={
                    otherCount > 0 ? (
                      <Button onClick={() => setScope(otherScope)}>
                        {scope === 'calc' ? 'Показать прочие' : 'Показать для расчёта'}
                      </Button>
                    ) : undefined
                  }
                />
              </div>
            )}
          </div>
        </section>
      )}
    </div>
  );
};
