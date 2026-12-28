'use client';

import type {
  CadDocumentSummaryRead,
  DocumentRead,
  DocumentRevisionRead,
} from '@quantor/api-client';
import type { FC } from 'react';

import { Button, ButtonLink, Skeleton, StatusBadge, cx } from '@/components/ui';
import { IconBim, IconPdf, IconZip } from '@/components/ui/icons';
import { mergeDocumentActivity, type IDocumentProcessActivity } from '@/lib/cad/document-activity';
import { documentWorkProgress, type ProgressTone } from '@/lib/cad/document-progress';
import { errorMessage } from '@/lib/errors';
import {
  countOf,
  documentKind,
  documentRecognitionStatus,
  formatBytes,
  geometryStatus,
} from '@/lib/format';
import { SHEETS_FORMS } from '@/lib/format';
import { documentOpenState, isViewable, latestOpenableRevision } from '@/lib/openability';
import { progressSegments } from '@/lib/project-progress';

import { SheetStatesBar } from './SheetStatesBar';

/**
 * Строка документа в карточке проекта.
 *
 * Показывает два независимых состояния: подготовку листов, от которой зависит просмотр, и
 * распознавание, от которого он не зависит. Действие «Открыть» стоит у каждого готового
 * документа — верхняя кнопка страницы одна, а документов в проекте бывает несколько.
 *
 * Строка выбирается: кнопка на имени растянута на строку псевдоэлементом, поэтому работают
 * клик по любому месту строки, Enter и Space. Выбранный документ показывается справа в панели
 * «Обработка». Кнопка «Открыть» - ссылка в рабочую область - лежит поверх растянутой кнопки и
 * клика по строке не вызывает.
 */

const ICONS: Record<string, typeof IconPdf> = {
  pdf: IconPdf,
  recognized_package: IconZip,
  revit: IconBim,
  navisworks: IconBim,
  ifc: IconBim,
};

export interface IDocumentRowProps {
  readonly projectId: string;
  readonly document: DocumentRead;
  /** `null`, пока ревизии не загружены. */
  readonly revisions: readonly DocumentRevisionRead[] | null;
  readonly total: number;
  /** Сколько распознанных пакетов того же имени скрыто в этой строке. */
  readonly packageCount?: number;
  readonly selected?: boolean;
  readonly onSelect?: (documentId: string) => void;
  readonly onToggleCalc?: (documentId: string, includeInCalc: boolean) => void;
  readonly toggling?: boolean;
  /** Активность обработки документа (очередь CAD и т. п.). */
  readonly activity?: IDocumentProcessActivity | null;
  /** Сводка выполненных листов CAD / монолита КР по документу. */
  readonly cadSummary?: CadDocumentSummaryRead | null;
  /** Число листов-источников расчётов по id ревизии; показывается, когда нет счётчика CAD. */
  readonly sourceSheets?: ReadonlyMap<string, number>;
}

const PROGRESS_TONES: Readonly<Record<ProgressTone, string>> = {
  success: 'border-success/35 bg-success-soft text-success',
  warning: 'border-warning/40 bg-warning-soft text-warning',
  danger: 'border-danger/35 bg-danger-soft text-danger',
};

const ProcessSpinnerIcon: FC<{ readonly running: boolean }> = ({ running }) =>
  running ? (
    <svg
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      aria-hidden="true"
      className="size-4 motion-safe:animate-spin"
    >
      <circle cx="8" cy="8" r="5.5" className="opacity-25" />
      <path d="M8 2.5a5.5 5.5 0 0 1 5.5 5.5" />
      <path d="M8 13.5a5.5 5.5 0 0 1-5.5-5.5" className="opacity-65" />
    </svg>
  ) : (
    <svg
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeDasharray="3 3"
      aria-hidden="true"
      className="size-3.5 motion-safe:animate-[spin_3.2s_linear_infinite]"
    >
      <circle cx="8" cy="8" r="5.5" />
    </svg>
  );

export const DocumentRow: FC<IDocumentRowProps> = ({
  projectId,
  document,
  revisions,
  total,
  packageCount = 0,
  selected = false,
  onSelect,
  onToggleCalc,
  toggling = false,
  activity = null,
  cadSummary = null,
  sourceSheets,
}) => {
  const Icon = ICONS[document.document_kind] ?? IconPdf;
  const latest = revisions?.at(-1) ?? null;
  const openable = revisions ? latestOpenableRevision(document, revisions) : null;
  const state = revisions ? documentOpenState(document, revisions) : null;
  const effectiveActivity = mergeDocumentActivity(activity, latest);
  const progress = documentWorkProgress(cadSummary);
  // Самая свежая ревизия, с листов которой взяты данные расчётов.
  const sourceCount = progress
    ? 0
    : ([...(revisions ?? [])]
        .reverse()
        .map((revision) => sourceSheets?.get(revision.id) ?? 0)
        .find((count) => count > 0) ?? 0);
  const isRunning = (effectiveActivity?.running ?? 0) > 0;
  const isQueued = !isRunning && (effectiveActivity?.queued ?? 0) > 0;
  const activeTotal = (effectiveActivity?.running ?? 0) + (effectiveActivity?.queued ?? 0);

  const recognition = latest
    ? documentRecognitionStatus(document.document_kind, latest.processing_status)
    : null;
  const geometry = latest && isViewable(document) ? geometryStatus(latest.geometry_status) : null;
  const pageCount = latest?.source_metadata?.['page_count'];
  const sheets = latest && latest.sheet_count > 0 ? latest.sheet_count : pageCount;

  const href = openable ? `/projects/${projectId}/workspace?revision=${openable.id}` : null;
  // Готовые листы - норма: плашка только когда листы готовятся или не подготовились.
  const geometryNote = geometry && latest?.geometry_status !== 'ready' ? geometry : null;
  const meta = [
    documentKind(document.document_kind),
    latest ? formatBytes(latest.source_size) : null,
    typeof sheets === 'number' ? countOf(sheets, SHEETS_FORMS) : null,
    total > 1 ? `версий файла: ${total}` : null,
    packageCount > 0 ? `пакет распознавания${packageCount > 1 ? ` ×${packageCount}` : ''}` : null,
  ].filter((part): part is string => part !== null);

  return (
    <div
      className={cx(
        'relative grid grid-cols-[18px_minmax(0,1fr)_auto] items-start gap-x-[var(--s-4)] overflow-hidden rounded-[var(--radius-sm)] px-[var(--s-3)] py-[var(--s-3)] transition-colors motion-reduce:transition-none',
        selected
          ? 'bg-accent-soft'
          : isRunning
            ? 'bg-accent-soft/35 hover:bg-accent-soft/55'
            : 'hover:bg-surface-muted',
        isRunning && 'ring-1 ring-inset ring-accent/35',
        isQueued && !selected && 'ring-1 ring-inset ring-border-strong/70',
      )}
    >
      <Icon className={cx('mt-[2px]', selected || isRunning ? 'text-accent' : 'text-muted')} />

      <div className="min-w-0">
        <button
          type="button"
          aria-current={selected ? 'true' : undefined}
          title={document.display_name}
          onClick={() => onSelect?.(document.id)}
          className="block w-full cursor-pointer text-left text-sm leading-snug [-webkit-tap-highlight-color:transparent] [touch-action:manipulation] focus-visible:outline-none after:absolute after:inset-0 after:rounded-[var(--radius-sm)] after:content-[''] focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-[var(--focus)]"
        >
          <span className={cx('line-clamp-2 [overflow-wrap:anywhere]', selected && 'font-medium')}>
            {document.display_name}
          </span>
        </button>
        <p className="m-0 mt-[2px] text-xs text-muted">{meta.join(' · ')}</p>

        {(geometryNote || recognition || progress || sourceCount > 0 || latest === null) && (
          <div className="mt-[var(--s-2)] flex flex-wrap items-center gap-[var(--s-3)]">
            {latest === null && <Skeleton className="h-[16px] w-[90px]" />}
            {geometryNote && (
              <StatusBadge tone={geometryNote.tone}>{geometryNote.label}</StatusBadge>
            )}
            {recognition && (
              // Над растянутой кнопкой строки: иначе подсказка не всплывает.
              <span title={recognition.hint ?? undefined} className="relative z-10">
                <StatusBadge tone={recognition.tone}>{recognition.label}</StatusBadge>
              </span>
            )}
            {progress && (
              <span
                data-testid="document-progress-badge"
                data-tone={progress.tone}
                title={progress.title}
                className={cx(
                  'mono relative z-10 inline-flex items-center rounded-full border px-[var(--s-3)] py-[1px] text-micro leading-tight font-semibold',
                  PROGRESS_TONES[progress.tone],
                )}
              >
                {progress.label}
              </span>
            )}
            {sourceCount > 0 && (
              <StatusBadge tone="accent" dot={false}>
                {countOf(sourceCount, SHEETS_FORMS)} в расчётах
              </StatusBadge>
            )}
          </div>
        )}

        {progress && cadSummary && (
          <SheetStatesBar
            segments={progressSegments(cadSummary)}
            className="mt-[var(--s-3)] h-[8px] rounded-[4px]"
          />
        )}

        {latest?.processing_error_code && (
          <p className="m-0 mt-[var(--s-2)] text-xs text-danger">
            {errorMessage(latest.processing_error_code)}
          </p>
        )}

        {state?.kind === 'geometry_failed' && (
          <p className="m-0 mt-[var(--s-2)] text-xs text-danger">
            Листы подготовить не удалось
            {state.errorCode ? `: ${errorMessage(state.errorCode)}` : '.'}
          </p>
        )}

        {onToggleCalc && (
          <div className="mt-[var(--s-2)]">
            <Button
              compact
              disabled={toggling}
              onClick={() => onToggleCalc(document.id, !document.include_in_calc)}
              aria-label={
                document.include_in_calc
                  ? `Убрать ${document.display_name} из расчёта`
                  : `Включить ${document.display_name} в расчёт`
              }
              className="relative z-10"
            >
              {document.include_in_calc ? 'Убрать из расчёта' : 'В расчёт'}
            </Button>
          </div>
        )}
      </div>

      {(effectiveActivity || href) && (
        <div className="relative z-10 flex flex-none items-center gap-[var(--s-2)]">
          {effectiveActivity && (
            <span
              role="status"
              data-testid="document-process-indicator"
              data-state={isRunning ? 'running' : 'queued'}
              title={effectiveActivity.label}
              aria-label={effectiveActivity.label}
              className={cx(
                'relative inline-flex h-[26px] items-center justify-center gap-[var(--s-2)] rounded-full border px-[6px]',
                isRunning
                  ? 'border-accent/40 bg-accent-soft text-accent'
                  : 'border-border-strong bg-surface-muted text-muted',
              )}
            >
              {isRunning && (
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute -inset-0.5 rounded-full bg-accent/25 motion-safe:animate-ping"
                />
              )}
              <ProcessSpinnerIcon running={isRunning} />
              {activeTotal > 1 && (
                <span className="mono pr-[2px] text-micro leading-none font-semibold">
                  {activeTotal}
                </span>
              )}
            </span>
          )}
          {href && (
            <ButtonLink
              href={href}
              compact
              variant="default"
              aria-label={`Открыть ${document.display_name}`}
              className="relative z-10 flex-none"
            >
              Открыть
            </ButtonLink>
          )}
        </div>
      )}

      {isRunning && (
        <span
          aria-hidden="true"
          data-testid="document-process-bar"
          className="pointer-events-none absolute inset-x-0 bottom-0 h-[2px] overflow-hidden bg-accent/15"
        >
          <span className="animate-process-sweep block h-full w-1/3 rounded-full bg-accent" />
        </span>
      )}
    </div>
  );
};
