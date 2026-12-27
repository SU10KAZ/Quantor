'use client';

import type {
  CadDocumentSummaryRead,
  DocumentRead,
  DocumentRevisionRead,
} from '@quantor/api-client';
import { useMemo, useState, type FC } from 'react';

import { cx } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import { mergeDocumentActivity, type IDocumentProcessActivity } from '@/lib/cad/document-activity';
import { sectionWorkProgress, type ProgressTone } from '@/lib/cad/document-progress';
import { groupDocuments, type ISectionGroup, type SectionId } from '@/lib/documentSections';

import { DocumentRow } from './DocumentRow';

/**
 * Документы проекта по разделам проектной документации.
 *
 * Раздел определяется по шифру в имени файла (`lib/documentSections`), у PDF отмечен
 * распознанный пакет того же имени. Клик по строке выбирает документ (`onSelect`). Группы
 * сворачиваются; свёрнутые разделы помнятся в localStorage на проект. Хранилище может быть недоступно — тогда выбор живёт до
 * закрытия вкладки.
 */

export interface IRevisionsInfo {
  readonly items: readonly DocumentRevisionRead[];
  readonly total: number;
}

export interface IDocumentSectionsProps {
  readonly projectId: string;
  readonly documents: readonly DocumentRead[];
  /** `undefined`/`null`, пока ревизии документа не загружены. */
  readonly revisionsOf: (documentId: string) => IRevisionsInfo | null | undefined;
  /** Выбранный документ: его обработка показана рядом со списком. */
  readonly selectedId?: string | null;
  readonly onSelect?: (documentId: string) => void;
  /** Предварительно сгруппированный список (например, «Для расчёта» или «Прочие»). */
  readonly groups?: readonly ISectionGroup<DocumentRead>[];
  readonly onToggleCalc?: (documentId: string, includeInCalc: boolean) => void;
  readonly togglingId?: string | null;
  /** Активность обработки по id документа для индикации альбомов и секций. */
  readonly activityByDocument?: ReadonlyMap<string, IDocumentProcessActivity>;
  /** Сводка выполненных листов по id документа (вкладка «Для расчёта»). */
  readonly summaryByDocument?: ReadonlyMap<string, CadDocumentSummaryRead>;
  /** Число листов-источников расчётов по id ревизии. */
  readonly sourceSheets?: ReadonlyMap<string, number>;
}

const PROGRESS_TONES: Readonly<Record<ProgressTone, string>> = {
  success: 'border-success/35 bg-success-soft text-success',
  warning: 'border-warning/40 bg-warning-soft text-warning',
  danger: 'border-danger/35 bg-danger-soft text-danger',
};

export const collapsedKey = (projectId: string): string =>
  `quantor.documentSections.collapsed.${projectId}`;

const readCollapsed = (projectId: string): ReadonlySet<SectionId> => {
  try {
    const raw = window.localStorage.getItem(collapsedKey(projectId));
    const parsed: unknown = raw === null ? [] : JSON.parse(raw);
    return new Set(
      Array.isArray(parsed)
        ? parsed.filter((value): value is SectionId => typeof value === 'string')
        : [],
    );
  } catch {
    return new Set();
  }
};

const writeCollapsed = (projectId: string, collapsed: ReadonlySet<SectionId>): void => {
  try {
    window.localStorage.setItem(collapsedKey(projectId), JSON.stringify([...collapsed]));
  } catch {
    // хранилище недоступно — состояние остаётся только в памяти вкладки
  }
};

export const DocumentSections: FC<IDocumentSectionsProps> = ({
  projectId,
  documents,
  revisionsOf,
  selectedId = null,
  onSelect,
  groups: providedGroups,
  onToggleCalc,
  togglingId = null,
  activityByDocument,
  summaryByDocument,
  sourceSheets,
}) => {
  const computedGroups = useMemo(() => groupDocuments(documents), [documents]);
  const groups = providedGroups ?? computedGroups;
  const [collapsed, setCollapsed] = useState<ReadonlySet<SectionId>>(() =>
    readCollapsed(projectId),
  );

  const toggle = (id: SectionId): void => {
    const next = new Set(collapsed);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setCollapsed(next);
    writeCollapsed(projectId, next);
  };

  return (
    <>
      {groups.map((group) => {
        const open = !collapsed.has(group.id);
        const bodyId = `document-section-${group.id}`;
        const progress = sectionWorkProgress(
          group.entries.map((entry) => entry.document.id),
          summaryByDocument,
        );
        let sectionRunning = false;
        let sectionQueued = false;
        for (const entry of group.entries) {
          const info = revisionsOf(entry.document.id);
          const merged = mergeDocumentActivity(
            activityByDocument?.get(entry.document.id) ?? null,
            info?.items.at(-1) ?? null,
          );
          if (!merged) continue;
          if (merged.running > 0) sectionRunning = true;
          else if (merged.queued > 0) sectionQueued = true;
        }

        return (
          <section
            key={group.id}
            aria-label={group.title}
            className="border-b border-border last:border-b-0"
          >
            <h3 className="m-0">
              <button
                type="button"
                aria-expanded={open}
                aria-controls={bodyId}
                onClick={() => toggle(group.id)}
                className="flex min-h-[44px] w-full cursor-pointer items-center gap-[var(--s-4)] py-[var(--s-3)] text-left text-sm font-medium [-webkit-tap-highlight-color:transparent] [touch-action:manipulation]"
              >
                <IconChevronRight className={cx('flex-none text-muted', open && 'rotate-90')} />
                <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{group.title}</span>
                {(sectionRunning || sectionQueued) && (
                  <span
                    aria-hidden="true"
                    data-testid={`section-process-${group.id}`}
                    data-state={sectionRunning ? 'running' : 'queued'}
                    className={cx(
                      'inline-flex flex-none items-center justify-center',
                      sectionRunning ? 'text-accent' : 'text-muted',
                    )}
                  >
                    {sectionRunning ? (
                      <svg
                        viewBox="0 0 16 16"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth={2}
                        strokeLinecap="round"
                        className="size-3.5 motion-safe:animate-spin"
                      >
                        <circle cx="8" cy="8" r="5.5" className="opacity-25" />
                        <path d="M8 2.5a5.5 5.5 0 0 1 5.5 5.5" />
                      </svg>
                    ) : (
                      <svg
                        viewBox="0 0 16 16"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth={1.8}
                        strokeLinecap="round"
                        strokeDasharray="3 3"
                        className="size-3 motion-safe:animate-[spin_3.2s_linear_infinite]"
                      >
                        <circle cx="8" cy="8" r="5.5" />
                      </svg>
                    )}
                  </span>
                )}
                {progress ? (
                  <span
                    data-testid={`section-progress-${group.id}`}
                    data-tone={progress.tone}
                    title={progress.title}
                    className={cx(
                      'mono flex-none rounded-full border px-[var(--s-3)] py-[1px] text-xs leading-tight font-semibold',
                      PROGRESS_TONES[progress.tone],
                    )}
                  >
                    {progress.label}
                  </span>
                ) : (
                  <span className="mono flex-none text-xs font-normal text-muted">
                    {group.entries.length}
                  </span>
                )}
              </button>
            </h3>

            {open && (
              <div id={bodyId} className="flex flex-col gap-px pb-[var(--s-3)]">
                {group.entries.map(({ document, packages }) => {
                  const info = revisionsOf(document.id);
                  return (
                    <DocumentRow
                      key={document.id}
                      projectId={projectId}
                      document={document}
                      revisions={info?.items ?? null}
                      total={info?.total ?? 0}
                      packageCount={packages.length}
                      selected={document.id === selectedId}
                      onSelect={onSelect}
                      onToggleCalc={onToggleCalc}
                      toggling={togglingId === document.id}
                      activity={activityByDocument?.get(document.id) ?? null}
                      cadSummary={summaryByDocument?.get(document.id) ?? null}
                      sourceSheets={sourceSheets}
                    />
                  );
                })}
              </div>
            )}
          </section>
        );
      })}
    </>
  );
};
