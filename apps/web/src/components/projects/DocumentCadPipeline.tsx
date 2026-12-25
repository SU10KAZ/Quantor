'use client';

import type { CadMonolithSheetRead, CadPipelineSheetRead } from '@quantor/api-client';
import { useCallback, useMemo, useState, type FC } from 'react';

import { MonolithLaunch } from '@/components/cad/MonolithLaunch';
import { Button, Dialog, DialogActions, EmptyState, ErrorState, Skeleton } from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import { useCadMonolithSheets } from '@/lib/cad/monolith-queries';
import { useMonolithVolumes } from '@/lib/cad/monolith-volumes';
import { sheetRows } from '@/lib/cad/pipeline-actions';
import { isSheetStale, sheetSummary, type PipelineTone } from '@/lib/cad/pipeline';
import { isPipelineSelectable, isStaleRecomputable } from '@/lib/cad/pipeline-batch';
import { useCadPipeline } from '@/lib/cad/pipeline-queries';
import { matchesSheetQuery } from '@/lib/cad/pipeline-search';
import { sheetPosition } from '@/lib/cad/workspace-url';
import { useSheets } from '@/lib/queries';

import {
  CadBulkLaunchBar,
  type CadSheetFilter,
  type IBulkLaunchFailureView,
} from './CadBulkLaunchBar';
import { CadMonolithStagesBar } from './CadMonolithStagesBar';
import { CadPipelineSheetRow } from './CadPipelineSheetRow';
import { useBulkPipelineRun } from './useBulkPipelineRun';

const monolithSummaryTone = (status: string): PipelineTone => {
  switch (status) {
    case 'approved':
    case 'ready':
      return 'success';
    case 'needs_review':
      return 'warning';
    case 'failed':
      return 'danger';
    case 'pending':
      return 'accent';
    default:
      return 'neutral';
  }
};

const isProcessed = (
  sheet: CadPipelineSheetRead,
  monolith: CadMonolithSheetRead | undefined,
): boolean => sheet.convert !== null || (monolith !== undefined && monolith.has_masks);

const syntheticPipelineSheet = (monolith: CadMonolithSheetRead): CadPipelineSheetRead => ({
  page_index: monolith.page_index - 1,
  page_label: String(monolith.page_index),
  title: monolith.title,
  is_plan: true,
  calibrated: true,
  scale_source: 'auto',
  views: [],
  convert: null,
  update: null,
  stale: [],
  floor_title: null,
  // Состояние такого листа берётся по статусу маски монолита, а не по этапам CAD.
  state: 'idle',
});

/**
 * Конвейер CAD по листам одной ревизии (планы и листы с работой, по порядку страниц);
 * опрашивается, пока что-то идёт. Над списком - массовый запуск конвейера по шагам, которые не отработаны.
 */
export const DocumentCadPipeline: FC<{
  readonly projectId: string;
  readonly revisionId: string;
}> = ({ projectId, revisionId }) => {
  const pipeline = useCadPipeline(projectId, revisionId, true);
  const monolithQuery = useCadMonolithSheets(projectId, revisionId, true);
  const volumes = useMonolithVolumes(projectId);
  const sheets = useSheets(revisionId);
  const known = useMemo(() => sheets.data?.items ?? [], [sheets.data]);
  const [selected, setSelected] = useState<ReadonlySet<number>>(() => new Set());
  const [query, setQuery] = useState('');
  const [staleOnly, setStaleOnly] = useState(false);
  const [filter, setFilter] = useState<CadSheetFilter>('all');
  const [confirmingStale, setConfirmingStale] = useState(false);

  const monolithByPageIndex = useMemo(() => {
    const map = new Map<number, CadMonolithSheetRead>();
    for (const item of monolithQuery.data?.sheets ?? []) {
      map.set(item.page_index - 1, item);
    }
    return map;
  }, [monolithQuery.data]);

  const ordered = useMemo(() => {
    const base = pipeline.data?.sheets ?? [];
    const existingPages = new Set(base.map((sheet) => sheet.page_index));
    const extras: CadPipelineSheetRead[] = [];
    for (const item of monolithQuery.data?.sheets ?? []) {
      const pageIndex = item.page_index - 1;
      if (!existingPages.has(pageIndex)) {
        existingPages.add(pageIndex);
        extras.push(syntheticPipelineSheet(item));
      }
    }
    return [...base, ...extras].sort((a, b) => a.page_index - b.page_index);
  }, [pipeline.data, monolithQuery.data]);
  const positionOf = useCallback(
    (pageIndex: number) => sheetPosition(known, pageIndex) ?? pageIndex + 1,
    [known],
  );
  const bulk = useBulkPipelineRun(
    projectId,
    revisionId,
    ordered,
    pipeline.dataUpdatedAt,
    positionOf,
  );
  // Выбираемы листы, где можно запустить преобразование или есть следующий машинный шаг.
  // Листы, уже отработанные контуром монолита КР (есть маска без ошибки), массового CAD не требуют.
  const launchable = useMemo(
    () =>
      ordered
        .filter((sheet) => {
          const monolith = monolithByPageIndex.get(sheet.page_index);
          if (sheet.convert === null && monolith?.has_masks && monolith.mask_status !== 'failed') {
            return false;
          }
          return isPipelineSelectable(
            sheet,
            sheetRows(projectId, revisionId, positionOf(sheet.page_index), sheet),
          );
        })
        .map((sheet) => sheet.page_index),
    [ordered, monolithByPageIndex, projectId, revisionId, positionOf],
  );
  const launchableSet = useMemo(() => new Set(launchable), [launchable]);
  const summaryTones = useMemo(
    () =>
      new Map(
        ordered.map((sheet) => {
          const monolith = monolithByPageIndex.get(sheet.page_index);
          const tone = monolith
            ? monolithSummaryTone(monolith.mask_status)
            : sheetSummary(sheet).tone;
          return [sheet.page_index, tone] as const;
        }),
      ),
    [ordered, monolithByPageIndex],
  );
  const doneCount = useMemo(
    () => ordered.filter((sheet) => summaryTones.get(sheet.page_index) === 'success').length,
    [ordered, summaryTones],
  );
  const failedCount = useMemo(
    () => ordered.filter((sheet) => summaryTones.get(sheet.page_index) === 'danger').length,
    [ordered, summaryTones],
  );
  const runningCount = useMemo(
    () => ordered.filter((sheet) => summaryTones.get(sheet.page_index) === 'accent').length,
    [ordered, summaryTones],
  );
  const visible = useMemo(
    () =>
      ordered.filter((sheet) => {
        if (!matchesSheetQuery(sheet, query)) return false;
        if (staleOnly && !isSheetStale(sheet)) return false;
        if (filter === 'launchable') return launchableSet.has(sheet.page_index);
        if (filter === 'done') return summaryTones.get(sheet.page_index) === 'success';
        if (filter === 'failed') return summaryTones.get(sheet.page_index) === 'danger';
        return true;
      }),
    [ordered, query, staleOnly, filter, launchableSet, summaryTones],
  );
  // Устаревшие по версии листы из показанных, которые можно пересчитать сейчас.
  const staleRecomputable = useMemo(
    () =>
      visible
        .filter((sheet) =>
          isStaleRecomputable(
            sheet,
            sheetRows(projectId, revisionId, positionOf(sheet.page_index), sheet),
          ),
        )
        .map((sheet) => sheet.page_index),
    [visible, projectId, revisionId, positionOf],
  );
  // Выбор переживает обновления конвейера, но лист, ставший недоступным, из него выпадает.
  const effective = useMemo(
    () => launchable.filter((pageIndex) => selected.has(pageIndex)),
    [launchable, selected],
  );

  if (pipeline.isPending) return <Skeleton className="h-[96px] w-full" />;

  if (pipeline.isError) {
    return (
      <ErrorState
        title="Не удалось получить состояние CAD"
        onRetry={() => void pipeline.refetch()}
      />
    );
  }

  // У тома КР запуск масок — первое действие; у остальных документов — после массового CAD.
  const isKr =
    (monolithQuery.data?.total_sheets ?? 0) > 0 ||
    Boolean(monolithQuery.data?.latest_job) ||
    !!volumes.data?.some((item) => item.revision_id === revisionId && item.suggested);
  const monolithControls = (
    <MonolithLaunch
      projectId={projectId}
      revisionId={revisionId}
      title="Маски КР"
      className="rounded-[var(--radius-sm)] border border-border bg-surface-muted/25 px-[var(--s-3)] py-[var(--s-2)]"
    />
  );
  const monolithStagesBar =
    !monolithQuery.isError && monolithQuery.data ? (
      <CadMonolithStagesBar
        projectId={projectId}
        revisionId={revisionId}
        data={monolithQuery.data}
      />
    ) : null;

  if (ordered.length === 0) {
    return (
      <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
        {monolithControls}
        {monolithStagesBar}
        <EmptyState
          compact
          title="Листов для CAD нет"
          description="В документе не найдено листов со словом „План“ в названии и листов с работой CAD"
        />
      </div>
    );
  }

  const plans = ordered.filter((sheet) => sheet.is_plan);
  const labelOf = (pageIndex: number): string => {
    const sheet = ordered.find((row) => row.page_index === pageIndex);
    return `Лист ${sheet?.page_label ?? pageIndex + 1}`;
  };
  const failures: IBulkLaunchFailureView[] = bulk.failures.map((failure) => ({
    ...failure,
    label: labelOf(failure.pageIndex),
  }));

  const toggleOne = (pageIndex: number, checked: boolean) =>
    setSelected((previous) => {
      const next = new Set(previous);
      if (checked) next.add(pageIndex);
      else next.delete(pageIndex);
      return next;
    });

  // «Выбрать все» при поиске - только найденные листы.
  const toggleAll = (checked: boolean) =>
    setSelected(
      new Set(checked ? visible.map((s) => s.page_index).filter((i) => launchableSet.has(i)) : []),
    );

  const launch = () => {
    bulk.start(effective);
    setSelected(new Set());
  };

  const recomputeStale = () => {
    setConfirmingStale(false);
    bulk.start(staleRecomputable, 'stale');
    setSelected(new Set());
  };

  const emptyFilterText = (): string => {
    if (query.trim() !== '') return `Листов по запросу «${query.trim()}» нет`;
    if (staleOnly) return 'Устаревших листов нет';
    if (filter === 'launchable') return 'Листов, требующих запуска, нет';
    if (filter === 'done') return 'Готовых листов пока нет';
    if (filter === 'failed') return 'Листов с ошибками нет';
    return 'Листов нет';
  };

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
      {isKr && monolithControls}
      <CadBulkLaunchBar
        plansCount={plans.length}
        withoutCadCount={
          plans.filter((sheet) => !isProcessed(sheet, monolithByPageIndex.get(sheet.page_index)))
            .length
        }
        launchableCount={launchable.length}
        selectedCount={effective.length}
        running={bulk.running}
        total={bulk.total}
        finished={bulk.finished}
        failures={failures}
        staleCount={ordered.filter(isSheetStale).length}
        staleRecomputableCount={staleRecomputable.length}
        staleOnly={staleOnly}
        onStaleOnlyChange={setStaleOnly}
        onRecomputeStale={() => setConfirmingStale(true)}
        onToggleAll={toggleAll}
        onLaunch={launch}
        onStop={bulk.stop}
        totalSheetsCount={ordered.length}
        doneCount={doneCount}
        failedCount={failedCount}
        runningCount={runningCount}
        filter={filter}
        onFilterChange={setFilter}
      />
      {!isKr && monolithControls}
      {monolithStagesBar}
      <ClearableInput
        type="search"
        label="Поиск по листам"
        placeholder="Поиск: номер, этаж, наименование"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onClear={() => setQuery('')}
        wrapperClassName="w-full"
      />
      {visible.length === 0 && <p className="text-xs text-muted">{emptyFilterText()}</p>}
      <ul className="m-0 list-none p-0" aria-label="Листы CAD">
        {visible.map((sheet) => (
          <CadPipelineSheetRow
            key={sheet.page_index}
            projectId={projectId}
            revisionId={revisionId}
            sheet={sheet}
            monolith={monolithByPageIndex.get(sheet.page_index) ?? null}
            position={positionOf(sheet.page_index)}
            selected={selected.has(sheet.page_index) && launchableSet.has(sheet.page_index)}
            selectable={launchableSet.has(sheet.page_index) && !bulk.running}
            onSelectedChange={(checked) => toggleOne(sheet.page_index, checked)}
          />
        ))}
      </ul>
      <Dialog
        open={confirmingStale}
        onClose={() => setConfirmingStale(false)}
        title="Пересчитать устаревшие листы?"
        footer={
          <DialogActions>
            <Button onClick={() => setConfirmingStale(false)}>Отмена</Button>
            <Button variant="primary" onClick={recomputeStale}>
              {`Пересчитать (${staleRecomputable.length})`}
            </Button>
          </DialogActions>
        }
      >
        <p className="text-sm">
          Этапы, выполненные прежней версией, будут пересчитаны текущей. Устаревшее преобразование
          запускается заново: конструкции пересчитаются сами, зоны листа сохранятся, а одобрение
          вида и трассы потребуется сделать заново. Устаревшие конструкции пересчитываются по
          готовому DXF, авто-зоны размечаются заново. Трассы не пересчитываются.
        </p>
      </Dialog>
    </div>
  );
};
