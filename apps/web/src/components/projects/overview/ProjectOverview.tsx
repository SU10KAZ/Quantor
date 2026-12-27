'use client';

import type { ProjectSummary } from '@quantor/api-client';
import Link from 'next/link';
import { useState, type FC } from 'react';

import { ErrorState, Skeleton, StatusBadge, cx } from '@/components/ui';
import { CAD_FEATURE } from '@/lib/cad/access';
import { extractCode } from '@/lib/errors';
import { projectStatus } from '@/lib/format';
import { documentOpenState, noTargetReason, type OpenState } from '@/lib/openability';
import { nextStep } from '@/lib/overview/next-step';
import { useProjectFloors } from '@/lib/overview/queries';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { useOverviewDocuments } from '@/lib/overview/use-overview-documents';
import { useOverviewPanel } from '@/lib/overview/use-overview-panel';
import { projectOpenTarget, revisionWorkspaceHref } from '@/lib/project-open-target';
import { useFeatures, useMeta } from '@/lib/queries';
import { useCompact } from '@/lib/use-compact';

import { BuildingIfcExport } from '../building3d/BuildingIfcExport';
import { useCadScaleNeeded } from '../CadScaleNeededCard';
import { DocumentPipelinePanel } from '../DocumentPipelinePanel';
import { ProjectVolumes } from '../ProjectVolumes';
import { UploadFilesDialog } from '../UploadFilesDialog';
import { OverviewDocuments } from './OverviewDocuments';
import { OverviewHouse } from './OverviewHouse';
import { OverviewPanel } from './OverviewPanel';
import { OverviewProgress, OverviewProgressSkeleton } from './OverviewProgress';
import { ProjectProcessing } from './ProjectProcessing';

interface IProjectOverviewProps {
  readonly projectId: string;
  readonly project: ProjectSummary | undefined;
  /** Ещё не ясно, сводка ли это: данные грузятся, а на экране одни заготовки. */
  readonly undecided?: boolean;
}

/**
 * «Обзор» проекта: слева модель здания и этажи цветом состояния листов, справа сколько принято, одно главное действие,
 * объёмы и документы. Служебное - обработка документа и проекта - открывается поверх модели, на узком
 * экране - под своей строкой.
 */
export const ProjectOverview: FC<IProjectOverviewProps> = ({
  projectId,
  project,
  undecided = false,
}) => {
  const [uploading, setUploading] = useState(false);
  const [ifcOpen, setIfcOpen] = useState(false);
  const review = useOpenSheet(projectId);
  const compact = useCompact();
  const { panel, show } = useOverviewPanel();

  const meta = useMeta();
  const features = useFeatures();
  const cadOn = features[CAD_FEATURE] === true;
  const floors = useProjectFloors(projectId, cadOn);
  const documents = useOverviewDocuments(projectId, cadOn, floors.data);
  const scaleNeeded = useCadScaleNeeded(projectId, cadOn).data?.total ?? 0;

  const revisionsOf = (id: string) => documents.revisions.get(id)?.items ?? [];
  const target = projectOpenTarget(documents.items, revisionsOf);
  const states = documents.items
    .map((document) => documentOpenState(document, revisionsOf(document.id)))
    .filter((state): state is OpenState => state !== null);

  // Флаг закрыт - листов расчёта нет; ответ о флагах ещё не пришёл - это не «закрыт».
  const known = undecided ? undefined : cadOn ? floors.data : meta.isPending ? undefined : null;
  const step = nextStep({
    documents: documents.pending || documents.failed ? null : documents.items.length,
    floors: known,
    sheetsHref: target ? revisionWorkspaceHref(projectId, target.revision.id) : null,
    blockedReason: noTargetReason(states),
  });
  const ifcEnabled = cadOn && features['cad.ifc_export'] === true;
  const current =
    step.kind === 'volumes'
      ? 4
      : step.kind === 'review' || step.kind === 'errors' || step.kind === 'open'
        ? 3
        : step.kind === 'upload' || step.kind === 'blocked'
          ? 1
          : 2;
  const reviewSheet =
    step.kind === 'review' ? step.sheet : step.kind === 'errors' ? step.sheets[0] : null;
  const floorsFailed = cadOn && floors.isError && floors.data === undefined;
  const counts = known && known.sheets_total > 0 ? known : null;

  const selected =
    panel?.kind === 'document'
      ? (documents.items.find((document) => document.id === panel.id) ?? null)
      : null;
  const projectOpen = panel?.kind === 'project';
  const wide = known !== null;
  // Дом занимает половину экрана; без него панели негде лечь, и она раскрывается под строкой.
  const aside = !compact && wide;
  const importJob = project?.last_job ?? null;
  const status = projectStatus(importJob);
  const close = (): void => show(null);

  const documentPanel = selected && (
    <DocumentPipelinePanel
      key={selected.id}
      projectId={projectId}
      document={selected}
      revisions={documents.revisions.get(selected.id)?.items ?? null}
      cadEnabled={cadOn}
      importJob={importJob}
      onToggleCalc={documents.onToggleCalc}
      toggling={documents.togglingId === selected.id}
    />
  );
  const projectPanel = projectOpen && (
    <ProjectProcessing
      projectId={projectId}
      documents={documents}
      cadOn={cadOn}
      importJob={importJob}
      onSelect={(id) => show({ kind: 'document', id })}
    />
  );
  const panelOpen = selected !== null || projectOpen;
  const processingNotes = [
    documents.jobs > 0 ? `в работе ${documents.jobs}` : null,
    scaleNeeded > 0 ? `нужен масштаб: ${scaleNeeded}` : null,
  ].filter((note) => note !== null);

  const hasHouse = known === undefined ? !floorsFailed : (known?.groups.length ?? 0) > 0;
  const hasLeft = hasHouse || (known?.unknown_floor.length ?? 0) > 0;

  return (
    <>
      <main
        className={cx(
          'touch-scope min-w-0 flex-1 bg-surface',
          wide &&
            'lg:bg-bg lg:grid lg:grid-cols-[minmax(0,1fr)_clamp(440px,44%,680px)] lg:items-start',
        )}
      >
        {wide && (
          <div
            className={cx(
              'relative flex-col bg-bg lg:sticky lg:top-[calc(var(--h-topbar)+var(--safe-t))] lg:flex lg:h-[calc(100dvh-var(--h-topbar)-var(--safe-t))]',
              hasLeft && step.kind !== 'upload' ? 'flex' : 'hidden',
            )}
          >
            <div className="flex min-h-0 flex-1 flex-col" inert={aside && panelOpen}>
              <OverviewHouse projectId={projectId} floors={known} failed={floorsFailed} />
            </div>
            {aside && documentPanel && (
              <OverviewPanel key="document" title="Обработка документа" onClose={close}>
                {documentPanel}
              </OverviewPanel>
            )}
            {aside && projectPanel && (
              <OverviewPanel key="project" title="Обработка" onClose={close}>
                {projectPanel}
              </OverviewPanel>
            )}
          </div>
        )}

        <div
          className={cx(
            'q-overview flex min-w-0 flex-col gap-[var(--s-8)] bg-surface px-[var(--s-5)] py-[var(--s-7)] md:px-[var(--s-7)] xl:px-[48px] xl:py-[48px]',
            wide
              ? 'border-border max-lg:border-t lg:min-h-[calc(100dvh-var(--h-topbar)-var(--safe-t))] lg:border-l'
              : 'mx-auto w-full max-w-[820px]',
          )}
        >
          {cadOn && !undecided && step.kind !== 'wait' && (
            <div role="group" aria-label="Этапы проекта" className="q-journey">
              <button
                type="button"
                aria-current={current === 1 ? 'step' : undefined}
                onClick={() => setUploading(true)}
              >
                <b>1</b>Загрузка
              </button>
              <button
                type="button"
                aria-expanded={projectOpen}
                aria-current={current === 2 ? 'step' : undefined}
                onClick={() => show(projectOpen ? null : { kind: 'project' })}
              >
                <b>2</b>Обработка
              </button>
              {reviewSheet || !target ? (
                <button
                  type="button"
                  aria-current={current === 3 ? 'step' : undefined}
                  disabled={!reviewSheet || review.pending !== null}
                  onClick={() => {
                    if (reviewSheet) review.open(reviewSheet);
                  }}
                >
                  <b>3</b>Проверка
                </button>
              ) : (
                <Link
                  aria-current={current === 3 ? 'step' : undefined}
                  href={revisionWorkspaceHref(projectId, target.revision.id)}
                >
                  <b>3</b>Проверка
                </Link>
              )}
              <Link
                href={'/projects/' + projectId + '/building3d'}
                aria-current={current === 4 ? 'step' : undefined}
              >
                <b>4</b>3D
              </Link>
              {ifcEnabled && (
                <button type="button" aria-expanded={ifcOpen} onClick={() => setIfcOpen((v) => !v)}>
                  <b>5</b>IFC
                </button>
              )}
            </div>
          )}
          {ifcEnabled && ifcOpen && (
            <div className="q-ifc-panel">
              <BuildingIfcExport projectId={projectId} />
            </div>
          )}
          <div>
            {floorsFailed ? (
              <ErrorState
                title="Не удалось загрузить листы"
                code={extractCode(floors.error)}
                onRetry={() => void floors.refetch()}
              />
            ) : step.kind === 'wait' ? (
              <OverviewProgressSkeleton />
            ) : (
              <OverviewProgress
                projectId={projectId}
                counts={counts}
                step={step}
                quiet={panelOpen}
                onUpload={() => setUploading(true)}
                onCompute={(id) => show({ kind: 'document', id })}
              />
            )}
          </div>
          {undecided && (
            <div role="status" aria-label="Загружается обзор">
              <Skeleton className="h-[240px] w-full" />
            </div>
          )}
          {/* Спрятано, а не снято: документы и объёмы загружаются, не дожидаясь этажей. */}
          <div className={undecided ? 'hidden' : 'contents'}>
            {cadOn && step.kind !== 'upload' && <ProjectVolumes projectId={projectId} />}

            <OverviewDocuments
              documents={documents}
              openId={selected?.id ?? null}
              status={status && <StatusBadge tone={status.tone}>{status.label}</StatusBadge>}
              onToggle={(id) => show(selected?.id === id ? null : { kind: 'document', id })}
              onAdd={() => setUploading(true)}
              onShowAll={() => show({ kind: 'project' })}
              details={aside ? null : documentPanel}
            />

            <div className="flex min-w-0 flex-col gap-[var(--s-4)]">
              <button
                type="button"
                aria-expanded={projectOpen}
                onClick={() => show(projectOpen ? null : { kind: 'project' })}
                className="inline-flex min-h-[44px] cursor-pointer items-center self-start text-sm text-muted underline-offset-4 hover:text-accent hover:underline"
              >
                {['Обработка', ...processingNotes].join(' · ')}
              </button>
              {!aside && projectPanel}
            </div>
          </div>
        </div>
      </main>

      <UploadFilesDialog
        projectId={projectId}
        open={uploading}
        onClose={() => setUploading(false)}
      />
    </>
  );
};
