'use client';

import type { DocumentRead, DocumentRevisionRead, ProjectJobSummary } from '@quantor/api-client';
import type { FC, ReactNode } from 'react';

import { Button, ButtonLink, Skeleton, StatusBadge } from '@/components/ui';
import { documentSection } from '@/lib/documentSections';
import { errorMessage } from '@/lib/errors';
import { documentRecognitionStatus, geometryStatus } from '@/lib/format';
import { jobTypeLabel } from '@/lib/jobs/job-labels';
import {
  documentOpenState,
  isViewable,
  latestOpenableRevision,
  noTargetReason,
} from '@/lib/openability';

import { DocumentCadPipeline } from './DocumentCadPipeline';
import { ImportJobCard } from './ImportJobCard';

/**
 * Панель «Обработка» выбранного документа: подготовка листов и распознавание, конвейер CAD по
 * листам (за флагом `cad.export`, только для PDF) и - как проектный факт - импорт пакета.
 */

export interface IDocumentPipelinePanelProps {
  readonly projectId: string;
  readonly document: DocumentRead;
  /** `null`, пока ревизии не загружены. */
  readonly revisions: readonly DocumentRevisionRead[] | null;
  readonly cadEnabled: boolean;
  /** Последнее задание проекта (импорт пакета); `null`/`undefined` - заданий не было. */
  readonly importJob?: ProjectJobSummary | null;
  readonly onToggleCalc?: (documentId: string, includeInCalc: boolean) => void;
  readonly toggling?: boolean;
}

const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="border-t border-border pt-[var(--s-5)] first:border-t-0 first:pt-0">
    <h3 className="mb-[var(--s-4)] text-micro font-semibold tracking-[0.06em] text-muted uppercase">
      {title}
    </h3>
    {children}
  </section>
);

export const DocumentPipelinePanel: FC<IDocumentPipelinePanelProps> = ({
  projectId,
  document,
  revisions,
  cadEnabled,
  importJob = null,
  onToggleCalc,
  toggling = false,
}) => {
  const latest = revisions?.at(-1) ?? null;
  const openable = revisions ? latestOpenableRevision(document, revisions) : null;
  const state = revisions ? documentOpenState(document, revisions) : null;
  const viewable = isViewable(document);

  const recognition = latest
    ? documentRecognitionStatus(document.document_kind, latest.processing_status)
    : null;
  const geometry = latest && viewable ? geometryStatus(latest.geometry_status) : null;
  const showCad = cadEnabled && viewable && openable !== null;
  // Листы готовы, ошибок нет, распознавать нечего - норма: раздел «Подготовка» не занимает место
  // над конвейером. Без конвейера он остаётся - иначе панель пуста.
  const preparationNormal =
    revisions !== null &&
    (geometry === null || latest?.geometry_status === 'ready') &&
    recognition === null &&
    !latest?.processing_error_code &&
    state?.kind !== 'geometry_failed';
  // Последнее задание проекта - только пока идёт или если упало: готовое повторять незачем.
  const showJob =
    importJob !== null &&
    (importJob.status === 'queued' ||
      importJob.status === 'running' ||
      importJob.status === 'failed');

  return (
    <section
      aria-label="Обработка документа"
      className="flex max-h-full min-h-0 flex-col overflow-hidden rounded-[var(--radius-md)] border border-border-strong bg-surface"
    >
      <header className="flex shrink-0 flex-wrap items-center gap-[var(--s-4)] border-b border-border bg-surface-muted/35 px-[var(--s-6)] py-[var(--s-3)]">
        <div className="min-w-0 flex-1">
          {!document.include_in_calc && (
            <StatusBadge tone="neutral" dot={false}>
              Вне расчёта
            </StatusBadge>
          )}
          <h2 className="mt-0.5 text-sm font-semibold text-text [overflow-wrap:anywhere]">
            {document.display_name}
          </h2>
        </div>
        <div className="flex flex-wrap items-center gap-[var(--s-3)]">
          {onToggleCalc && (
            <Button
              compact
              disabled={toggling}
              onClick={() => onToggleCalc(document.id, !document.include_in_calc)}
            >
              {document.include_in_calc ? 'Убрать из расчёта' : 'В расчёт'}
            </Button>
          )}
          {openable ? (
            <ButtonLink
              href={`/projects/${projectId}/workspace?revision=${openable.id}`}
              variant="default"
              aria-label={`Открыть листы: ${document.display_name}`}
              transitionTypes={['nav-forward']}
            >
              Открыть
            </ButtonLink>
          ) : (
            <Button
              variant="default"
              disabled
              title={state ? noTargetReason([state]) : 'Версии файла ещё загружаются'}
            >
              Открыть
            </Button>
          )}
        </div>
      </header>

      <div className="flex min-h-0 flex-col gap-[var(--s-5)] overflow-y-auto overscroll-contain px-[var(--s-6)] py-[var(--s-5)]">
        {!(preparationNormal && showCad) && (
          <Section title="Подготовка">
            {revisions === null ? (
              <Skeleton className="h-[20px] w-[180px]" />
            ) : (
              <div className="flex flex-col gap-[var(--s-3)]">
                <div className="flex flex-wrap items-center gap-[var(--s-4)]">
                  {/* Подготовленные листы - норма: плашка только у подготовки и отказа. */}
                  {geometry && latest?.geometry_status !== 'ready' && (
                    <StatusBadge tone={geometry.tone}>{geometry.label}</StatusBadge>
                  )}
                  {preparationNormal && geometry && (
                    <p className="m-0 text-sm text-muted">Листы можно открыть.</p>
                  )}
                  {recognition && (
                    <StatusBadge tone={recognition.tone}>{recognition.label}</StatusBadge>
                  )}
                </div>
                {latest?.processing_error_code && (
                  <p className="text-xs text-danger">
                    {errorMessage(latest.processing_error_code)}
                  </p>
                )}
                {state?.kind === 'geometry_failed' && (
                  <p className="text-xs text-danger">
                    Листы подготовить не удалось
                    {state.errorCode ? `: ${errorMessage(state.errorCode)}` : '.'}
                  </p>
                )}
              </div>
            )}
          </Section>
        )}

        {showCad && openable && (
          <Section title="Расчёт листов">
            <DocumentCadPipeline
              projectId={projectId}
              revisionId={openable.id}
              section={documentSection(document.display_name, document.document_kind).section}
            />
          </Section>
        )}

        {showJob && importJob && (
          <Section title={jobTypeLabel(importJob.job_type)}>
            <ImportJobCard job={importJob} />
          </Section>
        )}
      </div>
    </section>
  );
};
