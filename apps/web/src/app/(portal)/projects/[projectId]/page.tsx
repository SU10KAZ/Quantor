'use client';

import type { DocumentRevisionRead } from '@quantor/api-client';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Suspense, use, useMemo, useRef, useState, ViewTransition } from 'react';

import { CadQueuePopover } from '@/components/projects/CadQueuePopover';
import { DocumentPipelinePanel } from '@/components/projects/DocumentPipelinePanel';
import { DocumentSections } from '@/components/projects/DocumentSections';
import { ProjectBaseStatus } from '@/components/projects/ProjectBaseStatus';
import { ProjectSteps } from '@/components/projects/ProjectSteps';
import { ProjectVolumes } from '@/components/projects/ProjectVolumes';
import { UploadFilesDialog } from '@/components/projects/UploadFilesDialog';
import { TopBar } from '@/components/shell/TopBar';
import {
  Button,
  ButtonLink,
  EmptyState,
  ErrorState,
  SegmentedControl,
  Skeleton,
  StatusBadge,
  cx,
} from '@/components/ui';
import { CAD_FEATURE } from '@/lib/cad/access';
import { cadActivityByDocument } from '@/lib/cad/document-activity';
import { cadSummaryByDocument } from '@/lib/cad/document-progress';
import { useCadQueue, useCadSummary } from '@/lib/cad/queue-queries';
import { useCadProjectRemarks } from '@/lib/cad/remark-thread-queries';
import { splitDocumentGroups, type DocumentScope } from '@/lib/documentSections';
import { errorMessage, extractCode } from '@/lib/errors';
import { projectStatus } from '@/lib/format';
import {
  chooseOpenTarget,
  documentOpenState,
  noTargetReason,
  openTargets,
  type OpenState,
} from '@/lib/openability';
import {
  useFeatures,
  useProject,
  useProjectDocuments,
  useProjectRevisions,
  useUpdateDocumentCalc,
} from '@/lib/queries';
import { useHasPermission } from '@/lib/session';
import { sourceSheetsByRevision, useTenderSourceSheets } from '@/lib/tender/sources';

/**
 * Карточка проекта.
 *
 * Отвечает на три вопроса: что загружено, что с этим происходит и что уже можно открыть.
 * Открываемость считается по каждому документу отдельно (`lib/openability`), а не по
 * первому попавшемуся PDF: проект с двумя чертежами не должен терять готовый из-за
 * порядка выдачи.
 */

interface IPageProps {
  params: Promise<{ projectId: string }>;
}

const workspaceHref = (projectId: string, revisionId: string): string =>
  `/projects/${projectId}/workspace?revision=${revisionId}`;

const ProjectPage = ({ params }: IPageProps) => {
  const { projectId } = use(params);
  const [uploading, setUploading] = useState(false);
  const [scope, setScope] = useState<DocumentScope>('calc');
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const panelRef = useRef<HTMLDivElement>(null);

  const project = useProject(projectId);
  const documents = useProjectDocuments(projectId);
  const features = useFeatures();
  const canEdit = useHasPermission('project.update');
  const updateCalc = useUpdateDocumentCalc(projectId);

  const items = useMemo(() => documents.data?.items ?? [], [documents.data]);
  const revisions = useProjectRevisions(
    projectId,
    items.map((document) => document.id),
  );
  const revisionsOf = (documentId: string): readonly DocumentRevisionRead[] =>
    revisions.byDocument.get(documentId)?.items ?? [];

  const grouped = useMemo(() => splitDocumentGroups(items), [items]);
  const activeGroups = scope === 'calc' ? grouped.calc : grouped.other;
  const visibleItems = useMemo(
    () => activeGroups.flatMap((group) => group.entries.map((entry) => entry.document)),
    [activeGroups],
  );

  // Верхняя кнопка ведёт в самый свежий открываемый документ расчёта (а при их отсутствии —
  // в любой открываемый документ проекта). Выбор не зависит от порядка выдачи.
  const calcTargets = openTargets(
    items.filter((document) => document.include_in_calc),
    revisionsOf,
  );
  const target = chooseOpenTarget(
    calcTargets.length > 0 ? calcTargets : openTargets(items, revisionsOf),
  );
  const states = items
    .map((document) => documentOpenState(document, revisionsOf(document.id)))
    .filter((state): state is OpenState => state !== null);

  const status = projectStatus(project.data?.last_job);
  const cadOn = features[CAD_FEATURE] === true;
  const cadQueue = useCadQueue(projectId, cadOn);
  const cadSummary = useCadSummary(projectId, cadOn);
  const remarkCounts = useCadProjectRemarks(projectId, cadOn).data?.counts;
  const activityByDocument = useMemo(
    () => cadActivityByDocument(cadQueue.data?.items),
    [cadQueue.data?.items],
  );
  const summaryByDocument = useMemo(() => cadSummaryByDocument(cadSummary.data), [cadSummary.data]);
  // Листы-источники расчётов - одним запросом на проект.
  const sourceList = useTenderSourceSheets(projectId, null);
  const sourceSheets = useMemo(
    () => sourceSheetsByRevision(sourceList.data?.sheets ?? []),
    [sourceList.data],
  );

  // Выбранный документ живёт в адресе (`?doc=`); без него или с чужим id - документ из
  // текущей вкладки («Для расчёта» / «Прочие»), а за неимением - любой в проекте.
  const requested = searchParams.get('doc');
  const selected =
    items.find((document) => document.id === requested) ??
    visibleItems.find((document) => document.id === target?.document.id) ??
    visibleItems[0] ??
    items.find((document) => document.id === target?.document.id) ??
    items[0] ??
    null;

  const handleToggleCalc = (documentId: string, includeInCalc: boolean): void => {
    updateCalc.mutate({ documentId, includeInCalc });
  };

  const togglingId = updateCalc.isPending ? (updateCalc.variables?.documentId ?? null) : null;

  const selectDocument = (documentId: string): void => {
    const params = new URLSearchParams(searchParams.toString());
    params.set('doc', documentId);
    router.replace(`${pathname}?${params.toString()}`, { scroll: false });

    // Узкий экран: панель под списком. Широкий: рядом, но под объёмами - они могли её вытеснить.
    const top = panelRef.current?.getBoundingClientRect().top ?? 0;
    const wide = window.matchMedia('(min-width: 1024px)').matches;
    if (!wide || top > window.innerHeight * 0.75) {
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      requestAnimationFrame(() =>
        panelRef.current?.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' }),
      );
    }
  };

  return (
    <>
      <TopBar
        crumbs={[{ label: 'Проекты', href: '/projects' }, { label: project.data?.name ?? '…' }]}
        status={status ? <StatusBadge tone={status.tone}>{status.label}</StatusBadge> : null}
        utility={cadOn ? <CadQueuePopover projectId={projectId} /> : null}
        actions={
          <>
            <Button onClick={() => setUploading(true)}>Загрузить файл</Button>
            {target ? (
              <ButtonLink href={workspaceHref(projectId, target.revision.id)} variant="primary">
                Открыть рабочую область
              </ButtonLink>
            ) : (
              <Button variant="primary" disabled title={noTargetReason(states)}>
                Открыть рабочую область
              </Button>
            )}
          </>
        }
      />

      {/* Разделы проекта - шагами по порядку, а не рядом кнопок в шапке. */}
      <ProjectSteps
        projectId={projectId}
        current={['documents']}
        openRemarks={remarkCounts ? remarkCounts.open + remarkCounts.fixed : 0}
      />

      <main className="min-w-0 flex-1 px-[var(--s-5)] py-[var(--s-6)] md:px-[var(--s-7)] md:py-[var(--s-7)] lg:min-h-0 lg:overflow-hidden">
        {/* Страница в высоту экрана от lg, каждая колонка листается сама.
            Две колонки от lg: слева документы, справа обработка на всю оставшуюся ширину
            (очередь CAD и список листов без масштаба перенесены в верхнюю панель). */}
        <div className="mx-auto grid w-full max-w-[1760px] items-start gap-[var(--s-6)] lg:h-full lg:grid-cols-[minmax(320px,1fr)_minmax(0,2fr)] lg:grid-rows-[minmax(0,1fr)] xl:grid-cols-[minmax(320px,1fr)_minmax(0,2.6fr)]">
          <section className="overflow-hidden rounded-[var(--radius-md)] border border-border-strong bg-surface lg:col-start-1 lg:row-start-1 lg:flex lg:h-full lg:max-h-full lg:flex-col">
            <header className="flex shrink-0 flex-wrap items-center justify-between gap-[var(--s-4)] border-b border-border px-[var(--s-6)] py-[var(--s-3)]">
              <h2 className="flex min-h-[var(--h-ctl)] items-center gap-[var(--s-5)] text-sm font-medium max-md:min-h-[44px]">
                Документы
                {documents.data && (
                  <span className="mono text-xs font-normal text-muted">
                    {documents.data.total}
                  </span>
                )}
              </h2>
              {items.length > 0 && (
                <SegmentedControl<DocumentScope>
                  label="Категория документов"
                  compact
                  value={scope}
                  onChange={setScope}
                  className="gap-[var(--s-2)] border border-border bg-surface-muted/65 p-[3px]"
                  options={[
                    {
                      value: 'calc',
                      label: (
                        <span className="inline-flex items-center gap-[var(--s-3)]">
                          <span>Для расчёта</span>
                          <span
                            className={cx(
                              'mono rounded-full px-[6px] py-[1px] text-micro leading-none font-semibold',
                              scope === 'calc'
                                ? 'bg-accent/20 text-accent'
                                : 'bg-surface text-muted',
                            )}
                          >
                            {grouped.calcCount}
                          </span>
                        </span>
                      ),
                    },
                    {
                      value: 'other',
                      label: (
                        <span className="inline-flex items-center gap-[var(--s-3)]">
                          <span>Прочие</span>
                          <span
                            className={cx(
                              'mono rounded-full px-[6px] py-[1px] text-micro leading-none font-semibold',
                              scope === 'other'
                                ? 'bg-accent/20 text-accent'
                                : 'bg-surface text-muted',
                            )}
                          >
                            {grouped.otherCount}
                          </span>
                        </span>
                      ),
                    },
                  ]}
                />
              )}
            </header>

            <div className="px-[var(--s-6)] lg:min-h-0 lg:overflow-y-auto lg:overscroll-contain">
              {updateCalc.isError && (
                <p
                  role="alert"
                  className="mt-[var(--s-4)] rounded-[var(--radius-sm)] border border-danger/30 bg-danger/10 px-[var(--s-4)] py-[var(--s-3)] text-xs text-danger"
                >
                  Не удалось изменить состав расчёта: {errorMessage(extractCode(updateCalc.error))}
                </p>
              )}

              {documents.isPending && <Skeleton className="my-[var(--s-6)] h-[64px] w-full" />}

              {documents.isError && (
                <div className="py-[var(--s-6)]">
                  <ErrorState
                    title="Не удалось загрузить документы"
                    onRetry={() => void documents.refetch()}
                  />
                </div>
              )}

              {documents.data?.items.length === 0 && (
                <div className="py-[var(--s-6)]">
                  <EmptyState
                    compact
                    title="Документов пока нет"
                    description="Загрузите PDF или распознанный пакет — они появятся здесь."
                    action={<Button onClick={() => setUploading(true)}>Загрузить файл</Button>}
                  />
                </div>
              )}

              {items.length > 0 && activeGroups.length === 0 && (
                <div className="py-[var(--s-6)]">
                  {scope === 'calc' ? (
                    <EmptyState
                      compact
                      title="Документов для расчёта нет"
                      description="Остальные загруженные файлы находятся на вкладке «Прочие»."
                      action={
                        grouped.otherCount > 0 ? (
                          <Button onClick={() => setScope('other')}>
                            Показать «Прочие» ({grouped.otherCount})
                          </Button>
                        ) : undefined
                      }
                    />
                  ) : (
                    <EmptyState
                      compact
                      title="Прочих документов нет"
                      description="Все документы проекта включены в расчёт."
                      action={
                        grouped.calcCount > 0 ? (
                          <Button onClick={() => setScope('calc')}>
                            Перейти «Для расчёта» ({grouped.calcCount})
                          </Button>
                        ) : undefined
                      }
                    />
                  )}
                </div>
              )}

              {activeGroups.length > 0 && (
                <DocumentSections
                  key={projectId}
                  projectId={projectId}
                  documents={items}
                  groups={activeGroups}
                  revisionsOf={(documentId) => revisions.byDocument.get(documentId)}
                  selectedId={selected?.id ?? null}
                  onSelect={selectDocument}
                  onToggleCalc={canEdit ? handleToggleCalc : undefined}
                  togglingId={togglingId}
                  activityByDocument={activityByDocument}
                  summaryByDocument={scope === 'calc' ? summaryByDocument : undefined}
                  sourceSheets={sourceSheets}
                />
              )}
            </div>
          </section>

          <div className="min-w-0 lg:col-start-2 lg:row-start-1 lg:flex lg:h-full lg:min-h-0 lg:flex-col lg:overflow-y-auto lg:overscroll-contain">
            {cadOn && (
              <div className="mb-[var(--s-5)] shrink-0">
                <ProjectVolumes projectId={projectId} />
              </div>
            )}
            {/* Обработке остаётся высота под объёмами, но не меньше рабочей: дальше листается колонка. */}
            <div
              ref={panelRef}
              className="scroll-mt-[var(--s-6)] lg:flex lg:min-h-[420px] lg:flex-1 lg:shrink-0 lg:flex-col lg:[&>section]:min-h-0 lg:[&>section]:flex-1"
            >
              <ProjectBaseStatus projectId={projectId} />
              {selected ? (
                <DocumentPipelinePanel
                  key={selected.id}
                  projectId={projectId}
                  document={selected}
                  revisions={revisions.byDocument.get(selected.id)?.items ?? null}
                  cadEnabled={cadOn}
                  importJob={project.data?.last_job ?? null}
                  onToggleCalc={canEdit ? handleToggleCalc : undefined}
                  toggling={togglingId === selected.id}
                />
              ) : (
                <section className="overflow-hidden rounded-[var(--radius-md)] border border-border-strong bg-surface">
                  <header className="flex shrink-0 flex-wrap items-center gap-[var(--s-4)] border-b border-border px-[var(--s-6)] py-[var(--s-3)]">
                    <h2 className="flex min-h-[var(--h-ctl)] items-center text-sm font-medium max-md:min-h-[44px]">
                      Обработка
                    </h2>
                  </header>
                  <div className="px-[var(--s-6)] py-[var(--s-5)]">
                    {documents.isPending ? (
                      <Skeleton className="h-[96px] w-full" />
                    ) : (
                      <p className="text-sm text-muted">
                        Выберите документ, чтобы увидеть обработку.
                      </p>
                    )}
                  </div>
                </section>
              )}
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
