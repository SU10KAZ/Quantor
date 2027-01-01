'use client';

import type {
  CadMonolithSheetRead,
  CadMonolithSheetUpdate,
  CadZoneMaskRef,
} from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import { SESSION_QUERY_KEY } from '@/lib/shell-query-keys';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import { cadErrorText } from '@/lib/cad/errors';
import { reviewState, reviewSteps } from '@/lib/cad/manual-mask-review';
import { maskRect, resolveMaskLink, sourceContour, type MaskLink } from '@/lib/cad/mask-review';
import {
  DEFAULT_MONOLITH_VISIBLE_LAYERS,
  depthGroupBounds,
  maskLayer,
  monolithAxisLines,
  type MonolithLayerKey,
} from '@/lib/cad/monolith-painter';
import {
  useCadMonolithSheetMasks,
  useCadMonolithSheets,
  useCreateCadMonolithJob,
  useUpdateCadMonolithSheet,
} from '@/lib/cad/monolith-queries';
import { useMonolithVolumes } from '@/lib/cad/monolith-volumes';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { extractCode } from '@/lib/errors';
import type { NormalizedRect } from '@/lib/viewer/coordinates';

import type { ReviewPaintData } from './mask-comparison';
import type { IFrameIssue, IWorkspaceCadMonolith, IWorkspaceMonolithVolume } from './types';
import { useFrameTrial } from './useFrameTrial';

const isFrameConflict = (error: unknown) =>
  extractCode(error) === 'CAD_RESULT_NOT_READY' ||
  (typeof error === 'object' && error !== null && 'status' in error && error.status === 409);

interface IUseWorkspaceCadMonolithInput {
  readonly projectId: string;
  readonly revisionId: string | null;
  readonly sourceSha?: string;
  /** 0-based индекс страницы открытого листа в просмотрщике; `null` — лист не выбран. */
  readonly pageIndex: number | null;
  /** Флаг `cad.export` включён и ревизия открыта. */
  readonly load: boolean;
  readonly onOpenPage: (target: number) => void;
  readonly onOpenPlan?: () => void;
  readonly onFit: (rect: ReturnType<typeof maskRect>) => void;
}

export interface IWorkspaceCadMonolithState {
  /** Данные для Canvas2D-рисовальщика поверх PDF; `null` — масок нет или показ выключен. */
  readonly paintData: ReviewPaintData | null;
  readonly sourceSnap?: NonNullable<ReturnType<typeof sourceContour>>['snap'] & {
    readonly selected: CadZoneMaskRef;
  };
  /** Данные компактного блока управления в боковой панели CAD; `null` — у листа нет записи монолита. */
  readonly side: IWorkspaceCadMonolith | null;
  /** Том КР без масок на открытом листе; `null` — у листа есть `side` или том не КР. */
  readonly volume: IWorkspaceMonolithVolume | null;
  /** Карта листов монолита ревизии по 0-based индексу страницы (`item.page_index - 1 -> item`). */
  readonly sheetsByPageIndex: ReadonlyMap<number, CadMonolithSheetRead>;
  /** Задание тома КР в очереди или идёт. */
  readonly jobActive: boolean;
  readonly sheetsStatus: 'pending' | 'error' | 'success';
  /** Действующая публикация тома КР; нет - том построен прежним способом. */
  readonly publication?: string;
}

/**
 * Полистовые маски монолита КР (`cad_monolith_sheets`) для текущего листа в рабочей области.
 *
 * Сопоставление страниц: в просмотрщике `sheet.page_index` 0-based, в `cad_monolith`
 * `page_index` 1-based (`sheet.page_index + 1`). Если по ревизии или текущему листу нет данных
 * монолита, возвращает `{ paintData: null, side: null }` и том, если его можно построить.
 */
export const useWorkspaceCadMonolith = ({
  projectId,
  revisionId,
  sourceSha,
  pageIndex,
  load,
  onOpenPage,
  onOpenPlan,
  onFit,
}: IUseWorkspaceCadMonolithInput): IWorkspaceCadMonolithState => {
  const [visible, setVisible] = useState(true);
  const [focus, setFocus] = useState<{
    version: string;
    id: string;
    /** Выбран щелчком по плану или в 3D: остальные маски не прячутся. */
    picked?: boolean;
    target?: MaskLink;
    sourceVersion?: string;
    depthIndex?: number;
    frameArea?: boolean;
  }>({
    version: '',
    id: '',
  });
  const [layers, setLayers] = useState<Readonly<Record<MonolithLayerKey, boolean>>>(
    DEFAULT_MONOLITH_VISIBLE_LAYERS,
  );

  const sheetsQuery = useCadMonolithSheets(projectId, revisionId, load);
  // При переходе из очереди используем уже загруженную пробу той же публикации.
  const building = useBuildingMasks(projectId, false).data;
  const monolithPageIndex = pageIndex !== null ? pageIndex + 1 : null;
  const latestJob = sheetsQuery.data?.latest_job ?? null;
  const maskMode =
    latestJob?.stage_mode === 'mask_snapshot' || latestJob?.stage_mode === 'auto_masks';
  const snapshotId = maskMode
    ? (sheetsQuery.data?.published_job_id ??
      (latestJob.status === 'succeeded' ? latestJob.job_id : undefined))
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

  // У необработанного тома признак КР есть только в реестре томов проекта.
  const known = Boolean(latestJob) || sheetsByPageIndex.size > 0;
  const volumes = useMonolithVolumes(
    projectId,
    load && revisionId !== null && pageIndex !== null && sheetsQuery.isSuccess && !known,
  );
  const isKr =
    known || !!volumes.data?.some((item) => item.revision_id === revisionId && item.suggested);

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

    if (shouldLoadMasks && (jobFinished || sheetUpdated)) {
      void refetchMasks();
    }
  }, [jobActive, revisionId, currentSheet, refetchMasks, shouldLoadMasks]);

  const layerCounts = useMemo<Readonly<Record<MonolithLayerKey, number>>>(() => {
    const counts: Record<MonolithLayerKey, number> = {
      axes: 0,
      plan_roi: 0,
      slab: 0,
      slab_hole: 0,
      shaft_review: 0,
      wall: 0,
      column: 0,
      beam: 0,
      vertical: 0,
      vertical_review: 0,
      stair_review: 0,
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
      counts[maskLayer(el)] += 1;
    }
    counts.depth_label += masksQuery.data?.depth_groups?.length ?? 0;
    return counts;
  }, [masksQuery.data]);

  const version = `${revisionId}:${pageIndex}:${snapshotId ?? currentSheet?.updated_at}`;
  const reviewKey = `${version}:${currentSheet?.updated_at}`;
  const pageKey = `${projectId}:${revisionId}:${pageIndex}`;
  const [selectedFrame, setSelectedFrame] = useState<{ key: string; index: number } | null>(null);
  // Черновик живёт в памяти сеанса. Он не передаётся серверу до явного сохранения.
  const client = useQueryClient();
  const user = client.getQueryData<{ user?: { id?: string } }>(SESSION_QUERY_KEY)?.user?.id;
  const draftKey = [
    'ifc-frame-draft',
    user,
    projectId,
    currentSheet?.id,
    reviewKey,
    currentSheet?.guide_progress?.version ?? 0,
  ];
  const recovered = user
    ? client.getQueryData<{ rect: NormalizedRect; question: string; text: string }>(draftKey)
    : undefined;
  const clearDraft = () => client.removeQueries({ queryKey: draftKey, exact: true });
  const selectionKey = `${projectId}:${currentSheet?.id}:${reviewKey}`;
  if (selectedFrame && selectedFrame.key !== selectionKey) setSelectedFrame(null);
  const [frame, setFrame] = useState<{
    page: string;
    sheet: CadMonolithSheetRead;
    key: string | null;
    rect: NormalizedRect | null;
    edges?: string[];
    rechecking?: boolean;
    question?: string;
  } | null>(null);
  const editable =
    !!snapshotId &&
    !!currentSheet &&
    currentSheet.mask_status !== 'approved' &&
    reviewState(currentSheet) !== 'blocked';
  // Координаты относятся к странице PDF, а разрешение на запись — к конкретной версии маски.
  if (frame && frame.page !== pageKey) setFrame(null);
  else if (frame?.key && (frame.key !== reviewKey || !editable)) {
    setFrame(frame.rect ? { ...frame, key: null, edges: undefined } : null);
  }
  const drawing = frame?.key === reviewKey && !frame.rect;
  useEffect(() => {
    if (!drawing) return;
    const cancel = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setFrame(null);
    };
    document.addEventListener('keydown', cancel);
    return () => document.removeEventListener('keydown', cancel);
  }, [drawing]);
  const [guide, setGuide] = useState<{ key: string; step: number } | null>(null);
  const step = guide?.key === reviewKey ? guide.step : null;
  const reviewLayers = useMemo(() => {
    if (step === null) return layers;
    const preset = reviewSteps[step];
    const result = { ...layers };
    for (const key of Object.keys(result) as MonolithLayerKey[])
      result[key] = !preset || preset.layers.includes(key);
    return result;
  }, [step, layers]);
  const progress = useMemo(() => {
    let total = 0;
    let accepted = 0;
    for (const sheet of sheetsByPageIndex.values()) {
      const state = reviewState(sheet, snapshotId);
      if (state === 'blocked') continue;
      total++;
      if (state === 'approved') accepted++;
    }
    return { accepted, total, snapshotId };
  }, [sheetsByPageIndex, snapshotId]);
  const submitting = useRef(false);
  const target = focus.version === version ? focus.target : undefined;
  const linked =
    target && masksQuery.data ? resolveMaskLink(masksQuery.data.elements, target) : undefined;
  const focusId = linked?.id ?? (focus.version === version ? focus.id : '');
  const picked = focus.version === version && !!focus.picked;
  const depthIndex = focus.version === version ? focus.depthIndex : undefined;
  const frameArea = focus.version === version && !!focus.frameArea;
  const contour = useMemo(() => {
    const data = masksQuery.data;
    if (
      !snapshotId ||
      !focusId ||
      !data ||
      data.page_index !== monolithPageIndex ||
      data.revision_id !== revisionId
    )
      return null;
    return sourceContour(data, focusId);
  }, [snapshotId, focusId, masksQuery.data, monolithPageIndex, revisionId]);
  const sourceVersion = `${selectionKey}:${masksQuery.dataUpdatedAt}`;
  const active = useRef({ version, reviewKey, frame, focusId, sourceVersion, frameArea });
  useLayoutEffect(() => {
    active.current = { version, reviewKey, frame, focusId, sourceVersion, frameArea };
  }, [version, reviewKey, frame, focusId, sourceVersion, frameArea]);
  const canCompare = currentSheet?.has_masks && !masksQuery.isError && !sheetsQuery.isError;
  const preview = visible && canCompare && focus.sourceVersion === sourceVersion ? contour : null;
  if (focus.sourceVersion && !preview) setFocus({ ...focus, sourceVersion: undefined });
  const sourceSnap = useMemo(
    () =>
      preview && snapshotId
        ? { ...preview.snap, selected: { snapshot_id: snapshotId, mask_id: focusId } }
        : undefined,
    [preview, snapshotId, focusId],
  );
  const { controls: comparison, paint: frameTrial } = useFrameTrial(
    projectId,
    `${selectionKey}:${sourceSha ?? ''}`,
    load &&
      editable &&
      visible &&
      canCompare &&
      frameArea &&
      !frame &&
      !jobActive &&
      !updateMutation.isPending &&
      !focusId &&
      selectedFrame?.key === selectionKey
      ? selectedFrame.index
      : undefined,
    currentSheet,
    masksQuery.data,
    sourceSha,
    snapshotId,
  );
  const paintData = useMemo<ReviewPaintData | null>(() => {
    if (!visible || currentSheet === null || !masksQuery.data) return null;
    const axesCount = layerCounts.axes;
    const planRegionsCount = masksQuery.data.plan_regions_norm?.length ?? 0;
    if (
      masksQuery.data.elements.length === 0 &&
      axesCount === 0 &&
      planRegionsCount === 0 &&
      !masksQuery.data.depth_groups?.length
    ) {
      return null;
    }
    const target = focusId ? masksQuery.data.elements.find((el) => el.id === focusId) : null;
    if (target && picked && !preview)
      return { masks: masksQuery.data, visibleLayers: reviewLayers, highlight: target };
    if (target)
      return {
        original: preview ? target : undefined,
        masks: {
          ...masksQuery.data,
          elements: [preview ? { ...target, polygons_pt: [[preview.ring]] } : target],
        },
        visibleLayers: {
          ...reviewLayers,
          axes: false,
          plan_roi: false,
          [maskLayer(target)]: true,
        },
      };
    return {
      masks: masksQuery.data,
      visibleLayers: reviewLayers,
      frameTrial,
    };
  }, [
    visible,
    currentSheet,
    masksQuery.data,
    reviewLayers,
    layerCounts.axes,
    focusId,
    picked,
    preview,
    frameTrial,
  ]);

  // Даже если строка временно исчезла из реестра, оставляем открытым поле для копирования.
  const sheet = currentSheet ?? (frame?.rect ? { ...frame.sheet, has_masks: false } : null);
  if (sheet === null) {
    const volume = load && isKr && revisionId !== null ? { projectId, revisionId } : null;
    return {
      paintData: null,
      side: null,
      volume,
      sheetsByPageIndex,
      jobActive,
      sheetsStatus: sheetsQuery.status,
      publication: snapshotId,
    };
  }
  const locateFrame = ([x, y, x1, y1]: NormalizedRect, depthIndex?: number) => {
    onOpenPlan?.();
    setVisible(true);
    setFocus({ version, id: '', depthIndex, frameArea: depthIndex === undefined });
    onFit({ x, y, width: x1 - x, height: y1 - y });
  };
  const refresh = () => {
    void sheetsQuery.refetch();
    if (shouldLoadMasks) void refetchMasks();
  };
  const frameIssue = (): IFrameIssue | undefined => {
    if (!frame?.rect || updateMutation.isPending) return;
    if (sheet.mask_status === 'approved') return { message: 'Лист уже принят.' };
    if (jobActive) return { message: 'Контуры обновляются. Дождитесь окончания обработки.' };
    if (sheetsQuery.isError || masksQuery.isError || !editable) {
      return { message: 'Актуальные контуры временно недоступны.', refresh };
    }
    if (frame.key === null && (sheetsQuery.isFetching || masksQuery.isFetching)) {
      return { message: 'Лист изменился. Загружаем актуальные контуры.' };
    }
    if (!masksQuery.data?.elements.length || sheetsQuery.isPaused || masksQuery.isPaused) {
      return { message: 'Актуальные контуры временно недоступны.', refresh };
    }
    if (frame.key === null) {
      const rect = frame.rect;
      return {
        message: 'Лист или публикация изменились. Перепроверьте место замечания.',
        recheck: () => {
          if (active.current.frame !== frame || active.current.reviewKey !== reviewKey) return;
          updateMutation.reset();
          setGuide(null);
          locateFrame(rect);
          setFrame({ ...frame, key: reviewKey, edges: undefined, rechecking: true });
        },
      };
    }
  };
  const issue = frameIssue();
  const stair =
    building?.preview?.revision_id === revisionId &&
    building?.sources.some((s) => s.revision_id === revisionId && s.job_id === snapshotId)
      ? building.preview.stairs?.find((s) => s.view.startsWith(`${monolithPageIndex}.`))
      : undefined;

  const save = (
    status: 'ready' | 'approved' | 'needs_review',
    extra: Pick<CadMonolithSheetUpdate, 'add_frame' | 'clear_marks' | 'guide_answer'> = {},
    after?: () => void,
  ) => {
    const addition = extra.add_frame;
    if (
      !currentSheet ||
      active.current.reviewKey !== reviewKey ||
      active.current.frame !== frame ||
      (maskMode && !snapshotId) ||
      submitting.current ||
      updateMutation.isPending ||
      jobActive ||
      (frame && !addition) ||
      (status === 'approved' &&
        (preview ||
          active.current.frameArea ||
          frameArea ||
          (snapshotId && (!masksQuery.data || masksQuery.isError || !currentSheet.has_masks))))
    )
      return;
    submitting.current = true;
    updateMutation.mutate(
      {
        pageIndex: currentSheet.page_index,
        body: {
          mask_status: status,
          expected_updated_at: currentSheet.updated_at,
          ...extra,
        },
      },
      {
        onSettled: () => {
          submitting.current = false;
        },
        onError: (error) => {
          if (!addition && isFrameConflict(error)) void sheetsQuery.refetch();
          if (
            !addition ||
            !frame ||
            !isFrameConflict(error) ||
            active.current.frame?.rect !== frame.rect
          )
            return;
          setFrame((draft) =>
            draft && draft.rect === frame.rect ? { ...draft, key: null, edges: undefined } : draft,
          );
          void sheetsQuery.refetch();
        },
        onSuccess: (updated) => {
          if (
            updated.revision_id !== revisionId ||
            updated.page_index !== currentSheet.page_index ||
            (extra.guide_answer && updated.guide_progress?.snapshot_id !== snapshotId) ||
            updated.mask_status !== status
          )
            return;
          if (addition && frame) {
            if (active.current.frame?.rect !== frame.rect) return;
            clearDraft();
            setFrame((draft) => (draft?.rect === frame.rect ? null : draft));
            if (step !== null && active.current.version === version)
              setGuide({ key: `${version}:${updated.updated_at}`, step });
          }
          // Без публикации версия листа - дата записи: своё же сохранение её сменило.
          if (!after || (snapshotId && active.current.version !== version)) return;
          setVisible(true);
          after();
        },
      },
    );
  };

  const answerFor = (question?: string) => {
    if (!question || !snapshotId) return undefined;
    const saved = sheet.guide_progress;
    return {
      snapshot_id: snapshotId,
      question,
      expected_version: saved?.snapshot_id === snapshotId ? saved.version : 0,
    };
  };
  const startFrameAt = (rect: NormalizedRect | null, question?: string) => {
    if (
      frame ||
      !editable ||
      jobActive ||
      updateMutation.isPending ||
      active.current.reviewKey !== reviewKey
    )
      return;
    onOpenPlan?.();
    if (updateMutation.isError) updateMutation.reset();
    setFrame({ page: pageKey, sheet, key: reviewKey, rect, question });
  };

  const showReview = maskMode || !!frame?.rect;
  const side: IWorkspaceCadMonolith = {
    sheet,
    launch: revisionId === null ? null : { projectId, revisionId },
    visible,
    onVisibleChange: (value) => {
      if (active.current.frame && preview) return;
      if (!value && preview) setFocus({ version, id: focusId });
      setVisible(value);
    },
    layers: reviewLayers,
    review: showReview
      ? {
          ...progress,
          step,
          href: `/projects/${projectId}/building3d?source=masks&list=1&revision=${revisionId}`,
          stairsHref: stair
            ? `/projects/${projectId}/building3d?source=masks&stairs=1&grid=${encodeURIComponent(stair.grid)}&level=${stair.floor}`
            : undefined,
          show: (index) => {
            if (active.current.frame || active.current.reviewKey !== reviewKey) return;
            setFocus({ version, id: '' });
            setSelectedFrame(null);
            setVisible(true);
            setGuide(index === null ? null : { key: reviewKey, step: index });
            if (focusId || depthIndex !== undefined || frameArea || index === reviewSteps.length)
              onFit(null);
          },
          accept: (after) => {
            if (step === reviewSteps.length && visible && !focusId) save('approved', {}, after);
          },
          drawing,
          draft: frame?.rect ?? null,
          frameIssue: issue,
          rechecking: frame?.rechecking,
          startFrame: () => startFrameAt(null),
          startFrameAt,
          recovered,
          rememberText: (text) => {
            if (!user || !frame?.rect || frame.question === undefined || frame.key !== reviewKey)
              return;
            if (!text) clearDraft();
            else
              client.setQueryData(draftKey, { rect: frame.rect, question: frame.question, text });
          },
          startAnswerFrame: (question, rect) => startFrameAt(rect, question),
          retryLoad: refresh,
          answer: (question, after) => {
            const guide_answer = answerFor(question);
            if (!guide_answer || !editable || !canCompare) return;
            save(sheet.mask_status === 'ready' ? 'ready' : 'needs_review', { guide_answer }, after);
          },
          cancelFrame: () => {
            clearDraft();
            if (updateMutation.isError) updateMutation.reset();
            setFrame(null);
          },
          drawFrame: (rect) => {
            if (drawing && frame)
              setFrame((draft) =>
                draft === frame ? { ...frame, rect: [...rect], edges: preview?.ids } : draft,
              );
          },
          saveFrame: (text) => {
            if (
              !text.trim() ||
              !frame?.rect ||
              frame.key !== reviewKey ||
              issue ||
              active.current.frame !== frame
            )
              return;
            save('needs_review', {
              ...(frame.question &&
                !frame.rechecking && { guide_answer: answerFor(frame.question) }),
              add_frame: {
                bbox_norm: [...frame.rect],
                comment: text.trim(),
                snapshot_id: snapshotId,
                edge_ids: frame.edges,
              },
            });
          },
          selectedFrame: selectedFrame?.index,
          comparison,
          frameArea,
          locateFrame: (index) => {
            const item = sheet.review_frames?.[index];
            if (!item || active.current.frame || active.current.reviewKey !== reviewKey) return;
            setSelectedFrame(item.resolved ? null : { key: selectionKey, index });
            locateFrame(item.bbox_norm);
          },
        }
      : undefined,
    onToggleLayer: (key) => {
      if (active.current.frame || active.current.reviewKey !== reviewKey) return;
      setFocus({ version, id: '' });
      setGuide(null);
      setLayers({ ...reviewLayers, [key]: !reviewLayers[key] });
    },
    focusId,
    sourcePreview: !!preview,
    onSourcePreview:
      contour && canCompare
        ? (enabled) => {
            const current = active.current;
            if (
              current.frame ||
              current.focusId !== focusId ||
              current.sourceVersion !== sourceVersion
            )
              return;
            setFocus({ version, id: focusId, sourceVersion: enabled ? sourceVersion : undefined });
          }
        : undefined,
    onFocusMask: (id, onSheet = false) => {
      if (active.current.frame || active.current.reviewKey !== reviewKey) return;
      setSelectedFrame(null);
      setFocus({ version, id, picked: onSheet });
    },
    depthIndex,
    onFitDepth: (index) => {
      const data = masksQuery.data;
      if (
        !snapshotId ||
        !data ||
        data.page_index !== monolithPageIndex ||
        data.revision_id !== revisionId ||
        active.current.reviewKey !== reviewKey ||
        active.current.frame ||
        preview ||
        (step !== null && !reviewLayers.depth_label)
      )
        return;
      if (index === null) {
        setFocus({ version, id: '' });
        onFit(null);
        return;
      }
      const bounds = depthGroupBounds(data, index);
      if (!bounds) return;
      if (!reviewLayers.depth_label) setLayers({ ...layers, depth_label: true });
      setSelectedFrame(null);
      locateFrame(bounds, index);
    },
    onRelatedMask: (target) => {
      if (active.current.frame || active.current.reviewKey !== reviewKey) return;
      const next = Number(target.view.split('.')[0]) - 1;
      if (!snapshotId || !sheetsByPageIndex.has(next)) return;
      setSelectedFrame(null);
      setFocus({ version: `${revisionId}:${next}:${snapshotId}`, id: '', target });
      if (next !== pageIndex) onOpenPage(next);
    },
    onFitMask: (id) => {
      if (active.current.frame || active.current.reviewKey !== reviewKey) return;
      const data = masksQuery.data;
      const el = data?.elements.find((item) => item.id === id);
      if (data && el) {
        const both = preview && id === focusId;
        const target = both ? { ...el, polygons_pt: [...el.polygons_pt, [preview.ring]] } : el;
        onFit(maskRect(data, target));
      } else if (!id) onFit(null);
    },
    layerCounts,
    masks: masksQuery.data ?? null,
    masksLoading: hasOverlayData && masksQuery.isPending,
    masksError:
      maskMode && !snapshotId
        ? 'Нет готовой публикации для приёмки'
        : masksQuery.isError
          ? cadErrorText(masksQuery.error)
          : target && masksQuery.data && !linked
            ? 'Не удалось однозначно определить связанный контур'
            : null,
    updating: updateMutation.isPending,
    updateError:
      updateMutation.isError && (frame || !updateMutation.variables?.body.add_frame)
        ? updateMutation.variables?.body.guide_answer && isFrameConflict(updateMutation.error)
          ? 'Ответ не записан. Версия листа или ответы изменились. Обновите данные и сверьте текущий вопрос.'
          : cadErrorText(updateMutation.error)
        : null,
    onSetStatus: (status, after) => save(status, {}, after),
    onClearMarks: () => save('needs_review', { clear_marks: true }),
    jobActive,
    latestJob,
    launching: createJobMutation.isPending,
    launchError: createJobMutation.isError ? cadErrorText(createJobMutation.error) : null,
    onRefineWithAi: () => {
      createJobMutation.mutate({
        stage_mode: 'ai_review',
        run_ai_review: true,
        page_indexes: [sheet.page_index],
        force: true,
        max_iterations: 3,
      });
    },
    onRecomputeSheet: () => {
      createJobMutation.mutate({
        stage_mode: 'apply_profile',
        run_ai_review: false,
        page_indexes: [sheet.page_index],
        force: true,
      });
    },
  };

  return {
    paintData,
    side,
    volume: null,
    sheetsByPageIndex,
    jobActive,
    sheetsStatus: sheetsQuery.status,
    publication: snapshotId,
    sourceSnap,
  };
};
