'use client';

import { useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { DEFAULT_LOOK } from '@/components/viewer/DrawingViewport';
import { useDocumentBackend } from '@/components/viewer/useDocumentBackend';
import { usePageGeometry } from '@/components/viewer/usePageGeometry';
import { useFloorCheck } from '@/components/workspace/cad/FloorCheck';
import { openTab } from '@/components/workspace/cad/cad-edit-mode';
import { autoZonesOf } from '@/components/workspace/cad/autoZones';
import { resolveLeftTab, resolveMode } from '@/components/workspace/cad/left-tab';
import { useCadEditControls, useCadSideMode } from '@/components/workspace/cad/useCadEditMode';
import { useWorkspaceSources } from '@/components/workspace/sources/useWorkspaceSources';
import { useSheetApproval } from '@/components/workspace/cad/useSheetApproval';
import { useWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';
import { useWorkspaceCadPipeline } from '@/components/workspace/cad/useWorkspaceCadPipeline';
import { countByType, toOverlayRegions, viewportSize } from './regions';
import { sheetPagesOf } from './sheet-pages';
import { useMeasureKeys } from './useMeasureKeys';
import { usePhone } from './usePhone';
import { useScaleCalibration } from './useScaleCalibration';
import { useSheetAddress } from './useSheetAddress';
import { useSheetDecision } from './useSheetDecision';
import { useSheetKeys } from './useSheetKeys';
import { useSheetMeasuring } from './useSheetMeasuring';
import { useSheetPanel } from './useSheetPanel';
import { useSheetRefit } from './useSheetRefit';
import { useSheetRemark } from './useSheetRemark';
import { useSheetTakeoff } from './useSheetTakeoff';
import {
  SCALE_CALIBRATE_PERMISSION,
  TAKEOFF_EDIT_PERMISSION,
  takeoffAccess,
} from '@/components/workspace/takeoff-access';
import { hasPlanDraft } from '@/components/workspace/sheet/plan-busy';
import { useCaptureOnPlan } from '@/components/workspace/useCaptureOnPlan';
import {
  hasMeasureDraft,
  useMeasureDraftEscape,
} from '@/components/workspace/useMeasureDraftEscape';
import { NEW_PARAM, useNewRemarkLink } from '@/components/workspace/useNewRemarkLink';
import { cadEnabled } from '@/lib/cad/access';
import { useFacadesV2Enabled } from '@/lib/cad/facades-v2-queries';
import { CAD_REMARK_PERMISSION } from '@/lib/cad/remark-thread-queries';
import { parseWorkspaceJob, sheetPosition } from '@/lib/cad/workspace-url';
import {
  useContentUrl,
  useDocument,
  useFeatures,
  useProject,
  useRegions,
  useRevision,
  useSheets,
} from '@/lib/queries';
import { useHasPermission } from '@/lib/session';
import { useCompact } from '@/lib/use-compact';
import { Camera } from '@/lib/viewer/camera';
import { resetSheetPanels, useWorkspaceStore, type LeftTab } from '@/store/workspace';

/**
 * Состояние экрана листа: адрес, чертёж, обмер, контуры, решение и панели. Страница только
 * раскладывает его по местам.
 */
export const useSheetScreen = (projectId: string) => {
  const searchParams = useSearchParams();

  const guided = searchParams.get('guide') === 'ifc';
  const revisionId = searchParams.get('revision');
  const selectedRegionId = searchParams.get('region');

  const project = useProject(projectId);
  // Какой документ и какая ревизия открыты. Из адреса известен только идентификатор
  // ревизии, а обмер не того чертежа виден только по результату (ADR-0019).
  const revision = useRevision(revisionId);
  const openedDocument = useDocument(revision.data?.document_id ?? null);
  const sheets = useSheets(revisionId);
  const content = useContentUrl(revisionId);
  const { backend, loading, errorCode } = useDocumentBackend(content.data?.url ?? null);

  const storedMode = useWorkspaceStore((state) => state.mode);
  const leftTab = useWorkspaceStore((state) => state.leftTab);
  const setLeftTab = useWorkspaceStore((state) => state.setLeftTab);
  const tool = useWorkspaceStore((state) => state.tool);
  const setTool = useWorkspaceStore((state) => state.setTool);
  const overlayVisible = useWorkspaceStore((state) => state.overlayVisible);
  const toggleOverlay = useWorkspaceStore((state) => state.toggleOverlay);
  const hiddenTypes = useWorkspaceStore((state) => state.hiddenTypes);
  const toggleType = useWorkspaceStore((state) => state.toggleType);

  // Выключенный пилот закрывает и вкладку, и инструменты масштаба. Запомненная открытой
  // вкладка обмеров и выбранный инструмент масштаба при этом не открывают возможность, а
  // уступают место листам и указателю — хранилище не переписывается, чтобы включение пилота
  // вернуло пользователя туда, где он был.
  const features = useFeatures();
  const takeoff = takeoffAccess(features);
  const cadOn = cadEnabled(features);
  const facadesV2 = useFacadesV2Enabled();
  const activeTab: LeftTab = resolveLeftTab(guided ? 'documents' : leftTab, {
    takeoff: takeoff.enabled,
    recognition: overlayVisible,
  });
  // Режим (Листы | CAD) не зависит от левой вкладки: в CAD доступны те же вкладки, что в «Листах».
  const mode = resolveMode(guided ? 'cad' : storedMode, cadOn);
  // Без права на запись инструментов обмера нет; строки, измерения и их свойства видны.
  // Обмер и калибровка требуют точного указателя и клавиатуры: на узком экране только чтение (ADR-0069).
  const compact = useCompact();
  const canMeasure = useHasPermission(TAKEOFF_EDIT_PERMISSION) && !compact;
  const canCalibrate = useHasPermission(SCALE_CALIBRATE_PERMISSION) && !compact;
  const canRemark = useHasPermission(CAD_REMARK_PERMISSION);
  const phone = usePhone();
  const compactPane = useWorkspaceStore((state) => state.compactPane);
  const setCompactPane = useWorkspaceStore((state) => state.setCompactPane);
  useEffect(() => resetSheetPanels, []);
  // На узком экране инструментов нет: лист двигают пальцем, касание выбирает.
  const activeTool =
    compact || (tool === 'scale' && (!takeoff.enabled || !canCalibrate)) ? 'pointer' : tool;

  const camera = useMemo(() => new Camera(), []);
  useEffect(() => () => camera.dispose(), [camera]);

  const [zoomPercent, setZoomPercent] = useState(100);
  const [renderError, setRenderError] = useState<string | null>(null);
  const [regionSearch, setRegionSearch] = useState('');
  const [look, setLook] = useState(DEFAULT_LOOK);
  const [masksShown, setMasksShown] = useState(false);
  const [problemAnchor, setProblemAnchor] = useState<HTMLElement | null>(null);
  // Проверка или правка листа CAD и открытый раздел правой панели: ссылка со страницы проекта задаёт
  // раздел в `?side=` (например, «Проверить вид» - «Трассы», они в «Правке»).
  const sideParam = searchParams.get('side');
  const cadMode = useCadSideMode(sideParam);
  // Всё, что губит несохранённые параметры и высоты листа CAD, идёт через этот страж.
  const guardDrafts = cadMode.draftGuard.guard;

  const pages = sheets.data?.items ?? [];
  const address = useSheetAddress({ projectId, pages, mode, guardDrafts });
  const { pageIndex, sheet, activePosition, openTabs, setQuery, goToPage } = address;
  const { openSheet, activateTab, closeTab } = address;

  const geometry = usePageGeometry(backend, sheet ? sheet.page_index : null);

  const regions = useRegions(sheet?.id ?? null, null);
  const overlayRegions = useMemo(() => toOverlayRegions(regions.data?.items ?? []), [regions.data]);
  const selectedRegion = regions.data?.items.find((item) => item.id === selectedRegionId) ?? null;
  // Ссылка на цитату открывает новую вкладку, где распознавание по умолчанию скрыто.
  const citation = searchParams.get('citation');
  useEffect(() => {
    if (citation && citation === selectedRegionId)
      useWorkspaceStore.setState({ overlayVisible: true });
  }, [citation, selectedRegionId]);

  const counts = useMemo(() => countByType(regions.data?.items ?? []), [regions.data]);

  const sheetId = sheet?.id ?? null;
  const calibration = useScaleCalibration({
    sheetId,
    enabled: takeoff.enabled,
    active: activeTool === 'scale',
    geometry,
  });
  const measure = useSheetTakeoff({ projectId, sheetId, access: takeoff, canMeasure });
  const { tools } = measure;

  // «Выбор»: общий путь для кнопки панели и клавиши V.
  const { select: selectTool } = measure;
  const { draft: scaleDraft } = calibration;
  const activatePointerTool = useCallback(() => {
    setTool('pointer');
    selectTool();
    scaleDraft.cancel();
  }, [setTool, selectTool, scaleDraft]);
  useMeasureKeys({
    tools,
    canMeasure,
    onPointer: activatePointerTool,
    onPan: useCallback(() => setTool('pan'), [setTool]),
    onDelete: measure.deletion.ask,
  });

  // Размер листа берётся у отрисовщика, а не из полей пакета: `width_px` — это пиксели
  // растра распознавалки, снятого с непостоянной плотностью и до применения поворота.
  // Пока размер не известен, вписывать и рисовать разметку нечему.
  //
  // Объект обязан быть стабильным по значению: холст перезапускает отрисовку при смене
  // листа, а лист меняется по ссылке. Новый объект на каждый рендер обрывал отрисовку
  // и начинал заново — а рендер случается на каждый щелчок колеса, потому что меняется
  // показанный процент масштаба. Страница в итоге не дорисовывалась никогда.
  const pageWidth = geometry?.width ?? null;
  const pageHeight = geometry?.height ?? null;
  const sheetPageIndex = sheet?.page_index ?? null;

  const viewportSheet = useMemo(
    () =>
      sheetPageIndex !== null && pageWidth !== null && pageHeight !== null
        ? { pageIndex: sheetPageIndex, width: pageWidth, height: pageHeight }
        : null,
    [sheetPageIndex, pageWidth, pageHeight],
  );

  // Что взято с листов в расчёты TENDER: подписи, наложение и панель для листов без вида CAD.
  const sources = useWorkspaceSources({
    projectId,
    revisionId,
    pageIndex: sheetPageIndex,
    page: viewportSheet,
    camera,
    viewportSize,
  });

  // Конвейер открытого листа: один запрос на бейдж в шапке и окно «Обработка листа».
  const pipeline = useWorkspaceCadPipeline({
    projectId,
    revisionId,
    pageIndex: sheetPageIndex,
    enabled: cadOn,
  });
  const cadSelection = parseWorkspaceJob(searchParams);
  const control = useFloorCheck({
    projectId,
    revision: revisionId,
    pageIndex: sheet?.page_index,
    params: searchParams,
    enabled: cadOn && mode === 'cad',
    navigate: setQuery,
    pages,
    goToPage,
    camera,
    page: viewportSheet,
    viewport: viewportSize,
  });
  const measureDraft = useCallback(() => hasMeasureDraft(tools), [tools]);
  const cad = useWorkspaceCad({
    projectId,
    revisionId,
    sourceSha: revision.data?.id === revisionId ? revision.data.source_sha256 : undefined,
    documentId: revision.data?.document_id ?? null,
    sheets: pages,
    sheet,
    floorTitle: pipeline.sheet?.floor_title ?? null,
    page: viewportSheet,
    camera,
    viewportSize,
    enabled: cadOn,
    active: mode === 'cad',
    styleOpen: cadMode.sideTab === 'style',
    sideTab: cadMode.sideTab,
    editing: cadMode.editing,
    measureDraft: !control && activeTab === 'takeoff' ? measureDraft : undefined,
    guardDrafts,
    tabParam: searchParams.get('tab'),
    jobParam: cadSelection.job,
    viewParam: cadSelection.view,
    tenderParam: searchParams.get('tender'),
    modeParam: searchParams.get('mode'),
    guided: guided && !control && !cadMode.editing,
    remarkParam: searchParams.get('remark'),
    groupParam: searchParams.get('group'),
    navigate: setQuery,
  });

  // Лист на экране: не обмер и не сверка этажа, которая занимает холст и панель.
  const shown = mode === 'cad' && !control;
  // Приёмка листа: одна очередь для АР и КР, лист с контурами КР решают по ним.
  const approval = useSheetApproval({
    sheets: guided ? [] : pipeline.sheets,
    masks: cad.monolithSheetsByPageIndex,
    mask: shown ? cad.side.monolith : null,
    volumeRunning: cad.monolithJobActive,
    publication: cad.monolithPublication,
    pages: sheets.data?.items,
    params: shown ? cad.viewParams : null,
    onOpen: (target) =>
      goToPage(
        (sheetPosition(pages, target.pageIndex) ?? target.pageIndex + 1) - 1,
        target.named ? { job: target.jobId, view: String(target.view) } : { job: null, view: null },
      ),
    onOpenRemarks: () => {
      cadMode.setState((current) => openTab(current, 'remarks', 'review'));
      useWorkspaceStore.getState().openRight();
    },
  });

  // Кнопка «Разметить автоматически» в разделе «Зоны» - из того же конвейера, второго хука нет.
  const sideZones = cad.side.zones ?? null;
  const mask = cad.side.monolith ?? null;
  const remarks = cad.side.view?.remarks;
  const marking = shown && (!!remarks?.marking || !!mask?.review?.drawing);
  useCaptureOnPlan(marking, !!remarks?.draft || !!mask?.review?.draft);
  const cadState = cad.side.state;
  useNewRemarkLink({
    param: searchParams.get(NEW_PARAM),
    ready:
      mode === 'cad' &&
      sheet !== null &&
      cadState !== 'loading' &&
      cadState !== 'no-sheet' &&
      !cad.side.viewLoading,
    onConsumed: useCallback(() => setQuery({ [NEW_PARAM]: null }), [setQuery]),
  });
  const { sheet: pipelineSheet, startAutoZones, startingZones, zonesError } = pipeline;
  const autoZones = useMemo(
    () => autoZonesOf({ sheet: pipelineSheet, startAutoZones, startingZones, zonesError }),
    [pipelineSheet, startAutoZones, startingZones, zonesError],
  );
  const zonesWithAuto = useMemo(
    () => (sideZones ? { ...sideZones, autoZones } : null),
    [sideZones, autoZones],
  );

  // Проверка или правка: переключатель под чертежом, разделы справа и переходы из «Обработки листа».
  const editControls = useCadEditControls({
    mode: cadMode,
    side: cad.side,
    shown,
    approvalPending: approval?.pending ?? false,
    onLeave: (tab) => {
      if (sideParam !== null) setQuery({ side: null });
      // «Готово»: место возвращается чертежу.
      if (tab === null) useWorkspaceStore.getState().closeRight();
    },
  });

  // На листе с масками КР комментарии ставят в «Проверке»: раздела «Замечания» там нет.
  const sideTab =
    editControls.sideTab === 'remarks' && mask?.review ? 'review' : editControls.sideTab;

  const measuring = useSheetMeasuring({
    cadOn,
    mode,
    activeTab,
    access: takeoff,
    canMeasure,
    compact,
    guardDrafts,
    onPointer: activatePointerTool,
  });
  const region = overlayVisible ? selectedRegion : null;
  // «Данные с листа» справа: лист - источник, а другого в панели нет.
  const showSources =
    mode === 'sheets' &&
    !control &&
    activeTab !== 'takeoff' &&
    sources.active &&
    cad.painter === null &&
    !region;
  // В CAD та же панель стоит вместо приглашения посчитать лист без чертежа.
  const sourceInCad =
    shown && sources.active && cadState === 'none' && !mask?.sheet.has_masks && !cad.painter;
  const panel = useSheetPanel({
    mode: cadMode,
    controls: editControls,
    mask,
    reason: control
      ? 'control'
      : region
        ? `region:${region.id}`
        : measuring.on && measure.selected
          ? `measurement:${measure.selected.id}`
          : shown && sideParam !== null
            ? `side:${sideParam}`
            : showSources || sourceInCad
              ? 'sources'
              : null,
    onCancelMarking: () => remark.cancel(),
    onLeaveMeasuring: measuring.on && cadOn ? measuring.onDone : null,
  });
  useSheetRefit({
    camera,
    page: viewportSheet,
    viewport: viewportSize,
    panelHidden: panel.hidden,
    compact,
  });
  const floor3d = shown ? (cad.bar?.floor3d ?? null) : null;
  // Рамку рисуют на плане: на телефоне половины плана мало, 3D уступает место целиком.
  const showPlan = () => floor3d?.onModeChange(phone ? 'plan' : 'split');
  const remark = useSheetRemark({
    shown: shown && !measuring.on,
    editing: cadMode.editing,
    remarks: remarks ?? null,
    canRemark,
    mask,
    canReview: cadMode.allowed,
    view: floor3d?.mode ?? 'plan',
    onShowPlan: showPlan,
    panel,
  });

  // Черновик обмера виден, пока план не закрыт 3D: только тогда Esc относится сначала к нему.
  const planCovered = shown && !cad.beside && !!(cad.mask3d || cad.floor3d || cad.floor3dPending);
  // Esc в открытом поверх чертежа списке листов закрывает список, а не отменяет черновик под ним.
  const listOpen = compact && compactPane === 'left';
  useMeasureDraftEscape(tools, !control && activeTab === 'takeoff' && !planCovered && !listOpen);
  useSheetKeys((step) => {
    // Стрелкой двигают и план: начатый контур, рамка, обмер или калибровка пропали бы без вопроса.
    // Сверка этажа держит несохранённый комментарий: из неё клавишами не уходят.
    if (
      guided ||
      control ||
      hasPlanDraft(cad) ||
      hasMeasureDraft(tools) ||
      scaleDraft.getState().phase !== 'idle'
    )
      return;
    if (pages[pageIndex + step]) openSheet(pageIndex + step);
  });

  const { list, section, heading, group, process, taken } = sheetPagesOf({
    pages,
    pageIndex,
    document: openedDocument.data ?? null,
    revision: revision.data ?? null,
    pipeline,
    cad,
    cadOn,
    shown: mode === 'cad',
    sources: sources.pages,
  });
  const nextSheet = pages[pageIndex + 1] ? () => openSheet(pageIndex + 1) : null;
  const decision = useSheetDecision({
    shown: shown && !measuring.on && !editControls.editing,
    group,
    approval,
    cad,
    pipelineSheet,
    section,
    canApprove: cadMode.allowed,
    canCompute: cadMode.canEdit,
    volumeOnly: process.volumeOnly,
    taken,
    checking: !panel.hidden && sideTab === 'review',
    onNextPage: nextSheet,
    onOpenPanel: panel.openReview,
    onShowPlan: showPlan,
    onProblem: setProblemAnchor,
  });
  return {
    activatePointerTool,
    activateTab,
    activePosition,
    activeTab,
    activeTool,
    approval,
    backend,
    cad,
    cadMode,
    cadOn,
    calibration,
    camera,
    canCalibrate,
    canMeasure,
    closeTab,
    compact,
    content,
    control,
    counts,
    decision,
    editControls,
    errorCode,
    facadesV2,
    featuresLoaded: Object.keys(features).length > 0,
    floor3d,
    guided,
    heading,
    hiddenTypes,
    list,
    listOpen,
    loading,
    look,
    marking,
    mask,
    masksShown,
    measure,
    measuring,
    mode,
    openSheet,
    openTabs,
    openedDocument,
    overlayRegions,
    overlayVisible,
    pageIndex,
    pages,
    panel,
    phone,
    pipeline,
    planCovered,
    problemAnchor,
    process,
    project,
    region,
    regionSearch,
    regions,
    remark,
    renderError,
    revision,
    revisionId,
    searchParams,
    section,
    selectedRegionId,
    setCompactPane,
    setLeftTab,
    setLook,
    setMasksShown,
    setProblemAnchor,
    setQuery,
    setRegionSearch,
    setRenderError,
    setTool,
    setZoomPercent,
    sheet,
    sheetId,
    showSources,
    shown,
    sideTab,
    sources,
    takeoff,
    toggleOverlay,
    toggleType,
    tools,
    viewportSheet,
    zonesWithAuto,
    zoomPercent,
  };
};
