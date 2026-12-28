'use client';

import type { CadMonolithSheetRead, CadPipelineSheetRead } from '@quantor/api-client';
import { useCallback, useMemo, useState, type FC } from 'react';

import { Button, Dialog, DialogActions, EmptyState, ErrorState, Skeleton } from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import { isMonolithJobActive, useCadMonolithSheets } from '@/lib/cad/monolith-queries';
import { useMonolithVolumes } from '@/lib/cad/monolith-volumes';
import { sheetRows } from '@/lib/cad/pipeline-actions';
import { isSheetStale } from '@/lib/cad/pipeline';
import { isPipelineSelectable, isStaleRecomputable } from '@/lib/cad/pipeline-batch';
import { useCadPipeline } from '@/lib/cad/pipeline-queries';
import { matchesSheetQuery } from '@/lib/cad/pipeline-search';
import { mergedSheetState, type SheetState } from '@/lib/cad/sheet-state';
import { sheetPosition } from '@/lib/cad/workspace-url';
import type { SectionId } from '@/lib/documentSections';
import { useSheets } from '@/lib/queries';

import type { IBulkLaunchFailureView } from './CadBulkLaunchBar';
import { CadPipelineSheetRow } from './CadPipelineSheetRow';
import { CadSheetsOverview, type CadSheetFilter } from './CadSheetsOverview';
import { cadLaunchWay, DocumentCadLaunch, type CadLaunchWay } from './DocumentCadLaunch';
import { useBulkPipelineRun } from './useBulkPipelineRun';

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
  // Этапов CAD у такого листа нет: состояние решает строка КР (`mergedSheetState`).
  state: 'idle',
});

/**
 * Конвейер CAD по листам одной ревизии (планы и листы с работой, по порядку страниц);
 * опрашивается, пока что-то идёт. Над списком - построение CAD, способ - по разделу документа.
 */
export const DocumentCadPipeline: FC<{
  readonly projectId: string;
  readonly revisionId: string;
  /** Раздел документа: способ построения и пометка у листов; `null` - не определился. */
  readonly section?: SectionId | null;
}> = ({ projectId, revisionId, section = null }) => {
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
  const [chosenWay, setChosenWay] = useState<CadLaunchWay | null>(null);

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
  const volumeRunning = isMonolithJobActive(monolithQuery.data?.latest_job?.status);
  const states = useMemo(
    () =>
      new Map(
        ordered.map((sheet) => [
          sheet.page_index,
          mergedSheetState(
            sheet.state,
            monolithByPageIndex.get(sheet.page_index) ?? null,
            volumeRunning,
          ),
        ]),
      ),
    [ordered, monolithByPageIndex, volumeRunning],
  );
  const countOf = (state: SheetState): number =>
    ordered.filter((sheet) => states.get(sheet.page_index) === state).length;
  const visible = useMemo(
    () =>
      ordered.filter((sheet) => {
        if (!matchesSheetQuery(sheet, query)) return false;
        if (staleOnly && !isSheetStale(sheet)) return false;
        if (filter === 'launchable') return launchableSet.has(sheet.page_index);
        if (filter === 'done') return states.get(sheet.page_index) === 'done';
        if (filter === 'failed') return states.get(sheet.page_index) === 'failed';
        return true;
      }),
    [ordered, query, staleOnly, filter, launchableSet, states],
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
        title="Не удалось получить состояние листов"
        onRetry={() => void pipeline.refetch()}
      />
    );
  }

  const isKr =
    (monolithQuery.data?.total_sheets ?? 0) > 0 ||
    Boolean(monolithQuery.data?.latest_job) ||
    !!volumes.data?.some((item) => item.revision_id === revisionId && item.suggested);
  const way = cadLaunchWay(section, isKr) ?? chosenWay;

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

  const staleCount = ordered.filter(isSheetStale).length;
  const launchBlock = (
    <DocumentCadLaunch
      projectId={projectId}
      revisionId={revisionId}
      way={way}
      pending={monolithQuery.isPending || volumes.isPending}
      onChoose={setChosenWay}
      volume={monolithQuery.isError ? null : (monolithQuery.data ?? null)}
      sheets={{
        launchableCount: launchable.length,
        selectedCount: effective.length,
        running: bulk.running,
        total: bulk.total,
        finished: bulk.finished,
        failures,
        staleCount,
        staleRecomputableCount: staleRecomputable.length,
        staleOnly,
        onStaleOnlyChange: setStaleOnly,
        onRecomputeStale: () => setConfirmingStale(true),
        onToggleAll: toggleAll,
        onLaunch: launch,
        onStop: bulk.stop,
      }}
    />
  );

  if (ordered.length === 0) {
    return (
      <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
        {launchBlock}
        <EmptyState
          compact
          title="Листов для расчёта нет"
          description="В документе не найдено листов со словом „План“ в названии и уже посчитанных листов"
        />
      </div>
    );
  }

  const emptyFilterText = (): string => {
    if (query.trim() !== '') return `Листов по запросу «${query.trim()}» нет`;
    if (staleOnly) return 'Старых расчётов нет';
    if (filter === 'launchable') return 'Листов, требующих запуска, нет';
    if (filter === 'done') return 'Принятых листов пока нет';
    if (filter === 'failed') return 'Листов с ошибками нет';
    return 'Листов нет';
  };

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
      {launchBlock}
      <CadSheetsOverview
        plansCount={plans.length}
        withoutCadCount={
          plans.filter((sheet) => !isProcessed(sheet, monolithByPageIndex.get(sheet.page_index)))
            .length
        }
        launchableCount={launchable.length}
        staleCount={staleCount}
        running={bulk.running}
        totalSheetsCount={ordered.length}
        doneCount={countOf('done')}
        failedCount={countOf('failed')}
        runningCount={countOf('running')}
        filter={filter}
        onFilterChange={setFilter}
      />
      <ClearableInput
        type="search"
        label="Поиск по листам"
        placeholder="Поиск: номер, этаж, наименование"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onClear={() => setQuery('')}
        wrapperClassName="w-full max-lg:[&_input]:h-[44px]"
      />
      {visible.length === 0 && <p className="text-xs text-muted">{emptyFilterText()}</p>}
      <ul className="m-0 list-none p-0" aria-label="Листы документа">
        {visible.map((sheet) => (
          <CadPipelineSheetRow
            key={sheet.page_index}
            projectId={projectId}
            revisionId={revisionId}
            sheet={sheet}
            monolith={monolithByPageIndex.get(sheet.page_index) ?? null}
            volumeRunning={volumeRunning}
            section={section}
            position={positionOf(sheet.page_index)}
            selected={selected.has(sheet.page_index) && launchableSet.has(sheet.page_index)}
            // Пока способ не выбран, выбранные листы запустить нечем.
            selectable={way !== null && launchableSet.has(sheet.page_index) && !bulk.running}
            onSelectedChange={(checked) => toggleOne(sheet.page_index, checked)}
          />
        ))}
      </ul>
      <Dialog
        open={confirmingStale}
        onClose={() => setConfirmingStale(false)}
        title="Пересчитать старые расчёты?"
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
          Этапы, посчитанные по прежним правилам, будут пересчитаны. Если это контуры чертежа, лист
          считается заново: конструкции пересчитаются сами, зоны листа сохранятся, а приёмку вида и
          трассы потребуется сделать заново. Если это только конструкции, они пересчитываются по
          готовому DXF, автоматические зоны размечаются заново. Трассы не пересчитываются.
        </p>
      </Dialog>
    </div>
  );
};
