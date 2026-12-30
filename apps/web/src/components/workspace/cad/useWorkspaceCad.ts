'use client';

import type { CadMonolithSheetRead, CadSheetFloorTitle, SheetRead } from '@quantor/api-client';
import { useEffect, useMemo, useState } from 'react';

import type { ICadTenderPicker } from '@/components/cad/tender/CadTenderPicker';
import type { ViewportSheet } from '@/components/viewer/DrawingViewport';
import { createCadPainter } from '@/lib/cad/cad-painter';
import { cadCodeText } from '@/lib/cad/errors';
import { useCadEomPreview, withEomPreview } from '@/lib/cad/eom-queries';
import { cropToNormalized, overlayPaths } from '@/lib/cad/frame';
import { readCadPaintColors } from '@/lib/cad/paint-colors';
import { isRouteJob } from '@/lib/cad/mep-jobs';
import { useMepLayerVisibility } from '@/lib/cad/mep-layers';
import { mergeRoutePaint } from '@/lib/cad/mep-routes';
import { bboxPtToNormalized, type BboxPt, type IRemarkBinding } from '@/lib/cad/remarks';
import { composePainters, createRemarksPainter, type IRemarkMark } from '@/lib/cad/remarks-painter';
import { useStoredNumber } from '@/lib/cad/useStoredNumber';
import { useCadWetRefresh } from '@/lib/cad/wet-queries';
import { createConstructionsPainter } from '@/lib/cad/constructions-painter';
import { createFacadesPainter } from '@/lib/cad/facades-painter';
import { createSectionsPainter } from '@/lib/cad/sections-painter';
import { createZonesPainter } from '@/lib/cad/zones-painter';
import { formatNumber } from '@/lib/cad/view-format';
import {
  DEFAULT_PDF_OPACITY,
  PDF_OPACITY_KEY,
  cadRender,
  clampPdfOpacity,
  resolveCadMode,
  type CadViewMode,
} from '@/lib/cad/view-mode';
import { matchingPreview, overlayPaintData, remarkBindingOf } from '@/lib/cad/workspace-cad';
import { pageForJob, sheetPosition } from '@/lib/cad/workspace-url';
import { useMepEngineEnabled } from '@/lib/tender/layers';
import { useTheme } from '@/lib/theme';
import { hiddenConstructionIdsOf, paintHiddenLayerIndices } from '@/lib/cad/layer-categories';
import { layerCountsOf } from '@/lib/cad/layer-counts';
import type { ICadViewParams } from '@/lib/cad/view-queries';
import type { Camera, Viewport } from '@/lib/viewer/camera';
import { maskElementBounds } from '@/lib/cad/mask-pick';
import { revealBox } from '@/lib/viewer/reframe';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';
import { useCompact } from '@/lib/use-compact';
import { useWorkspaceStore } from '@/store/workspace';

import { useRevealBesidePane } from '../useRevealBesidePane';
import { useSheetView } from '../sheet-frame/useSheetView';

import { runUnguarded, type GuardDrafts } from './cad-drafts';
import type { ICadFloor3dLink } from './floor3d/CadFloor3dView';
import { tabFromQuery } from './left-tab';
import { createReviewPainter } from './mask-comparison';
import { mepLayersOf, mepOf } from './mep-side';
import type {
  IWorkspaceCadBarProps,
  IWorkspaceCadConstructionPicker,
  IWorkspaceCadMask3d,
  IWorkspaceCadLayers,
  IWorkspaceCadLeftProps,
  IWorkspaceCadSideProps,
  WorkspaceCadState,
} from './types';
import {
  layerVisibilityKey,
  legacyLayerVisibilityKey,
  useCadLayerVisibility,
} from './useCadLayerVisibility';
import { useWorkspaceCadConstructions } from './useWorkspaceCadConstructions';
import { useWorkspaceCadJob } from './useWorkspaceCadJob';
import { pickMask, useMaskPick } from './useMaskPick';
import { useWorkspaceCadMonolith } from './useWorkspaceCadMonolith';
import { useWorkspaceCadRemarks } from './useWorkspaceCadRemarks';
import { useWorkspaceCadRoof } from './useWorkspaceCadRoof';
import { useWorkspaceCadRoutes } from './useWorkspaceCadRoutes';
import { useWorkspaceCadFacades } from './useWorkspaceCadFacades';
import { useWorkspaceCadStyle, type IStyleCaptureData } from './useWorkspaceCadStyle';
import { useWorkspaceCadSections } from './useWorkspaceCadSections';
import { useWorkspaceCadTender } from './useWorkspaceCadTender';
import { useWorkspaceCadWet } from './useWorkspaceCadWet';
import { useWorkspaceCadZones, type IWorkspaceCadZonesState } from './useWorkspaceCadZones';
import type { IWorkspaceCadSideWet } from './WorkspaceCadSide';

interface IUseWorkspaceCadInput {
  projectId: string;
  revisionId: string | null;
  sourceSha?: string;
  /** Документ (том) открытой ревизии: профиль оформления принадлежит ему; нет - раздела нет. */
  documentId?: string | null;
  /** Листы ревизии в порядке рабочей области: позиция листа в адресе - номер с 1. */
  sheets: readonly Pick<SheetRead, 'page_index'>[];
  sheet: Pick<SheetRead, 'id' | 'page_index' | 'page_label'> | null;
  /** Заголовок плана открытого листа из конвейера CAD; нет - лист подписан номером. */
  floorTitle?: CadSheetFloorTitle | null;
  /** Размер листа у отрисовщика (pt при масштабе 1); `null` - ещё не известен. */
  page: ViewportSheet | null;
  camera: Camera;
  viewportSize: () => Viewport;
  /** Флаг `cad.export` включён. Без него ни одного запроса CAD не уходит. */
  enabled: boolean;
  /** Открыта вкладка CAD. */
  active: boolean;
  /** Профиль читается и принимает щелчки только в открытом инструменте документа. */
  styleOpen?: boolean;
  /** Открытый раздел правой панели CAD: кровля и мокрые помещения рисуются только на своём. */
  sideTab?: string | null;
  /** Режим «Правка»: рисование и правка контуров зон работают только в нём. */
  editing: boolean;
  /** Начат обмер, не законченный на плане: Esc отменяет его, а не выбор конструкции. */
  measureDraft?: () => boolean;
  /** Страж несохранённого листа: смена выбора и вида. */
  guardDrafts?: GuardDrafts;
  /** Значения из адреса рабочей области. */
  tabParam: string | null;
  jobParam: string | null;
  viewParam: number | null;
  /** Расчёт TENDER из адреса («Открыть на листе»): его слой включается при открытии вида. */
  tenderParam?: string | null;
  /** Режим из адреса: `3d` открывает 3D этажа, `plan` - план; приоритетнее сохранённого выбора. */
  modeParam?: string | null;
  guided?: boolean;
  /** `?remark=`: замечание из общего списка, к участку которого подвести план. */
  remarkParam?: string | null;
  /** `?group=`: группа ВОР из ссылки на лист, конструкции которой выбрать. */
  groupParam?: string | null;
  /** Изменить адрес рабочей области: `null` убирает параметр. */
  navigate: (changes: Record<string, string | null>) => void;
}

export interface IWorkspaceCad {
  /** Вкладка открывалась: её левая панель смонтирована и дальше не размонтируется. */
  opened: boolean;
  /** Слой DXF и рамок замечаний для `<DrawingViewport extraPainter>`. */
  painter: LayerPainter | null;
  /** Непрозрачность подложки PDF для `<DrawingViewport pageOpacity>`. */
  pageOpacity: number;
  /** Данные слоя захвата рамки; `null` - режим отметки выключен. */
  capture: {
    camera: Camera;
    page: { width: number; height: number };
    onDrawn: (bbox: BboxPt) => void;
  } | null;
  /** Левая панель; `null` - ревизия не открыта. */
  left: IWorkspaceCadLeftProps | null;
  /** Строка над холстом; `null` - у листа нет диагностики вида. */
  bar: IWorkspaceCadBarProps | null;
  side: IWorkspaceCadSideProps & IWorkspaceCadSideWet;
  /** Данные слоя рисования зоны; `null` - режим рисования выключен. */
  zoneCapture: IWorkspaceCadZonesState['capture'];
  /** Данные слоя образцов профиля оформления; `null` - режим выключен. */
  styleCapture: IStyleCaptureData | null;
  /** Правка контура и разрез зоны; `null` - режим выключен. */
  zoneEdit: IWorkspaceCadZonesState['edit'];
  zoneSplit: IWorkspaceCadZonesState['split'];
  /** Выбор конструкции или элемента масок КР щелчком по плану; `null` - выбор выключен. */
  constructionPicker: IWorkspaceCadConstructionPicker | null;
  /** Вид «3D» открыт поверх холста (ADR-0039): параметры листа и вида; `null` - режим «План». */
  floor3d: { readonly params: ICadViewParams; readonly link: ICadFloor3dLink } | null;
  mask3d: IWorkspaceCadMask3d | null;
  /** Показанный вид и попытка: по ним человек одобряет вид; `null` - вида нет. */
  viewParams: ICadViewParams | null;
  /** Выбор объекта расчёта TENDER щелчком по плану и его плашка; `null` - слоя на виде нет. */
  tenderPicker: ICadTenderPicker | null;
  /** 3D показан рядом с планом, а не поверх него. */
  beside: boolean;
  /** Режим «3D» включён, но лист или вид ещё грузится: оверлей держится, план не мелькает. */
  floor3dPending: { readonly onExit: () => void } | null;
  /** Карта листов монолита КР ревизии по 0-based индексу страницы (`page_index - 1 -> sheet`). */
  monolithSheetsByPageIndex: ReadonlyMap<number, CadMonolithSheetRead>;
  /** Задание тома КР в очереди или идёт. */
  monolithJobActive: boolean;
  monolithStatus?: 'pending' | 'error' | 'success';
  /** Действующая публикация тома КР. */
  monolithPublication?: string;
}

const EMPTY_MONOLITH_SHEETS: ReadonlyMap<number, CadMonolithSheetRead> = new Map();

/**
 * CAD текущего листа в рабочей области: задание и вид листа, DXF на камере рабочей области,
 * замечания, левая и правая панели вкладки. Один хук связывает вкладку и единственный холст.
 *
 * Задания, вид и предпросмотр DXF читаются при включённом `cad.export` сразу, в том числе в режиме
 * «Листы»; зоны и конструкции - только после первого открытия CAD. DXF остаётся и на других
 * вкладках (режим в хранилище рабочей области), а рамки замечаний рисуются, пока CAD открыт. Панорама и зум идут мимо состояния React: камера передаётся
 * холсту как есть (ADR-0004), непрозрачность PDF ставится CSS на стопку страницы.
 */
export const useWorkspaceCad = ({
  projectId,
  revisionId,
  sourceSha,
  documentId = null,
  sheets,
  sheet,
  floorTitle = null,
  page,
  camera,
  viewportSize,
  enabled,
  active,
  styleOpen = false,
  sideTab = null,
  editing,
  measureDraft,
  guardDrafts = runUnguarded,
  tabParam,
  jobParam,
  viewParam,
  tenderParam = null,
  modeParam = null,
  guided = false,
  remarkParam = null,
  groupParam = null,
  navigate,
}: IUseWorkspaceCadInput): IWorkspaceCad => {
  const theme = useTheme();
  const colors = useMemo(() => {
    void theme;
    return readCadPaintColors();
  }, [theme]);

  const setLeftTab = useWorkspaceStore((state) => state.setLeftTab);
  const compact = useCompact();
  // На узком экране точек калибровки не ставят: оставшийся с широкого инструмент ничего не держит.
  const calibrating = useWorkspaceStore((state) => state.tool === 'scale') && !compact;
  const [sliderOpacity, setSliderOpacity] = useStoredNumber(PDF_OPACITY_KEY, DEFAULT_PDF_OPACITY);
  const [preferredMode, setCanvasMode] = useSheetView();
  const canvasMode = guided ? 'split' : preferredMode;
  const view3d = canvasMode !== 'plan';
  const [source3d, setSource3d] = useState<'masks' | 'dxf' | null>(null);

  // `?mode=3d|plan|split` (ссылка со страницы «Расчёты») приоритетнее запомненного вида; один раз на значение адреса.
  useEffect(() => {
    if (modeParam === '3d' || modeParam === 'plan' || modeParam === 'split')
      setCanvasMode(modeParam);
  }, [modeParam, setCanvasMode]);

  // `?tab=cad` открывает вкладку один раз на значение адреса. Вкладку закрывает флаг в странице,
  // поэтому выбор можно сохранить и до прихода меты.
  useEffect(() => {
    const tab = tabFromQuery(tabParam);
    if (tab) setLeftTab(tab);
  }, [tabParam, setLeftTab]);

  // Зоны и конструкции грузятся после первого открытия CAD и дальше не выключаются.
  const [opened, setOpened] = useState(false);
  if (enabled && active && !opened) setOpened(true);

  // Задания, вид и предпросмотр DXF читаются сразу при включённом `cad.export`: наложение видно и в
  // режиме «Листы», не дожидаясь захода в CAD. Остальное (зоны, конструкции) - после открытия.
  const loadOverlay = enabled && revisionId !== null;
  const pageIndex = sheet?.page_index ?? null;
  const data = useWorkspaceCadJob({
    projectId,
    revisionId,
    load: loadOverlay,
    pageIndex,
    jobParam,
    viewParam,
  });
  const { diagnostics, preview, frame, params, availability } = data;

  // Трассы механики: выбранное (явно или автоматически) route-задание рисуется поверх DXF вида его
  // родителя. Это же задание - источник итогов и 3D этажа: одни трассы во всех видах.
  const shownRoute = data.routeSummary ?? data.autoRoute;
  // Трассы ВИС движка закрыты флагом `cad.mep_engine` (ADR-0051): выключен - ни запросов, ни слоёв.
  const mepEngine = useMepEngineEnabled();
  const routes = useWorkspaceCadRoutes({
    projectId,
    revisionId,
    load: loadOverlay && mepEngine,
    pageIndex,
    route: shownRoute,
  });
  const mepVisibility = useMepLayerVisibility();
  // ЭОМ и СС листа (cad_eom): рисуются поверх DXF теми же слоями и маской, что трассы механики.
  const eomPreview = useCadEomPreview(
    {
      projectId,
      revisionId: revisionId ?? '',
      pageIndex: pageIndex ?? 0,
      view: params?.view ?? 0,
    },
    loadOverlay && mepEngine && revisionId !== null && pageIndex !== null && params !== null,
  );
  const routePreview = useMemo(
    () =>
      mepEngine
        ? withEomPreview(
            routes.diagnostics
              ? matchingPreview(routes.diagnostics, routes.preview ?? undefined)
              : null,
            eomPreview,
          )
        : null,
    [mepEngine, routes.diagnostics, routes.preview, eomPreview],
  );

  // DXF накладывается на PDF, только когда его уже можно нарисовать; иначе виден один PDF.
  const geometryReady = availability?.available === true && preview !== null && frame !== null;
  const mode: CadViewMode = resolveCadMode(geometryReady);
  const render = cadRender(mode, sliderOpacity, active);

  const pageSize = useMemo(
    () => (page ? { width: page.width, height: page.height } : null),
    [page],
  );

  // --- слои DXF и область проверки масштаба: выбор принадлежит виду ---
  const scope = params ? `${params.jobId}:${params.pageIndex}:${params.view}` : null;
  const [seenScope, setSeenScope] = useState(scope);
  const [cropVisible, setCropVisible] = useState(false);
  if (seenScope !== scope) {
    setSeenScope(scope);
    setCropVisible(false);
  }

  // Слои - один источник правды для плана и 3D: по именам, не сбрасываются при смене режима и вида.
  const layerNames = useMemo(() => preview?.layers ?? [], [preview]);
  const visibility = useCadLayerVisibility(
    params && revisionId !== null ? layerVisibilityKey(revisionId, params.pageIndex) : null,
    layerNames,
    params ? legacyLayerVisibilityKey(params.jobId, params.pageIndex) : null,
  );
  const { hiddenLayers } = visibility;
  // Расчёты TENDER (ADR-0051): слой поверх DXF, видимость - в том же хранилище, что слои листа.
  const tender = useWorkspaceCadTender({
    projectId,
    revisionId,
    pageIndex,
    view: params?.view ?? null,
    frame,
    pageSize,
    camera,
    visibility,
    shown: render.dxfVisible,
    tenderParam,
  });
  const visibleLayers = useMemo<ReadonlySet<number>>(
    () => new Set(layerNames.map((_, index) => index).filter((index) => !hiddenLayers.has(index))),
    [layerNames, hiddenLayers],
  );
  // В плане не рисуются ещё и служебные слои, а `02_МОНОЛИТ` - когда включена не обе монолитные строки.
  const paintHiddenLayers = useMemo(
    () => paintHiddenLayerIndices(layerNames, hiddenLayers, visibility.hiddenCategories),
    [layerNames, hiddenLayers, visibility.hiddenCategories],
  );
  const cropContext = diagnostics?.scale?.context_crop_pt;
  const cropRect = useMemo(
    () => (pageSize ? cropToNormalized(cropContext, pageSize) : null),
    [pageSize, cropContext],
  );
  const cropAvailable = cropRect !== null;
  const cropColor = colors.crop;
  const crop = useMemo(
    () =>
      active && cropRect !== null && cropAvailable && cropVisible
        ? { rect: cropRect, color: cropColor }
        : null,
    [active, cropAvailable, cropVisible, cropRect, cropColor],
  );

  // Нормализация путей - дорогая часть, а зависит только от превью, кадра и листа: переключение
  // слоя или маски трасс её не повторяет и не сбрасывает кеш путей рисовальщика.
  const dxfPaths = useMemo(
    () => (preview && frame && pageSize ? overlayPaths(preview.paths, frame, pageSize) : undefined),
    [preview, frame, pageSize],
  );
  const routePaths = useMemo(
    () =>
      routePreview && frame && pageSize
        ? overlayPaths(routePreview.paths, frame, pageSize)
        : undefined,
    [routePreview, frame, pageSize],
  );

  // --- замечания ---
  // Замечания принадлежат показанному заданию: вид родителя или, когда выбраны трассы, их задание.
  const routeSelected = data.routeSummary !== null;
  const binding = useMemo<IRemarkBinding | null>(
    () =>
      routeSelected
        ? remarkBindingOf(routes.params, routes.diagnostics)
        : remarkBindingOf(params, diagnostics),
    [routeSelected, routes.params, routes.diagnostics, params, diagnostics],
  );
  // Конструкции всегда относятся к виду листа, даже когда выбраны трассы.
  const wallsBinding = useMemo(() => remarkBindingOf(params, diagnostics), [params, diagnostics]);
  const viewRemarks = useWorkspaceCadRemarks({
    binding,
    pageSize,
    camera,
    viewportSize,
    active,
    focusKey: remarkParam,
    // 3D на весь экран закрывает план: участок не было бы видно.
    onFocus: () => {
      if (canvasMode === '3d') setCanvasMode('plan');
    },
  });

  // Открытые замечания показанного вида; пока список не прочитан - `null`, и решения заблокированы.
  const remarkStore = viewRemarks.remarks?.store ?? null;
  const openRemarks =
    remarkStore !== null && !remarkStore.loading && remarkStore.loadError === null
      ? remarkStore.remarks.filter((item) => item.status === 'open').length
      : null;

  // Лист вне списка адресуется по индексу страницы (позиция обычно ему равна), а не теряется молча.
  const positionOf = (target: number): number => sheetPosition(sheets, target) ?? target + 1;
  const goToSheet = (target: number, changes: Record<string, string | null>) => {
    navigate({ page: String(positionOf(target)), region: null, ...changes });
  };
  const monolithState = useWorkspaceCadMonolith({
    projectId,
    revisionId,
    sourceSha,
    pageIndex,
    load: loadOverlay,
    // Рядом с 3D план уже виден: закрывать 3D незачем.
    onOpenPlan: () => {
      if (canvasMode === '3d') setCanvasMode('plan');
    },
    onOpenPage: (target) => goToSheet(target, { job: null, view: null }),
    onFit: (rect) => {
      if (!page) return;
      if (!rect) return camera.fitPage(page, viewportSize());
      camera.fitRect(
        {
          x: rect.x * page.width,
          y: rect.y * page.height,
          width: rect.width * page.width,
          height: rect.height * page.height,
        },
        viewportSize(),
        10,
      );
    },
  });

  // Рамка приёмки относится к листу PDF целиком, даже когда у листа нет DXF.
  const review = enabled ? monolithState.side?.review : undefined;
  const pdfOnly = active && review?.step != null && !monolithState.side?.visible;
  const frames = monolithState.side?.sheet.review_frames;
  const draft = review?.draft;
  const frameMarks = useMemo<IRemarkMark[]>(() => {
    if (!active || page?.pageIndex !== pageIndex) return [];
    if (pdfOnly)
      return draft
        ? [{ rect: draft, number: (frames?.length ?? 0) + 1, id: 'draft', status: 'open' }]
        : [];
    const marks: IRemarkMark[] = (frames ?? []).map((frame, index) => ({
      rect: frame.bbox_norm,
      number: index + 1,
      id: `frame:${index}`,
      status: frame.resolved ? 'resolved' : 'open',
    }));
    if (draft) marks.push({ rect: draft, number: marks.length + 1, id: 'draft', status: 'open' });
    return marks;
  }, [active, page?.pageIndex, pageIndex, pdfOnly, frames, draft]);
  const remarks = review
    ? {
        marks: frameMarks,
        activeId: draft
          ? 'draft'
          : review.selectedFrame != null
            ? `frame:${review.selectedFrame}`
            : null,
        capturing: review.drawing && active && canvasMode !== '3d' && page?.pageIndex === pageIndex,
        onDrawn: (box: BboxPt) => {
          if (pageSize) review.drawFrame(bboxPtToNormalized(box, pageSize));
        },
        layers: null,
        remarks: null,
      }
    : viewRemarks;

  // --- зоны листа: помещения и двери ---
  const zonesState = useWorkspaceCadZones({
    projectId,
    revisionId,
    pageIndex,
    pageSize,
    camera,
    preview,
    frame,
    sourceSnap: monolithState.sourceSnap,
    masks: monolithState.side?.masks,
    load: enabled && opened && revisionId !== null,
    active,
    editing,
    remarksCapturing: remarks.capturing,
  });

  // --- профиль оформления тома по образцам (ADR-0049): щелчки по листу, предпросмотр, принятие ---
  const styleState = useWorkspaceCadStyle({
    projectId,
    documentId,
    revisionId,
    pageIndex,
    pageSize,
    camera,
    load: enabled && active && styleOpen && revisionId !== null && documentId !== null,
    active: active && styleOpen,
    blocked:
      remarks.capturing ||
      zonesState.capture !== null ||
      zonesState.edit !== null ||
      zonesState.split !== null,
  });

  // --- конструкции листа: кладка и монолит с величинами (ADR-0038) ---
  // На плане рисуют или правят контур: щелчки и Esc относятся к этому делу, а не к выбору конструкции.
  const otherDrawing =
    remarks.capturing ||
    zonesState.capture !== null ||
    zonesState.edit !== null ||
    zonesState.split !== null ||
    styleState.capture !== null;
  // --- мокрые помещения (ADR-0072): помещения движка, решения, ручные контуры и составы ---
  const wetState = useWorkspaceCadWet({
    params,
    preview,
    frame,
    pageSize,
    camera,
    viewportSize,
    load: enabled && opened && revisionId !== null,
    open: active && sideTab === 'wet',
    blocked: otherDrawing || calibrating,
    onShowPlan: () => {
      if (canvasMode === '3d') setCanvasMode('plan');
    },
  });
  const planBusy = otherDrawing || wetState.capture !== null;
  const constructionsState = useWorkspaceCadConstructions({
    params,
    frame,
    pageSize,
    camera,
    load: enabled && opened && revisionId !== null,
    active,
    blocked: planBusy,
    hiddenCategories: visibility.hiddenCategories,
    hiddenLayerNames: visibility.hiddenLayerNames,
    remarkBinding: wallsBinding,
    guardDrafts,
    focusGroup: groupParam,
    viewportSize,
    // 3D на весь экран закрывает план: группу не было бы видно.
    onFocus: () => {
      if (canvasMode === '3d') setCanvasMode('plan');
    },
  });
  // Выбрана конструкция - подложка DXF приглушается, чтобы чужие линии не читались как выделение.
  const dimmed = constructionsState.selection.selectedIds.size > 0;

  // --- кровля (ADR-0064): участки движка, решения и составы ---
  const wallsSide = constructionsState.side;
  const wallsStamp =
    wallsSide?.status === 'ready'
      ? wallsSide.data?.walls_sha256
      : wallsSide?.status === 'not-ready'
        ? null
        : undefined;
  useCadWetRefresh(params, wallsStamp);
  const { side: roofSide, painter: paintRoof } = useWorkspaceCadRoof({
    params,
    frame,
    pageSize,
    load: enabled && opened && revisionId !== null,
    open: active && sideTab === 'roof',
    wallsStamp,
  });

  // --- разрезы АР: уровни, решения человека, разметка на листе ---
  const sectionsState = useWorkspaceCadSections({
    projectId,
    revisionId,
    pageIndex,
    load: enabled && opened && revisionId !== null,
    active,
    onOpenPage: (target) => goToSheet(target, { job: null, view: null }),
    camera,
    page,
    viewportSize,
  });

  // --- фасады ревизии (ADR-0048): виды, окна, решения человека, разметка на листе ---
  const facadesState = useWorkspaceCadFacades({
    projectId,
    revisionId,
    pageIndex,
    load: enabled && opened && revisionId !== null,
    active,
    onOpenPage: (target) => goToSheet(target, { job: null, view: null }),
  });

  const paintData = useMemo(() => {
    const base = overlayPaintData(preview, frame, pageSize, colors.ink, colors.layers, {
      dxfVisible: render.dxfVisible,
      hiddenLayers: paintHiddenLayers,
      crop,
      paths: dxfPaths,
      dimmed,
    });
    const route =
      render.dxfVisible && routePreview
        ? {
            preview: routePreview,
            colors: colors.mep,
            hiddenMask: mepVisibility.mask,
            paths: routePaths,
          }
        : null;
    return mergeRoutePaint(base, layerNames.length, route, frame, pageSize, colors.ink);
  }, [
    preview,
    frame,
    pageSize,
    colors.ink,
    colors.layers,
    colors.mep,
    render.dxfVisible,
    paintHiddenLayers,
    dimmed,
    crop,
    routePreview,
    mepVisibility.mask,
    layerNames,
    dxfPaths,
    routePaths,
  ]);
  const cadPainter = useMemo(() => (paintData ? createCadPainter(paintData) : null), [paintData]);
  const monolithPainter = useMemo(
    () =>
      monolithState.paintData
        ? createReviewPainter(monolithState.paintData, { clear: cadPainter === null })
        : null,
    [monolithState.paintData, cadPainter],
  );
  const constructionsPainter = useMemo(
    () =>
      constructionsState.paintData
        ? createConstructionsPainter(constructionsState.paintData, {
            clear: cadPainter === null && monolithPainter === null,
          })
        : null,
    [constructionsState.paintData, cadPainter, monolithPainter],
  );

  const zonesPainter = useMemo(
    () =>
      zonesState.paintData
        ? createZonesPainter(zonesState.paintData, {
            clear: cadPainter === null && monolithPainter === null && constructionsPainter === null,
          })
        : null,
    [zonesState.paintData, cadPainter, monolithPainter, constructionsPainter],
  );

  const sectionsPainter = useMemo(
    () =>
      sectionsState.paintData
        ? createSectionsPainter(sectionsState.paintData, {
            clear:
              cadPainter === null &&
              monolithPainter === null &&
              constructionsPainter === null &&
              zonesPainter === null &&
              remarks.marks.length === 0,
          })
        : null,
    [
      sectionsState.paintData,
      cadPainter,
      monolithPainter,
      constructionsPainter,
      zonesPainter,
      remarks.marks.length,
    ],
  );

  const facadesPainter = useMemo(
    () =>
      facadesState.paintData
        ? createFacadesPainter(facadesState.paintData, {
            clear:
              cadPainter === null &&
              monolithPainter === null &&
              constructionsPainter === null &&
              zonesPainter === null &&
              remarks.marks.length === 0 &&
              sectionsPainter === null,
          })
        : null,
    [
      facadesState.paintData,
      cadPainter,
      monolithPainter,
      constructionsPainter,
      zonesPainter,
      sectionsPainter,
      remarks.marks.length,
    ],
  );

  const tenderPainter = useMemo(
    () =>
      tender.painter(
        cadPainter === null &&
          monolithPainter === null &&
          constructionsPainter === null &&
          zonesPainter === null &&
          remarks.marks.length === 0 &&
          sectionsPainter === null &&
          facadesPainter === null,
      ),
    [
      tender,
      cadPainter,
      monolithPainter,
      constructionsPainter,
      zonesPainter,
      sectionsPainter,
      facadesPainter,
      remarks.marks.length,
    ],
  );

  const roofPainter = useMemo(
    () =>
      paintRoof(
        cadPainter === null &&
          monolithPainter === null &&
          constructionsPainter === null &&
          zonesPainter === null &&
          remarks.marks.length === 0 &&
          sectionsPainter === null &&
          facadesPainter === null &&
          tenderPainter === null,
      ),
    [
      paintRoof,
      cadPainter,
      monolithPainter,
      constructionsPainter,
      zonesPainter,
      sectionsPainter,
      facadesPainter,
      tenderPainter,
      remarks.marks.length,
    ],
  );

  const paintWet = wetState.painter;
  const wetPainter = useMemo(
    () =>
      paintWet(
        cadPainter === null &&
          monolithPainter === null &&
          constructionsPainter === null &&
          zonesPainter === null &&
          remarks.marks.length === 0 &&
          sectionsPainter === null &&
          facadesPainter === null &&
          tenderPainter === null &&
          roofPainter === null,
      ),
    [
      paintWet,
      cadPainter,
      monolithPainter,
      constructionsPainter,
      zonesPainter,
      sectionsPainter,
      facadesPainter,
      tenderPainter,
      roofPainter,
      remarks.marks.length,
    ],
  );

  const painter = useMemo<LayerPainter | null>(() => {
    if (pdfOnly) {
      return frameMarks.length
        ? createRemarksPainter(
            { marks: frameMarks, colors: colors.remarks, activeId: 'draft' },
            { clear: true },
          )
        : null;
    }
    return composePainters(
      cadPainter,
      monolithPainter,
      constructionsPainter,
      zonesPainter,
      remarks.marks.length > 0
        ? createRemarksPainter(
            { marks: remarks.marks, colors: colors.remarks, activeId: remarks.activeId },
            {
              clear:
                cadPainter === null &&
                monolithPainter === null &&
                constructionsPainter === null &&
                zonesPainter === null,
            },
          )
        : null,
      sectionsPainter,
      facadesPainter,
      tenderPainter,
      roofPainter,
      wetPainter,
    );
  }, [
    pdfOnly,
    frameMarks,
    cadPainter,
    monolithPainter,
    constructionsPainter,
    zonesPainter,
    sectionsPainter,
    facadesPainter,
    tenderPainter,
    roofPainter,
    wetPainter,
    remarks.marks,
    remarks.activeId,
    colors.remarks,
  ]);

  // Задание выбрано (из списка или только что создано): рабочая область встаёт на его лист.
  const openJob = (
    jobId: string,
    pages: readonly number[] | null,
    jobView: number | null = null,
  ) => {
    const target = pageForJob({ requested_pages: pages ? [...pages] : null }, pageIndex);
    const changes = { job: jobId, view: jobView !== null ? String(jobView) : null };
    if (target !== null && target !== pageIndex) goToSheet(target, changes);
    else navigate(changes);
  };

  const left: IWorkspaceCadLeftProps | null =
    revisionId !== null
      ? {
          projectId,
          revisionId,
          activePage: pageIndex,
          selectedJobId: data.routeSummary?.job_id ?? data.jobId,
          onOpenSheet: (target) => goToSheet(target, { job: null, view: null }),
          onSelectJob: (jobId) => {
            const item = data.jobs.find((entry) => entry.job_id === jobId);
            // Трассы открываются на своём виде: вид задан самим заданием.
            openJob(
              jobId,
              item?.requested_pages ?? null,
              item && isRouteJob(item) ? item.view : null,
            );
          },
        }
      : null;

  // --- строка над холстом ---
  const notices: { tone: 'note' | 'alert'; text: string }[] = [];
  if (diagnostics && availability?.reason) {
    const frameReason = diagnostics.preview_available ? diagnostics.frame.reason : null;
    notices.push({
      tone: 'note',
      text: frameReason ? `${availability.reason} ${frameReason}` : availability.reason,
    });
  }
  if (preview?.truncated) {
    notices.push({
      tone: 'note',
      text: `Показана упрощённая геометрия (flatten_mm ${formatNumber(preview.flatten_mm, 3)}). Для точных размеров используйте DXF.`,
    });
  }
  if (data.previewError) notices.push({ tone: 'alert', text: data.previewError });
  // Разрез даёт только отметки и высоты этажей: контуры разреза - не план, 3D по нему не строится
  // (ADR-0050). Сервер отказывает в 3D такого листа тем же правилом.
  const sectionSheet = sectionsState.side?.isSectionPage ?? false;
  if (sectionSheet) {
    notices.push({
      tone: 'note',
      text: 'Лист — разрез: 3D не строится. Разрез даёт отметки и высоты этажей — вкладка «Разрезы».',
    });
  }

  // У опубликованного среза может не быть ни задания DXF, ни диагностики вида.
  const maskSheet =
    enabled &&
    (monolithState.side?.latestJob?.stage_mode === 'mask_snapshot' ||
      (guided && monolithState.side?.latestJob?.stage_mode === 'auto_masks') ||
      monolithState.side?.sheet.has_mask_3d) &&
    monolithState.side.sheet.has_masks &&
    !sectionSheet
      ? monolithState.side
      : null;
  const bothSources = Boolean(maskSheet && diagnostics && params);
  const source =
    guided && maskSheet
      ? 'masks'
      : bothSources
        ? (source3d ?? (jobParam ? 'dxf' : 'masks'))
        : undefined;
  const mask3d = active && view3d && source !== 'dxf' ? maskSheet : null;
  // Лист с контурами КР принимают в этой строке и тогда, когда 3D у него нет.
  const maskDecision = enabled && monolithState.side?.sheet.has_masks === true;
  const bar: IWorkspaceCadBarProps | null =
    active && (diagnostics || maskDecision)
      ? {
          diagnostics,
          views: data.views,
          view: data.view,
          // Другой вид - другой чертёж: черновики листа он губит все.
          onViewChange: (next) =>
            guardDrafts(() => navigate({ job: data.jobId, view: String(next) })),
          onFit: () => page && camera.fitPage(page, viewportSize()),
          notices,
          geometryShown: geometryReady && pageSize !== null,
          loading: Boolean(
            diagnostics?.preview_available && preview === null && data.previewPending,
          ),
          floor3d:
            sectionSheet || (!diagnostics && !maskSheet)
              ? null
              : {
                  mode: canvasMode,
                  onModeChange: (next) => {
                    if (next === '3d' && review?.drawing) review.cancelFrame();
                    setCanvasMode(next);
                  },
                  source,
                  onSourceChange: setSource3d,
                },
        }
      : null;

  // --- правая панель ---
  let state: WorkspaceCadState;
  if (pageIndex === null || revisionId === null) state = 'no-sheet';
  else if (data.jobsPending) state = 'loading';
  else if (data.jobsError !== null) state = 'error';
  else state = data.jobId === null ? 'none' : 'ready';

  const constructionsData = constructionsState.side?.data ?? null;
  const layerCounts = useMemo(() => layerCountsOf(constructionsData), [constructionsData]);
  const layers: IWorkspaceCadLayers = {
    mep: mepLayersOf(
      // 3D рисует трассы по той же маске: слои трасс переключаются и в 3D, даже при режиме «PDF».
      mepEngine && (render.dxfVisible || view3d) && routePreview ? routePreview.layers : null,
      mepVisibility.mask,
      mepVisibility.setHidden,
      routePreview,
    ),
    layers: layerNames,
    visibleLayers,
    onToggleLayer: visibility.toggleLayer,
    onSetLayersHidden: visibility.setLayersHidden,
    onContoursVisible: visibility.setContoursVisible,
    mode3d: canvasMode === '3d',
    categories: visibility.categories,
    counts: layerCounts,
    pdfOpacity: sliderOpacity,
    onPdfOpacityChange: (value) => setSliderOpacity(clampPdfOpacity(value)),
    pdfOpacityActive: mode === 'overlay',
    cadShown: mode === 'overlay' && preview !== null,
    previewAvailable: diagnostics?.preview_available === true,
    pointCount: preview ? preview.point_count : null,
    cropAvailable,
    cropVisible,
    onCropChange: setCropVisible,
    constructions: constructionsState.layers,
    zones: zonesState.layers,
    sections: sectionsState.layers,
    remarks: remarks.layers,
    tender: tender.layers,
  };

  const side: IWorkspaceCad['side'] = {
    state,
    sheetLabel: sheet ? (sheet.page_label ?? String(sheet.page_index + 1)) : null,
    floorTitle,
    loadError: data.jobsError,
    onRetry: data.refetchJobs,
    update:
      data.updateJob !== null
        ? {
            status: data.updateJob.status,
            shownAt: data.shownJob?.created_at ?? null,
            errorText:
              data.updateJob.error_code !== null ? cadCodeText(data.updateJob.error_code) : null,
          }
        : null,
    job:
      state === 'ready' && data.jobId !== null && revisionId !== null
        ? {
            projectId,
            revisionId,
            jobId: data.jobId,
            detail: data.job,
            failed: data.kind === 'failed',
            page: pageIndex,
            view: data.view,
            onSelectView: (target, next) => {
              goToSheet(target, { job: data.jobId, view: String(next) });
            },
          }
        : null,
    convert:
      sheet && revisionId !== null
        ? {
            projectId,
            revisionId,
            sheetId: sheet.id,
            pageIndex: sheet.page_index,
            onCalibrate: () => useWorkspaceStore.getState().setTool('scale'),
            onJobCreated: (jobId, pages) => openJob(jobId, pages),
          }
        : null,
    viewLoading:
      state === 'ready' &&
      data.diagnosticsError === null &&
      (data.job === null || data.diagnosticsPending),
    viewError: state === 'ready' ? data.diagnosticsError : null,
    view: diagnostics
      ? {
          diagnostics,
          layers,
          mep: mepOf({
            parent: params,
            diagnostics,
            routeSummary: data.routeSummary,
            routes,
            openRemarks,
            view: data.view,
            navigate,
            parentJobId: data.jobId,
            sections: sectionsState.side,
            engineRoutes: mepEngine,
          }),
          remarks: remarks.remarks,
        }
      : null,
    zones: zonesState.zones,
    constructions: constructionsState.side,
    constructionCard: constructionsState.card,
    roof: roofSide,
    wet: wetState.side,
    sections: sectionsState.side,
    facades: enabled ? facadesState.side : null,
    style: enabled ? styleState.side : null,
    monolith:
      enabled && monolithState.side
        ? {
            ...monolithState.side,
            onOpenGuide:
              !guided && !editing && monolithState.side.review?.snapshotId
                ? () => {
                    const open = () =>
                      navigate({
                        guide: 'ifc',
                        screen: 'cad',
                        from: location.pathname + location.search + location.hash,
                      });
                    if (guardDrafts) guardDrafts(open);
                    else open();
                  }
                : undefined,
          }
        : null,
    monolithVolume: enabled ? monolithState.volume : null,
    finishes: {
      projectId,
      revisionId,
      pageIndex,
      load: enabled && opened && revisionId !== null,
    },
  };

  const constructionList = constructionsState.side?.data?.constructions;
  const hiddenConstructionIds = useMemo(
    () =>
      hiddenConstructionIdsOf(
        constructionList ?? [],
        visibility.hiddenCategories,
        visibility.hiddenLayerNames,
      ),
    [constructionList, visibility.hiddenCategories, visibility.hiddenLayerNames],
  );
  const link: ICadFloor3dLink = {
    ...constructionsState.selection,
    onSelectConstruction: (id) => {
      constructionsState.selection.onSelectConstruction(id, () => {
        // Стену выбрали в 3D, а на плане она за краем: план подъезжает к ней, масштаб прежний.
        const bounds =
          id !== null && canvasMode === 'split' ? constructionsState.boundsOf(id) : null;
        if (bounds && page) revealBox(camera, bounds, page, viewportSize());
      });
    },
    // Рядом с планом Esc делится: пока на плане рисуют, он относится к рисованию.
    planBusy: canvasMode === 'split' && (planBusy || calibrating),
    measureDraft: canvasMode === 'split' ? measureDraft : undefined,
    hiddenCategories: visibility.hiddenCategories,
    hiddenConstructionIds,
    hiddenLayerNames: visibility.hiddenLayerNames,
    routeJobId: shownRoute?.job_id ?? null,
    // Подробности выбранного говорит карточка листа: в самом 3D остаётся короткая подпись.
    panelCardId: constructionsState.card?.construction.id ?? null,
  };
  const floor3d =
    bar !== null && view3d && !mask3d && !sectionSheet && params !== null ? { params, link } : null;
  const maskState = enabled ? monolithState.side : null;
  const shownMask = maskState?.review?.draft ? null : maskState?.focusId || null;
  useRevealBesidePane({
    // Отмечают участок: панель возвращается с формой, и план от рамки не уезжает.
    id: remarks.remarks?.draft
      ? null
      : (shownMask ?? constructionsState.card?.construction.id ?? null),
    boundsOf: (id) =>
      shownMask !== null && maskState?.masks
        ? maskElementBounds(maskState.masks, id)
        : constructionsState.boundsOf(id),
    camera,
    page,
    viewportSize,
  });
  const maskPicker = useMaskPick({
    state: maskState,
    painted:
      monolithState.paintData !== null &&
      monolithState.paintData.masks.page_index - 1 === pageIndex,
    camera,
    page: page?.pageIndex === pageIndex ? pageSize : null,
    active,
    blocked: canvasMode !== '3d' && (planBusy || calibrating),
    measureDraft: canvasMode !== '3d' ? measureDraft : undefined,
  });
  const pickMask3d = (id: string | null) => {
    if (!mask3d) return;
    const next = pickMask(mask3d, id);
    // Элемент выбран в 3D, а на плане он за краем: план подъезжает, масштаб прежний.
    const bounds =
      next && canvasMode === 'split' && mask3d.masks ? maskElementBounds(mask3d.masks, next) : null;
    if (bounds && page) revealBox(camera, bounds, page, viewportSize());
  };
  const floor3dPending =
    active &&
    view3d &&
    !sectionSheet &&
    !mask3d &&
    floor3d === null &&
    (state === 'loading' || state === 'ready')
      ? { onExit: () => setCanvasMode('plan') }
      : null;

  return {
    opened,
    painter,
    pageOpacity: pdfOnly || review?.drawing || draft ? 1 : render.pdfOpacity,
    capture:
      remarks.capturing && pageSize ? { camera, page: pageSize, onDrawn: remarks.onDrawn } : null,
    left,
    bar,
    side,
    zoneCapture: zonesState.capture ?? wetState.capture,
    styleCapture: enabled ? styleState.capture : null,
    zoneEdit: zonesState.edit,
    zoneSplit: zonesState.split,
    // Маски КР на плане важнее конструкций DXF, пока не открыто 3D самих конструкций.
    // Открыт раздел «Мокрые помещения» - щелчок выбирает помещение, а не стену под ним.
    constructionPicker:
      wetState.picker ?? (floor3d === null && maskPicker ? maskPicker : constructionsState.picker),
    tenderPicker: remarks.capturing || wetState.picker !== null ? null : tender.picker,
    floor3d,
    mask3d: mask3d && { ...mask3d, onPickElement: pickMask3d },
    viewParams: params,
    floor3dPending,
    beside:
      canvasMode === 'split' && (mask3d !== null || floor3d !== null || floor3dPending !== null),
    monolithSheetsByPageIndex: enabled ? monolithState.sheetsByPageIndex : EMPTY_MONOLITH_SHEETS,
    monolithJobActive: enabled && monolithState.jobActive,
    monolithStatus: enabled ? monolithState.sheetsStatus : undefined,
    monolithPublication: enabled ? monolithState.publication : undefined,
  };
};
