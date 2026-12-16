'use client';

import type { CadMonolithSheetRead, CadZoneMaskRef } from '@quantor/api-client';
import { useEffect, useMemo, useRef, useState } from 'react';

import { cadErrorText } from '@/lib/cad/errors';
import { maskRect, resolveMaskLink, sourceContour, type MaskLink } from '@/lib/cad/mask-review';
import {
  classifyMonolithLayer,
  DEFAULT_MONOLITH_VISIBLE_LAYERS,
  type IMonolithPaintData,
  monolithAxisLines,
  type MonolithLayerKey,
} from '@/lib/cad/monolith-painter';
import {
  useCadMonolithSheetMasks,
  useCadMonolithSheets,
  useCreateCadMonolithJob,
  useUpdateCadMonolithSheet,
} from '@/lib/cad/monolith-queries';

import type { IWorkspaceCadMonolith } from './types';

interface IUseWorkspaceCadMonolithInput {
  readonly projectId: string;
  readonly revisionId: string | null;
  /** 0-based индекс страницы открытого листа в просмотрщике; `null` — лист не выбран. */
  readonly pageIndex: number | null;
  /** Флаг `cad.export` включён и ревизия открыта. */
  readonly load: boolean;
  readonly onOpenPage: (target: number) => void;
  readonly onFit: (rect: ReturnType<typeof maskRect>) => void;
}

export interface IWorkspaceCadMonolithState {
  /** Данные для Canvas2D-рисовальщика поверх PDF; `null` — масок нет или показ выключен. */
  readonly paintData: IMonolithPaintData | null;
  readonly sourceSnap?: NonNullable<ReturnType<typeof sourceContour>>['snap'] & {
    readonly selected: CadZoneMaskRef;
  };
  /** Данные компактного блока управления в боковой панели CAD; `null` — у листа нет записи монолита. */
  readonly side: IWorkspaceCadMonolith | null;
  /** Карта листов монолита ревизии по 0-based индексу страницы (`item.page_index - 1 -> item`). */
  readonly sheetsByPageIndex: ReadonlyMap<number, CadMonolithSheetRead>;
}

/**
 * Полистовые маски монолита КР (`cad_monolith_sheets`) для текущего листа в рабочей области.
 *
 * Сопоставление страниц: в просмотрщике `sheet.page_index` 0-based, в `cad_monolith`
 * `page_index` 1-based (`sheet.page_index + 1`). Если по ревизии или текущему листу нет данных
 * монолита, возвращает `{ paintData: null, side: null }`.
 */
export const useWorkspaceCadMonolith = ({
  projectId,
  revisionId,
  pageIndex,
  load,
  onOpenPage,
  onFit,
}: IUseWorkspaceCadMonolithInput): IWorkspaceCadMonolithState => {
  const [visible, setVisible] = useState(true);
  const [focus, setFocus] = useState<{
    version: string;
    id: string;
    target?: MaskLink;
    sourceVersion?: string;
  }>({
    version: '',
    id: '',
  });
  const [layers, setLayers] = useState<Readonly<Record<MonolithLayerKey, boolean>>>(
    DEFAULT_MONOLITH_VISIBLE_LAYERS,
  );

  const sheetsQuery = useCadMonolithSheets(projectId, revisionId, load);
  const monolithPageIndex = pageIndex !== null ? pageIndex + 1 : null;
  const latestJob = sheetsQuery.data?.latest_job ?? null;
  const snapshotId =
    latestJob?.stage_mode === 'mask_snapshot' || latestJob?.stage_mode === 'auto_masks'
      ? (sheetsQuery.data?.published_job_id ?? latestJob.job_id)
      : undefined;
  const jobActive = latestJob?.status === 'queued' || latestJob?.status === 'running';

  const sheetsByPageIndex = useMemo<ReadonlyMap<number, CadMonolithSheetRead>>(() => {
    const map = new Map<number, CadMonolithSheetRead>();
    for (const item of sheetsQuery.data?.sheets ?? []) {
      map.set(item.page_index - 1, item);
    }
    return map;
  }, [sheetsQuery.data]);

  const currentSheet = useMemo(
    () => (pageIndex !== null ? (sheetsByPageIndex.get(pageIndex) ?? null) : null),
    [sheetsByPageIndex, pageIndex],
  );

  const hasOverlayData =
    currentSheet !== null &&
    (currentSheet.has_masks ||
      Boolean(currentSheet.has_axes) ||
      Boolean(currentSheet.has_plan_region));
  const shouldLoadMasks = load && revisionId !== null && hasOverlayData;

  const masksQuery = useCadMonolithSheetMasks(
    projectId,
    revisionId ?? '',
    shouldLoadMasks ? monolithPageIndex : null,
    shouldLoadMasks,
    snapshotId,
  );

  const updateMutation = useUpdateCadMonolithSheet(projectId, revisionId ?? '');
  const createJobMutation = useCreateCadMonolithJob(projectId, revisionId ?? '');

  const { refetch: refetchMasks } = masksQuery;
  const prevJobActiveRef = useRef(jobActive);
  const prevSheetVersionRef = useRef<{ readonly key: string; readonly updatedAt: string } | null>(
    null,
  );

  useEffect(() => {
    const wasActive = prevJobActiveRef.current;
    prevJobActiveRef.current = jobActive;

    if (revisionId === null || currentSheet === null) {
      prevSheetVersionRef.current = null;
      return;
    }

    const sheetKey = `${revisionId}:${currentSheet.page_index}`;
    const prevVersion = prevSheetVersionRef.current;
    prevSheetVersionRef.current = { key: sheetKey, updatedAt: currentSheet.updated_at };

    const jobFinished = wasActive && !jobActive;
    const sheetUpdated =
      prevVersion !== null &&
      prevVersion.key === sheetKey &&
      prevVersion.updatedAt !== currentSheet.updated_at;

    if (jobFinished || sheetUpdated) {
      void refetchMasks();
    }
  }, [jobActive, revisionId, currentSheet, refetchMasks]);

  const layerCounts = useMemo<Readonly<Record<MonolithLayerKey, number>>>(() => {
    const counts: Record<MonolithLayerKey, number> = {
      axes: 0,
      plan_roi: 0,
      slab: 0,
      slab_hole: 0,
      shaft_review: 0,
      wall: 0,
      column: 0,
      vertical: 0,
      zone: 0,
      capital: 0,
      review: 0,
      unresolved_zone: 0,
      depth_label: 0,
      other: 0,
    };
    if (masksQuery.data) counts.axes = monolithAxisLines(masksQuery.data).length;
    counts.plan_roi = masksQuery.data?.plan_regions_norm?.length ?? 0;
    for (const el of masksQuery.data?.elements ?? []) {
      counts[classifyMonolithLayer(el.element_class)] += 1;
    }
    return counts;
  }, [masksQuery.data]);

  const version = `${revisionId}:${pageIndex}:${snapshotId ?? currentSheet?.updated_at}`;
  const target = focus.version === version ? focus.target : undefined;
  const linked =
    target && masksQuery.data ? resolveMaskLink(masksQuery.data.elements, target) : undefined;
  const focusId = linked?.id ?? (focus.version === version ? focus.id : '');
  const contour = useMemo(
    () =>
      snapshotId &&
      focusId &&
      masksQuery.data?.page_index === monolithPageIndex &&
      masksQuery.data?.revision_id === revisionId
        ? sourceContour(masksQuery.data, focusId)
        : null,
    [snapshotId, focusId, masksQuery.data, monolithPageIndex, revisionId],
  );
  const sourceVersion = `${currentSheet?.updated_at}:${masksQuery.dataUpdatedAt}`;
  const preview = visible && focus.sourceVersion === sourceVersion ? contour : null;
  const sourceSnap = useMemo(
    () =>
      preview && snapshotId
        ? { ...preview.snap, selected: { snapshot_id: snapshotId, mask_id: focusId } }
        : undefined,
    [preview, snapshotId, focusId],
  );
  const paintData = useMemo<IMonolithPaintData | null>(() => {
    if (!visible || currentSheet === null || !masksQuery.data) return null;
    const axesCount = layerCounts.axes;
    const planRegionsCount = masksQuery.data.plan_regions_norm?.length ?? 0;
    if (masksQuery.data.elements.length === 0 && axesCount === 0 && planRegionsCount === 0) {
      return null;
    }
    const target = focusId ? masksQuery.data.elements.find((el) => el.id === focusId) : null;
    if (target)
      return {
        masks: {
          ...masksQuery.data,
          elements: [preview ? { ...target, polygons_pt: [[preview.ring]] } : target],
        },
        visibleLayers: {
          ...layers,
          axes: false,
          plan_roi: false,
          [classifyMonolithLayer(target.element_class)]: true,
        },
      };
    return {
      masks: masksQuery.data,
      visibleLayers: layers,
    };
  }, [visible, currentSheet, masksQuery.data, layers, layerCounts.axes, focusId, preview]);

  if (currentSheet === null) {
    return { paintData: null, side: null, sheetsByPageIndex };
  }

  const side: IWorkspaceCadMonolith = {
    sheet: currentSheet,
    visible,
    onVisibleChange: (value) => {
      if (!value && preview) setFocus({ version, id: focusId });
      setVisible(value);
    },
    layers,
    onToggleLayer: (key) => {
      setFocus({ version, id: '' });
      setLayers((prev) => ({ ...prev, [key]: !prev[key] }));
    },
    focusId,
    sourcePreview: !!preview,
    onSourcePreview: contour
      ? (enabled) =>
          setFocus({
            version,
            id: focusId,
            sourceVersion: enabled ? sourceVersion : undefined,
          })
      : undefined,
    onFocusMask: (id) => setFocus({ version, id }),
    onRelatedMask: (target) => {
      const next = Number(target.view.split('.')[0]) - 1;
      if (!snapshotId || !sheetsByPageIndex.has(next)) return;
      setFocus({ version: `${revisionId}:${next}:${snapshotId}`, id: '', target });
      if (next !== pageIndex) onOpenPage(next);
    },
    onFitMask: (id) => {
      const data = masksQuery.data;
      const el = data?.elements.find((item) => item.id === id);
      if (data && el) onFit(maskRect(data, el));
      else if (!id) onFit(null);
    },
    onNote: (text) =>
      updateMutation.mutate({
        pageIndex: currentSheet.page_index,
        body: {
          mask_status: 'needs_review',
          expected_updated_at: currentSheet.updated_at,
          qa_notes: [
            ...currentSheet.qa_notes,
            `${focusId || 'Лист'}: ${text}${
              preview ? ` · срез ${snapshotId} · рёбра PDF ${preview.ids.join(', ')}` : ''
            }`,
          ],
        },
      }),
    layerCounts,
    masks: masksQuery.data ?? null,
    masksLoading: hasOverlayData && masksQuery.isPending,
    masksError: masksQuery.isError
      ? cadErrorText(masksQuery.error)
      : target && masksQuery.data && !linked
        ? 'Не удалось однозначно определить связанный контур'
        : null,
    updating: updateMutation.isPending,
    updateError: updateMutation.isError ? cadErrorText(updateMutation.error) : null,
    onSetStatus: (status) => {
      if (preview && status === 'approved') return;
      updateMutation.mutate({
        pageIndex: currentSheet.page_index,
        body: { mask_status: status, expected_updated_at: currentSheet.updated_at },
      });
    },
    jobActive,
    latestJob,
    launching: createJobMutation.isPending,
    launchError: createJobMutation.isError ? cadErrorText(createJobMutation.error) : null,
    onRefineWithAi: () => {
      createJobMutation.mutate({
        stage_mode: 'ai_review',
        run_ai_review: true,
        page_indexes: [currentSheet.page_index],
        force: true,
        max_iterations: 3,
      });
    },
    onRecomputeSheet: () => {
      createJobMutation.mutate({
        stage_mode: 'apply_profile',
        run_ai_review: false,
        page_indexes: [currentSheet.page_index],
        force: true,
      });
    },
  };

  return { paintData, side, sheetsByPageIndex, sourceSnap };
};
