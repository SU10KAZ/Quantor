'use client';

import type {
  CadBuilding3dFloorRead,
  MeasurementQuantityRead,
  RegionRead,
  TakeoffItemQuantityRead,
} from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { Suspense, use, useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { CadRemarkCapture } from '@/components/cad/viewer/CadRemarkCapture';
import { CadStyleCapture } from '@/components/cad/viewer/CadStyleCapture';
import { CadZoneCapture } from '@/components/cad/viewer/CadZoneCapture';
import { CadZoneEdit } from '@/components/cad/viewer/CadZoneEdit';
import { CadZoneSplit } from '@/components/cad/viewer/CadZoneSplit';
import { DrawingViewport } from '@/components/viewer/DrawingViewport';
import { usePageGeometry } from '@/components/viewer/usePageGeometry';
import { MeasurementInspector } from '@/components/workspace/MeasurementInspector';
import { RegionInspector } from '@/components/workspace/RegionInspector';
import { WorkspaceModeSwitch } from '@/components/workspace/WorkspaceModeSwitch';
import { resolveLeftTab, resolveMode } from '@/components/workspace/cad/left-tab';
import { CadTenderPicker } from '@/components/cad/tender/CadTenderPicker';
import { CanvasPanes } from '@/components/workspace/cad/CanvasPanes';
import { CadConstructionPicker } from '@/components/workspace/cad/CadConstructionPicker';
import { useFloorCheck } from '@/components/workspace/cad/FloorCheck';
import { CadFloor3dOverlay } from '@/components/workspace/cad/floor3d/CadFloor3dOverlay';
import { MaskSheet3dLazy } from '@/components/workspace/cad/floor3d/MaskSheet3dLazy';
import { MaskFramePopover } from '@/components/workspace/cad/MaskFramePopover';
import { useWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';
import { WorkspaceCadBar } from '@/components/workspace/cad/WorkspaceCadBar';
import { SourceSheetPanel } from '@/components/workspace/sources/SourceSheetPanel';
import { useWorkspaceSources } from '@/components/workspace/sources/useWorkspaceSources';
import { autoZonesOf } from '@/components/workspace/cad/autoZones';
import { EditModeToggle } from '@/components/workspace/cad/EditModeToggle';
import { leavesSheet, openTab } from '@/components/workspace/cad/cad-edit-mode';
import { useCadEditControls, useCadSideMode } from '@/components/workspace/cad/useCadEditMode';
import { useSheetApproval } from '@/components/workspace/cad/useSheetApproval';
import { useWorkspaceCadPipeline } from '@/components/workspace/cad/useWorkspaceCadPipeline';
import { WorkspaceCadSide } from '@/components/workspace/cad/WorkspaceCadSide';
import { openablePanels } from '@/components/workspace/cad/WorkspaceCadPipeline';
import { WorkspacePipelineBadge } from '@/components/workspace/cad/WorkspacePipelineBadge';
import { ScaleDialog } from '@/components/workspace/ScaleDialog';
import {
  hasMeasureDraft,
  useMeasureDraftEscape,
} from '@/components/workspace/useMeasureDraftEscape';
import { SheetList } from '@/components/workspace/SheetList';
import { DrawingScaleBadge, type IDrawingScale } from '@/components/workspace/DrawingScaleBadge';
import { DeleteMeasurementDialog } from '@/components/workspace/DeleteMeasurementDialog';
import { SheetTabs, type ISheetTab } from '@/components/workspace/SheetTabs';
import { TakeoffPanel, type TakeoffGeometry } from '@/components/workspace/TakeoffPanel';
import {
  SCALE_CALIBRATE_PERMISSION,
  TAKEOFF_EDIT_PERMISSION,
  takeoffAccess,
  type ITakeoffAccess,
} from '@/components/workspace/takeoff-access';
import type { NormalizedPoint } from '@/lib/viewer/coordinates';
import type { OverlayMeasurement } from '@/lib/viewer/measurement-overlay';
import { ScaleDraft, type ScaleDraftPhase } from '@/lib/viewer/scale-draft';
import {
  addSheetTab,
  closeSheetTab,
  openSheetTabs,
  parseSheetTabs,
  replaceSheetTab,
  serializeSheetTabs,
} from '@/lib/viewer/sheet-tabs';
import { spaceBelongsToControl, watchFocusSource } from '@/lib/viewer/spaceKey';
import { ToolController } from '@/lib/viewer/tool-controller';
import type { ToolMode } from '@/lib/viewer/tool-machine';
import { useDocumentBackend } from '@/components/viewer/useDocumentBackend';
import { EmptyState, ErrorState, InspectorSection, cx } from '@/components/ui';
import {
  IconChevronLeft,
  IconChevronRight,
  IconCursor,
  IconEye,
  IconEyeOff,
  IconHand,
  IconLayers,
  IconReset,
  IconZoomIn,
  IconZoomOut,
} from '@/components/ui/icons';
import { ToolButton, ToolDivider, ToolField } from '@/components/workspace/Toolbar';
import { CaptureHint, CompactBar, CompactHeader } from '@/components/workspace/CompactChrome';
import { WorkspaceShell } from '@/components/workspace/WorkspaceShell';
import { useCaptureOnPlan } from '@/components/workspace/useCaptureOnPlan';
import { useHasPermission } from '@/lib/session';
import { env } from '@/lib/env';
import { cadEnabled } from '@/lib/cad/access';
import { resolveSheetPosition } from '@/lib/cad/building3d-queries';
import { formatFloorTitle, formatFloorTitleFull } from '@/lib/cad/floor-title';
import { formatCadScale, formatScaleFromMmPerPt, NO_VALUE } from '@/lib/cad/view-format';
import { approvedPages, isViewApproved, readyDxfPages } from '@/lib/cad/sheet-results';
import { parseWorkspaceJob, sheetPosition } from '@/lib/cad/workspace-url';
import { errorMessage } from '@/lib/errors';
import { useCompact } from '@/lib/use-compact';
import { GEOMETRY_ISSUE_LABELS, geometryIssueOf } from '@/lib/geometry-issues';
import { REGIONS_FORMS, blockType, countOf, revisionTitle } from '@/lib/format';
import {
  useContentUrl,
  useCreateCalibration,
  useDocument,
  useProject,
  useRevision,
  useRegions,
  useArchiveTakeoffItem,
  useCreateMeasurement,
  useCreateTakeoffItem,
  useRenameTakeoffItem,
  useDeleteMeasurement,
  useFeatures,
  useMeasurements,
  useScaleCalibrations,
  useSheetQuantities,
  useSheets,
  useTakeoffItems,
  useUpdateMeasurement,
} from '@/lib/queries';
import { Camera } from '@/lib/viewer/camera';
import type { OverlayRegion } from '@/lib/viewer/overlay';
import { useWorkspaceStore, type LeftTab } from '@/store/workspace';

/**
 * Рабочая область: чертёж, распознанные области и их свойства.
 *
 * Что открыто — лист и выбранная область — живёт в адресе: ссылка на конкретный лист
 * должна работать. Всё остальное состояние эфемерно и лежит в небольшом хранилище.
 */

interface IPageProps {
  params: Promise<{ projectId: string }>;
}

const leftTabs = (
  takeoff: ITakeoffAccess,
  recognition: boolean,
): readonly { id: LeftTab; label: string; enabled: boolean; hint?: string }[] => [
  { id: 'documents', label: 'Листы', enabled: true },
  // Распознанные блоки - второстепенный просмотр: вкладка есть, только пока показ блоков включён.
  ...(recognition ? [{ id: 'recognition' as const, label: 'Распознавание', enabled: true }] : []),
  // Обмер — пилотная возможность: вкладка следует тому же флагу, что и сервер (ADR-0023).
  { id: 'takeoff', label: 'Обмеры', enabled: takeoff.enabled, hint: takeoff.hint },
];

const WorkspacePage = ({ params }: IPageProps) => {
  const { projectId } = use(params);
  const router = useRouter();
  const searchParams = useSearchParams();

  const revisionId = searchParams.get('revision');
  const pageParam = Number(searchParams.get('page') ?? '1');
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
  const setMode = useWorkspaceStore((state) => state.setMode);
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
  const activeTab: LeftTab = resolveLeftTab(leftTab, {
    takeoff: takeoff.enabled,
    recognition: overlayVisible,
  });
  // Режим (Листы | CAD) не зависит от левой вкладки: в CAD доступны те же вкладки, что в «Листах».
  const mode = resolveMode(storedMode, cadOn);
  // Без права на запись инструментов обмера нет; строки, измерения и их свойства видны.
  // Обмер и калибровка требуют точного указателя и клавиатуры: на узком экране только чтение (ADR-0069).
  const compact = useCompact();
  const canMeasure = useHasPermission(TAKEOFF_EDIT_PERMISSION) && !compact;
  const canCalibrate = useHasPermission(SCALE_CALIBRATE_PERMISSION) && !compact;
  const compactPane = useWorkspaceStore((state) => state.compactPane);
  const setCompactPane = useWorkspaceStore((state) => state.setCompactPane);
  // На узком экране инструментов нет: лист двигают пальцем, касание выбирает.
  const activeTool =
    compact || (tool === 'scale' && (!takeoff.enabled || !canCalibrate)) ? 'pointer' : tool;

  const camera = useMemo(() => new Camera(), []);
  useEffect(() => () => camera.dispose(), [camera]);

  const [zoomPercent, setZoomPercent] = useState(100);
  const [renderError, setRenderError] = useState<string | null>(null);
  const [regionSearch, setRegionSearch] = useState('');
  // Измерение, удаление которого ждёт подтверждения.
  const [deletingId, setDeletingId] = useState<string | null>(null);
  // Проверка или правка листа CAD и открытый раздел правой панели: ссылка со страницы проекта задаёт
  // раздел в `?side=` (например, «Проверить вид» - «Трассы», они в «Правке»).
  const sideParam = searchParams.get('side');
  const cadMode = useCadSideMode(sideParam);
  // Всё, что губит несохранённые параметры и высоты листа CAD, идёт через этот страж.
  const guardDrafts = cadMode.draftGuard.guard;

  const pages = sheets.data?.items ?? [];
  const pageIndex = Math.min(Math.max(pageParam - 1, 0), Math.max(pages.length - 1, 0));
  const sheet = pages[pageIndex] ?? null;

  // Открытые вкладки листов - в адресе рядом с активным листом: ссылка открывает тот же набор.
  const activePosition = pages.length > 0 ? pageIndex + 1 : null;
  const tabsParam = searchParams.get('tabs');
  const openTabs = useMemo(
    () => openSheetTabs(parseSheetTabs(tabsParam, pages.length), activePosition),
    [tabsParam, pages.length, activePosition],
  );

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

  // --- масштаб чертежа ---
  //
  // Черновик — императивный контроллер вне состояния React: точка под курсором меняется
  // на каждом движении мыши, и перерисовывать ей всю рабочую область нельзя.
  const sheetId = sheet?.id ?? null;
  const scaleDraft = useMemo(() => new ScaleDraft(), []);
  useEffect(() => () => scaleDraft.dispose(), [scaleDraft]);

  const [scaleError, setScaleError] = useState<string | null>(null);
  // В состояние React попадает только фаза и готовые точки — то есть два события на всю
  // калибровку, а не поток координат.
  const [draftPhase, setDraftPhase] = useState<ScaleDraftPhase>('idle');
  const [draftPoints, setDraftPoints] = useState<{
    a: NormalizedPoint;
    b: NormalizedPoint;
  } | null>(null);

  useEffect(() => {
    const seen = { phase: scaleDraft.getState().phase };
    return scaleDraft.subscribe((state) => {
      if (state.phase === seen.phase) return;
      seen.phase = state.phase;
      setDraftPhase(state.phase);
      setDraftPoints(state.a && state.b ? { a: state.a, b: state.b } : null);
      // Черновик сброшен — прежняя ошибка больше ни к чему не относится.
      if (state.phase === 'idle') setScaleError(null);
    });
  }, [scaleDraft]);

  const draftA = draftPoints?.a ?? null;
  const draftB = draftPoints?.b ?? null;

  // --- обмеры ---
  //
  // Контроллер инструментов — императивный, как камера и черновик масштаба: вершины
  // черновика меняются на каждом движении мыши (ADR-0004).
  const tools = useMemo(() => new ToolController('select'), []);
  useEffect(() => () => tools.dispose(), [tools]);
  useEffect(() => tools.setReadOnly(!canMeasure), [tools, canMeasure]);

  const [activeItemId, setActiveItemId] = useState<string | null>(null);
  const [selectedMeasurementId, setSelectedMeasurementId] = useState<string | null>(null);
  const [takeoffError, setTakeoffError] = useState<string | null>(null);
  const [toolMode, setToolMode] = useState<ToolMode>('select');

  // При выключенном пилоте запросы обмера не отправляются: сервер ответил бы отказом.
  const takeoffItems = useTakeoffItems(takeoff.enabled ? projectId : null);
  const measurements = useMeasurements(takeoff.enabled ? sheetId : null);
  const createItem = useCreateTakeoffItem(projectId);
  const archiveItem = useArchiveTakeoffItem(projectId);
  const renameItem = useRenameTakeoffItem(projectId);
  const createMeasurement = useCreateMeasurement(sheetId ?? '');
  const updateMeasurement = useUpdateMeasurement(sheetId ?? '');
  const removeMeasurement = useDeleteMeasurement(sheetId ?? '');

  // Выгрузка идёт по листу, а не по проекту: сложить измерения разных ревизий значило бы
  // посчитать одни и те же двери дважды (ADR-0019). Пустой лист выгружать незачем.
  const exportHref =
    takeoff.enabled && sheetId && (measurements.data?.length ?? 0) > 0
      ? `${env.apiBaseUrl}/api/v1/sheets/${sheetId}/takeoff-export.csv`
      : null;

  // Мемоизация не косметика: без неё новый массив на каждый рендер пересчитывал бы
  // слой измерений и счётчики строк.
  const items = useMemo(() => takeoffItems.data ?? [], [takeoffItems.data]);
  const activeItem = items.find((row) => row.id === activeItemId) ?? null;

  const overlayMeasurements = useMemo<OverlayMeasurement[]>(
    () =>
      (measurements.data ?? []).map((row) => ({
        id: row.id,
        geometryType: row.geometry_type,
        points: row.points.map(([x, y]) => ({ x: x ?? 0, y: y ?? 0 })),
        holes: (row.holes ?? []).map((ring) => ring.map(([x, y]) => ({ x: x ?? 0, y: y ?? 0 }))),
        colorKey: items.find((item) => item.id === row.takeoff_item_id)?.color_key ?? 'accent',
      })),
    [measurements.data, items],
  );

  // Сколько измерений у каждой строки на этом листе. Область явная — лист, а не проект:
  // сложить две ревизии значило бы посчитать одни и те же двери дважды (ADR-0019).
  const measurementCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const row of measurements.data ?? []) {
      counts[row.takeoff_item_id] = (counts[row.takeoff_item_id] ?? 0) + 1;
    }
    return counts;
  }, [measurements.data]);

  const selectedMeasurement =
    (measurements.data ?? []).find((row) => row.id === selectedMeasurementId) ?? null;

  // Величины считает сервер: число, посчитанное в браузере, невозможно ни проверить,
  // ни воспроизвести (ADR-0008).
  const quantities = useSheetQuantities(takeoff.enabled ? sheetId : null);

  const quantityByMeasurement = useMemo(() => {
    const map: Record<string, MeasurementQuantityRead> = {};
    for (const row of quantities.data?.measurements ?? []) map[row.measurement_id] = row;
    return map;
  }, [quantities.data]);

  const totalByItem = useMemo(() => {
    const map: Record<string, TakeoffItemQuantityRead> = {};
    for (const row of quantities.data?.totals ?? []) map[row.takeoff_item_id] = row;
    return map;
  }, [quantities.data]);

  const calibrations = useScaleCalibrations(takeoff.enabled ? sheetId : null);
  const defaultCalibration = calibrations.data?.find((item) => item.is_default) ?? null;
  const createCalibration = useCreateCalibration();

  // Предпросмотр считается по геометрии из отрисовщика: она совпадает с канонической
  // серверной (ADR-0016), а сохранённый коэффициент всё равно приходит от сервера.
  const geometryValue = useMemo(
    () => (geometry ? { displayWidthPt: geometry.width, displayHeightPt: geometry.height } : null),
    [geometry],
  );

  // Сохранение завершённой фигуры и правки вершины. Обработчики переустанавливаются на
  // каждый рендер, а контроллер переживает их все.
  useEffect(() => {
    tools.setHandlers({
      onCompleted: (shape) => {
        if (!sheetId) return;
        if (!activeItemId) {
          // Фигура нарисована, а положить её некуда. Молча забыть её нельзя: человек
          // увидел бы, что обмер просто исчез.
          setTakeoffError('Фигура не сохранена: строка обмера не выбрана.');
          return;
        }
        setTakeoffError(null);
        createMeasurement.mutate(
          {
            takeoffItemId: activeItemId,
            points: shape.points.map((point) => [point.x, point.y] as const),
          },
          { onError: (error) => setTakeoffError(describeTakeoffError(error)) },
        );
      },
      onVertexDragged: (drag) => {
        const source = (measurements.data ?? []).find((row) => row.id === drag.measurementId);
        if (!source) return;
        setTakeoffError(null);
        updateMeasurement.mutate(
          {
            measurementId: drag.measurementId,
            points: drag.points.map((point) => [point.x, point.y] as const),
            version: source.version,
          },
          { onError: (error) => setTakeoffError(describeTakeoffError(error)) },
        );
      },
    });
  }, [tools, sheetId, activeItemId, createMeasurement, updateMeasurement, measurements.data]);

  // Выбор измерения живёт в состоянии React, потому что его показывает инспектор.
  // Это одно событие на щелчок, а не поток координат.
  useEffect(
    () =>
      tools.subscribe((state) => {
        setSelectedMeasurementId(state.selectedId);
      }),
    [tools],
  );

  // «Выбор»: общий путь для кнопки панели и клавиши V.
  const activatePointerTool = useCallback(() => {
    setTool('pointer');
    setToolMode('select');
    tools.send({ type: 'setMode', mode: 'select' });
    scaleDraft.cancel();
    setScaleError(null);
  }, [tools, setTool, setToolMode, scaleDraft, setScaleError]);

  // Чем получен фокус - щелчком или клавиатурой: от этого зависит, чей пробел.
  useEffect(() => watchFocusSource(), []);

  // Клавиатура: Enter завершает, Backspace убирает вершину черновика, Delete — выбранное
  // сохранённое измерение, Esc отменяет. Delete живёт над машиной состояний намеренно:
  // удаление — запрос к серверу, а не переход черновика (UX_MEASUREMENT_WORKFLOW).
  useEffect(() => {
    const isTyping = (target: EventTarget | null) =>
      target instanceof HTMLElement &&
      (target.tagName === 'INPUT' ||
        target.tagName === 'TEXTAREA' ||
        target.tagName === 'SELECT' ||
        target.isContentEditable);

    const onKeyDown = (event: KeyboardEvent) => {
      if (isTyping(event.target)) return;

      // V — «Выбор», H — «Панорама»; по физической клавише, чтобы работало в русской раскладке.
      if (!event.ctrlKey && !event.metaKey && !event.altKey) {
        if (event.code === 'KeyV') {
          if (!event.repeat) activatePointerTool();
          return;
        }
        if (event.code === 'KeyH') {
          if (!event.repeat) setTool('pan');
          return;
        }
      }

      const state = tools.getState();
      const canDeleteSaved =
        canMeasure && state.selectedId !== null && state.points.length === 0 && state.drag === null;

      if (canDeleteSaved && (event.key === 'Delete' || event.key === 'Backspace')) {
        event.preventDefault();
        setDeletingId(state.selectedId);
        return;
      }

      if (event.key === 'Enter') tools.send({ type: 'finish' });
      if (event.key === 'Backspace') tools.send({ type: 'backspace' });
      if (event.key === 'Escape' && !event.defaultPrevented) tools.send({ type: 'cancel' });
      if (event.code === 'Space' && !spaceBelongsToControl(event.target)) {
        tools.send({ type: 'setPanOverride', pressed: true });
      }
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.code === 'Space') tools.send({ type: 'setPanOverride', pressed: false });
    };

    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('keyup', onKeyUp);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('keyup', onKeyUp);
    };
  }, [tools, setTool, activatePointerTool, canMeasure]);

  const confirmDelete = () => {
    if (deletingId === null) return;
    setTakeoffError(null);
    removeMeasurement.mutate(deletingId, {
      onSuccess: () => tools.send({ type: 'selectMeasurement', measurementId: null }),
      onError: (error) => setTakeoffError(describeTakeoffError(error)),
      onSettled: () => setDeletingId(null),
    });
  };

  // Esc отменяет черновик, не обращаясь к серверу.
  useEffect(() => {
    if (activeTool !== 'scale') return;

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      scaleDraft.cancel();
      setScaleError(null);
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [activeTool, scaleDraft]);

  // Смена листа обнуляет черновик: точки нормализованы к своему листу и на чужом
  // означали бы совсем другое место. Отмена императивная — состояние обновит подписка.
  useEffect(() => {
    scaleDraft.cancel();
  }, [sheetId, scaleDraft]);

  // То же самое для черновика обмера и выбранного измерения. Без этого начатая на одном
  // листе ломаная доживала до другого, и Enter сохранял её туда — с координатами первого
  // листа. Найдено живой приёмкой промта 02: измерение появлялось на чужом листе.
  useEffect(() => {
    tools.resetForSheetChange();
  }, [sheetId, tools]);

  const applyQuery = useCallback(
    (changes: Record<string, string | null>) => {
      const next = new URLSearchParams(searchParams.toString());
      for (const [key, value] of Object.entries(changes)) {
        if (value === null) next.delete(key);
        else next.set(key, value);
      }
      router.replace(`/projects/${projectId}/workspace?${next.toString()}`, { scroll: false });
    },
    [searchParams, router, projectId],
  );

  // Уход с листа (другая страница или ревизия) при несохранённом сначала спрашивает.
  const setQuery = useCallback(
    (changes: Record<string, string | null>) => {
      if (!leavesSheet(searchParams, changes)) applyQuery(changes);
      else guardDrafts(() => applyQuery(changes));
    },
    [searchParams, applyQuery, guardDrafts],
  );

  // Режим - в адресе: обновление страницы и ссылка открывают тот же экран. `mode` в адресе занят
  // видом CAD (план или 3D), поэтому параметр - `screen`. Хранилище читается напрямую: значение из
  // рендера устарело бы сразу после восстановления режима.
  const screenParam = searchParams.get('screen');
  const screenRestored = useRef(false);
  useEffect(() => {
    if (!screenRestored.current) {
      screenRestored.current = true;
      if (screenParam === 'cad') setMode('cad');
    }
    const wanted = useWorkspaceStore.getState().mode === 'cad' ? 'cad' : null;
    // Ссылки в CAD несут `tab=cad`: после ухода в «Листы» он вернул бы CAD при обновлении.
    if (screenParam !== wanted) {
      setQuery(wanted === null ? { screen: null, tab: null } : { screen: wanted });
    }
  }, [storedMode, screenParam, setMode, setQuery]);

  // Обычный переход заменяет активную вкладку, `newTab` (Ctrl + щелчок, средняя кнопка) - открывает
  // лист рядом с ней. Уже открытый лист только становится активным.
  const goToPage = (index: number, extra: Record<string, string | null> = {}, newTab = false) => {
    const clamped = Math.min(Math.max(index, 0), pages.length - 1);
    const next = clamped + 1;
    const tabs =
      activePosition === null
        ? [next]
        : newTab
          ? addSheetTab(openTabs, activePosition, next)
          : replaceSheetTab(openTabs, activePosition, next);
    setQuery({ page: String(next), tabs: serializeSheetTabs(tabs), region: null, ...extra });
  };

  // В CAD смена листа сбрасывает выбранное задание и вид: задание принадлежит листу.
  const sheetChangeReset = (): Record<string, string | null> =>
    mode === 'cad' ? { job: null, view: null } : {};

  const activateTab = (position: number) => {
    if (position === activePosition) return;
    setQuery({
      page: String(position),
      tabs: serializeSheetTabs(openTabs),
      region: null,
      ...sheetChangeReset(),
    });
  };

  const closeTab = (position: number) => {
    if (activePosition === null) return;
    const next = closeSheetTab(openTabs, activePosition, position);
    const changed = next.active !== activePosition;
    setQuery({
      page: String(next.active),
      tabs: serializeSheetTabs(next.tabs),
      ...(changed ? { region: null, ...sheetChangeReset() } : {}),
    });
  };

  // Этаж из колонки «Здание»: открывается лист этажа (ревизия, позиция листа, задание, вид).
  // Страница в адресе - позиция листа в ревизии; у чужой ревизии она берётся из её списка листов.
  const queryClient = useQueryClient();
  const openBuildingFloor = async (floor: CadBuilding3dFloorRead) => {
    const position =
      floor.revision_id === revisionId
        ? (sheetPosition(pages, floor.page_index) ?? floor.page_index + 1)
        : await resolveSheetPosition(queryClient, floor.revision_id, floor.page_index);
    setQuery({
      revision: floor.revision_id,
      // Вкладки - позиции листов своей ревизии: на чужой ревизии они значили бы другие листы.
      ...(floor.revision_id === revisionId ? {} : { tabs: null }),
      page: String(position),
      job: floor.job_id,
      view: String(floor.view),
      region: null,
    });
  };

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

  // Конвейер открытого листа: один запрос на бейдж в шапке и окно «Обработка листа».
  const pipeline = useWorkspaceCadPipeline({
    projectId,
    revisionId,
    pageIndex: sheetPageIndex,
    enabled: cadOn,
  });
  // Лист подписывается этажом по заголовку плана; нет заголовка - номером листа. Для списка листов
  // берётся тот же ответ конвейера, нового запроса нет.
  const floorTitleByPage = useMemo(
    () =>
      new Map(
        pipeline.sheets.flatMap((row) =>
          row.floor_title ? [[row.page_index, row.floor_title] as const] : [],
        ),
      ),
    [pipeline.sheets],
  );
  // Ярлык «CAD» в списке листов - из того же ответа конвейера: в нём все листы ревизии.
  const cadReadyPages = useMemo(() => readyDxfPages(pipeline.sheets), [pipeline.sheets]);
  const cadApprovedPages = useMemo(() => approvedPages(pipeline.sheets), [pipeline.sheets]);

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
    remarkParam: searchParams.get('remark'),
    groupParam: searchParams.get('group'),
    navigate: setQuery,
  });

  // Что взято с листов в расчёты TENDER: подписи, наложение и панель для листов без вида CAD.
  const sources = useWorkspaceSources({
    projectId,
    revisionId,
    pageIndex: sheetPageIndex,
    page: viewportSheet,
    camera,
    viewportSize,
  });
  const showSources =
    mode === 'sheets' &&
    !control &&
    activeTab !== 'takeoff' &&
    sources.active &&
    cad.painter === null &&
    !(overlayVisible && selectedRegion);

  // Решение по виду над чертежом. Листы КР в очередь не входят: их принимают по маскам.
  const monolithPages = cad.monolithSheetsByPageIndex;
  const approvalSheets = useMemo(
    () => pipeline.sheets.filter((row) => !monolithPages.has(row.page_index)),
    [pipeline.sheets, monolithPages],
  );
  const approval = useSheetApproval({
    sheets: approvalSheets,
    params: mode === 'cad' && !control ? cad.viewParams : null,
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
  const mask = cad.side.monolith;
  const remarks = cad.side.view?.remarks;
  const marking = mode === 'cad' && !control && (!!remarks?.marking || !!mask?.review?.drawing);
  useCaptureOnPlan(marking, !!remarks?.draft || !!mask?.review?.draft);
  const { sheet: pipelineSheet, startAutoZones, startingZones, zonesError } = pipeline;
  const autoZones = useMemo(
    () => autoZonesOf({ sheet: pipelineSheet, startAutoZones, startingZones, zonesError }),
    [pipelineSheet, startAutoZones, startingZones, zonesError],
  );
  const zonesWithAuto = useMemo(
    () => (sideZones ? { ...sideZones, autoZones } : null),
    [sideZones, autoZones],
  );

  // Проверка или правка: переключатель над чертежом, разделы справа и переходы из «Обработки листа».
  const editControls = useCadEditControls({
    mode: cadMode,
    side: cad.side,
    shown: mode === 'cad' && !control,
    approvalPending: approval?.pending ?? false,
    onLeave: () => {
      if (sideParam !== null) setQuery({ side: null });
    },
  });

  // Черновик обмера виден, пока план не закрыт 3D: только тогда Esc относится сначала к нему.
  const planCovered =
    mode === 'cad' && !cad.beside && !!(cad.mask3d || cad.floor3d || cad.floor3dPending);
  // Esc в открытом поверх чертежа списке листов закрывает список, а не отменяет черновик под ним.
  const listOpen = compact && compactPane === 'left';
  useMeasureDraftEscape(tools, !control && activeTab === 'takeoff' && !planCovered && !listOpen);

  const failure = renderError ?? errorCode ?? null;

  const sheetTabs: ISheetTab[] = openTabs.flatMap((position) => {
    const item = pages[position - 1];
    if (!item) return [];
    const title = floorTitleByPage.get(item.page_index);
    const source = sources.pages.get(item.page_index);
    return [
      {
        position,
        floorTitle: formatFloorTitle(title, '') || (source?.label ?? ''),
        fullTitle: formatFloorTitleFull(title) ?? source?.label ?? null,
        sheetLabel: `Лист ${item.page_label ?? item.page_index + 1}`,
      },
    ];
  });

  // Масштаб чертежа в углу листа. Первым - калибровка человека для обмера; без неё - масштаб вида CAD
  // этого листа (калибровка CAD или подбор движком по размерным цепочкам, ADR-0045). Надпись
  // «М 1:100» на чертеже портал не читает (ADR-0018).
  const cadScale =
    cad.side.view && cad.side.view.diagnostics.page_index === sheet?.page_index
      ? cad.side.view.diagnostics.scale
      : null;
  const cadScaleText = cadScale ? formatCadScale(cadScale) : NO_VALUE;
  const drawingScale: IDrawingScale = defaultCalibration
    ? {
        text: formatScaleFromMmPerPt(Number(defaultCalibration.mm_per_pt)),
        source: 'калибровка листа',
        zoomPercent,
      }
    : cadScale && cadScaleText !== NO_VALUE
      ? {
          text: cadScaleText,
          source: cadScale.source
            ? 'калибровка CAD'
            : cadScale.passed && cadScale.hold_reasons.length === 0
              ? 'CAD по размерам'
              : 'CAD по размерам, не подтверждён',
          zoomPercent,
        }
      : { text: null, source: null, zoomPercent };

  const documentTitle = openedDocument.data?.display_name ?? revision.data?.source_filename ?? '…';
  const sheetCaption = sheet ? `Лист ${sheet.page_label ?? sheet.page_index + 1}` : '…';
  const modeSwitch = cadOn ? (
    <WorkspaceModeSwitch mode={mode} onChange={(next) => guardDrafts(() => setMode(next))} />
  ) : null;
  // Одна панель «Данные с листа» на оба режима: в CAD она заменяет приглашение преобразовать.
  const sourceSheetPanel = sources.active ? (
    <SourceSheetPanel
      projectId={projectId}
      panel={sources.panel}
      // Без флага `cad.export` страницы здания нет - ссылки на 3D вели бы в никуда.
      views={cadOn ? sources.sheet?.views : undefined}
    />
  ) : null;
  const pipelineBadge = (
    <WorkspacePipelineBadge
      pipeline={pipeline}
      cadOn={cadOn}
      convert={cad.side.convert}
      openablePanels={openablePanels(cad)}
      onOpenPanel={editControls.openPanel}
      canEdit={cadMode.canEdit}
      monolith={cad.side.monolith?.sheet ?? null}
      sources={sources.sheet}
    />
  );

  return (
    <>
      <div className="flex min-h-0 flex-1 flex-col">
        <WorkspaceShell
          tabs={
            compact ? (
              <CompactHeader
                projectId={projectId}
                title={
                  sheetTabs.find((tab) => tab.position === activePosition)?.floorTitle ||
                  sheetCaption
                }
                documentTitle={documentTitle}
              >
                {modeSwitch}
                {pipelineBadge}
              </CompactHeader>
            ) : (
              <>
                <div className="flex min-w-0 items-center gap-[var(--s-3)] border-r border-border px-[var(--s-5)] text-xs text-muted">
                  <Link href="/projects" className="transition-colors hover:text-text">
                    Проекты
                  </Link>
                  <span aria-hidden="true" className="opacity-60">
                    /
                  </span>
                  <Link
                    href={`/projects/${projectId}`}
                    className="max-w-[180px] truncate text-text transition-colors hover:text-accent"
                  >
                    {project.data?.name ?? '…'}
                  </Link>
                  <span aria-hidden="true" className="opacity-60">
                    /
                  </span>
                  <span
                    className="max-w-[240px] truncate text-text"
                    title={
                      revision.data
                        ? `${openedDocument.data?.display_name ?? revision.data.source_filename} · ревизия ${revisionTitle(revision.data)}`
                        : undefined
                    }
                  >
                    {openedDocument.data?.display_name ?? revision.data?.source_filename ?? '…'}
                  </span>
                  {revision.data && (
                    <span className="flex-none text-muted">
                      ревизия {revisionTitle(revision.data)}
                    </span>
                  )}
                </div>

                <SheetTabs
                  tabs={sheetTabs}
                  active={activePosition}
                  onActivate={activateTab}
                  onClose={closeTab}
                />

                {/* CAD без флага `cad.export` не показывается вовсе (ADR-0036). */}
                {modeSwitch && (
                  <div className="flex shrink-0 items-center px-[var(--s-4)]">{modeSwitch}</div>
                )}
                <div className="flex items-center px-[var(--s-5)]">{pipelineBadge}</div>
              </>
            )
          }
          toolbar={
            compact ? (
              <CompactBar
                position={activePosition}
                total={pages.length}
                pane={compactPane}
                onPane={setCompactPane}
                rightLabel={mode === 'cad' ? 'Проверка' : showSources ? 'Данные' : 'Свойства'}
                onPrevious={() => goToPage(pageIndex - 1, sheetChangeReset())}
                onNext={() => goToPage(pageIndex + 1, sheetChangeReset())}
                onFit={() => viewportSheet && camera.fitPage(viewportSheet, viewportSize())}
                onOpen3d={mode === 'sheets' ? (cad.openMask3d ?? null) : null}
              />
            ) : (
              <>
                <ToolButton
                  label="Выбор"
                  hint="V — выбрать измерение на чертеже"
                  active={activeTool === 'pointer' && toolMode === 'select'}
                  onClick={activatePointerTool}
                >
                  <IconCursor width={16} height={16} />
                </ToolButton>
                <ToolButton
                  label="Панорама"
                  hint="H; пробел или средняя кнопка с перетаскиванием; Shift и Alt с колесом"
                  active={activeTool === 'pan'}
                  onClick={() => setTool('pan')}
                >
                  <IconHand width={16} height={16} />
                </ToolButton>

                <ToolDivider />

                {mode === 'sheets' && cad.openMask3d && (
                  <ToolButton
                    wide
                    label="3D листа"
                    hint="Открыть маски КР в 3D"
                    onClick={cad.openMask3d}
                  >
                    3D листа
                  </ToolButton>
                )}
                <ToolButton
                  label="Предыдущий лист"
                  disabled={pageIndex === 0}
                  onClick={() => goToPage(pageIndex - 1, sheetChangeReset())}
                >
                  <IconChevronLeft width={16} height={16} />
                </ToolButton>
                <ToolField
                  label="Номер листа"
                  value={pages.length > 0 ? pageIndex + 1 : '—'}
                  suffix={`/ ${pages.length || '—'}`}
                />
                <ToolButton
                  label="Следующий лист"
                  disabled={pageIndex >= pages.length - 1}
                  onClick={() => goToPage(pageIndex + 1, sheetChangeReset())}
                >
                  <IconChevronRight width={16} height={16} />
                </ToolButton>

                <ToolDivider />

                <ToolButton label="Уменьшить" onClick={() => camera.zoomOut(viewportSize())}>
                  <IconZoomOut width={16} height={16} />
                </ToolButton>
                <ToolField label="Масштаб вида" value={`${zoomPercent} %`} />
                <ToolButton label="Увеличить" onClick={() => camera.zoomIn(viewportSize())}>
                  <IconZoomIn width={16} height={16} />
                </ToolButton>
                <ToolButton
                  label="По ширине"
                  wide
                  onClick={() => viewportSheet && camera.fitWidth(viewportSheet, viewportSize())}
                >
                  По ширине
                </ToolButton>
                <ToolButton
                  label="Целиком"
                  wide
                  onClick={() => viewportSheet && camera.fitPage(viewportSheet, viewportSize())}
                >
                  Целиком
                </ToolButton>

                <ToolDivider />

                <ToolButton
                  label={
                    overlayVisible ? 'Скрыть распознанные блоки' : 'Показать распознанные блоки'
                  }
                  wide
                  active={overlayVisible}
                  onClick={toggleOverlay}
                >
                  <IconLayers width={16} height={16} />
                  Распознавание
                </ToolButton>
                {canCalibrate && (
                  <ToolButton
                    label="Масштаб"
                    hint={takeoff.hint ?? 'два щелчка по известному размеру; Esc — отмена'}
                    wide
                    active={activeTool === 'scale'}
                    disabled={!sheetId || !takeoff.enabled}
                    onClick={() => {
                      scaleDraft.cancel();
                      setScaleError(null);
                      setTool(activeTool === 'scale' ? 'pointer' : 'scale');
                    }}
                  >
                    Масштаб
                  </ToolButton>
                )}
                {canMeasure && <ToolDivider />}

                {(canMeasure
                  ? ([
                      ['count', 'Счёт', 'метки по одной'],
                      ['line', 'Линия', 'два щелчка'],
                      ['polyline', 'Ломаная', 'Enter — завершить'],
                      ['polygon', 'Площадь', 'Enter — завершить'],
                    ] as const)
                  : []
                ).map(([mode, label, hint]) => (
                  <ToolButton
                    key={mode}
                    label={label}
                    // Когда подходящей строки нет, подсказка обещает её, а не требует.
                    hint={
                      takeoff.hint ??
                      (activeItem?.geometry_type === mode
                        ? hint
                        : `${hint}; строка «${label}» заведётся сама`)
                    }
                    wide
                    active={toolMode === mode}
                    // Пока строка заводится, вторая кнопка завела бы вторую строку.
                    disabled={!sheetId || !takeoff.enabled || createItem.isPending}
                    onClick={() => {
                      setTakeoffError(null);
                      // Рисование идёт только при открытой вкладке обмеров: с вкладки «Листы»
                      // заводилась пустая строка, а щелчки по чертежу ничего не рисовали.
                      setLeftTab('takeoff');

                      // Инструмент рисует только в строку своего типа: площадь в строке
                      // «Двери» нечем измерить — там считают штуки (ADR-0019). Раньше
                      // несовпадение было отказом с объяснением, и на каждую строку
                      // приходился круг через левую панель. Теперь строка заводится сама,
                      // а имя ей портал придумывает и человек переименовывает на месте.
                      if (activeItem?.geometry_type === mode) {
                        const next: ToolMode = toolMode === mode ? 'select' : mode;
                        setToolMode(next);
                        tools.send({ type: 'setMode', mode: next });
                        return;
                      }

                      createItem.mutate(
                        { geometryType: mode },
                        {
                          onSuccess: (created) => {
                            setActiveItemId(created.id);
                            setToolMode(mode);
                            tools.send({ type: 'setMode', mode });
                          },
                          onError: (error) => setTakeoffError(describeTakeoffError(error)),
                        },
                      );
                    }}
                  >
                    {label}
                  </ToolButton>
                ))}

                <span className="flex-1" />

                <ToolButton
                  label="Сбросить вид"
                  onClick={() => viewportSheet && camera.reset(viewportSheet, viewportSize())}
                >
                  <IconReset width={16} height={16} />
                </ToolButton>
              </>
            )
          }
          leftTitle={project.data?.name ?? '…'}
          left={
            <>
              {/* Левая панель в режимах «Листы» и CAD одна и та же. */}
              <div
                role="tablist"
                aria-label="Разделы панели"
                className="scroll-area flex overflow-x-auto border-b border-border"
              >
                {leftTabs(takeoff, overlayVisible).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={activeTab === tab.id}
                    disabled={!tab.enabled}
                    title={tab.hint ? `${tab.label} — ${tab.hint}` : tab.label}
                    onClick={() => tab.enabled && setLeftTab(tab.id)}
                    className={cx(
                      'flex-1 border-r border-border px-[var(--s-3)] py-[var(--s-3)] text-xs whitespace-nowrap transition-colors last:border-r-0',
                      activeTab === tab.id
                        ? 'text-text shadow-[inset_0_-2px_0_var(--accent)]'
                        : 'text-muted',
                      tab.enabled ? 'hover:text-text' : 'cursor-not-allowed opacity-40',
                    )}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              <div className="min-h-0 flex-1 overflow-auto overscroll-contain">
                {activeTab === 'documents' && (
                  <SheetList
                    pages={pages.map((item) => {
                      const monolith = cad.monolithSheetsByPageIndex.get(item.page_index) ?? null;
                      const source = sources.pages.get(item.page_index);
                      return {
                        id: item.id,
                        index: item.page_index,
                        label: item.page_label,
                        floorTitle: floorTitleByPage.get(item.page_index) ?? null,
                        title: item.title ?? null,
                        source: source ? { caption: source.label, badges: source.badges } : null,
                        regionCount: item.region_count,
                        cad: cadReadyPages.has(item.page_index),
                        approved: cadApprovedPages.has(item.page_index),
                        monolith: monolith
                          ? { status: monolith.mask_status, hasMasks: monolith.has_masks }
                          : null,
                      };
                    })}
                    activeIndex={pageIndex}
                    onSelect={(index, newTab) => {
                      goToPage(index, sheetChangeReset(), newTab);
                      // Список лежит поверх чертежа: выбранный лист иначе не увидеть.
                      setCompactPane(null);
                    }}
                  />
                )}

                {activeTab === 'recognition' && (
                  <RecognitionPanel
                    counts={counts}
                    hiddenTypes={hiddenTypes}
                    onToggleType={toggleType}
                    regions={regions.data?.items ?? []}
                    search={regionSearch}
                    onSearch={setRegionSearch}
                    selectedId={selectedRegionId}
                    onSelect={(id) => setQuery({ region: id })}
                  />
                )}

                {activeTab === 'takeoff' && (
                  <TakeoffPanel
                    exportHref={exportHref}
                    items={items}
                    activeItemId={activeItemId}
                    counts={measurementCounts}
                    totals={totalByItem}
                    canEdit={canMeasure}
                    pending={createItem.isPending}
                    onSelect={(id) => {
                      // Начатая фигура ждёт широкого экрана и своей строки: другая строка её стёрла бы.
                      if (tools.holdsDraft()) return;
                      setActiveItemId(id);
                      // Смена строки сбрасывает инструмент: тип новой может не совпасть.
                      setToolMode('select');
                      tools.send({ type: 'setMode', mode: 'select' });
                    }}
                    onRename={(itemId, name) => {
                      setTakeoffError(null);
                      renameItem.mutate(
                        { itemId, name },
                        { onError: (error) => setTakeoffError(describeTakeoffError(error)) },
                      );
                    }}
                    onCreate={(name, geometryType: TakeoffGeometry) => {
                      setTakeoffError(null);
                      createItem.mutate(
                        { name, geometryType },
                        {
                          onSuccess: (created) => setActiveItemId(created.id),
                          onError: (error) => setTakeoffError(describeTakeoffError(error)),
                        },
                      );
                    }}
                    onArchive={(id) => {
                      archiveItem.mutate(id);
                      if (id !== activeItemId) return;
                      // Вместе со строкой гаснет и инструмент: иначе кнопка осталась бы
                      // нажатой, а рисовать было бы некуда.
                      setActiveItemId(null);
                      setToolMode('select');
                      tools.send({ type: 'setMode', mode: 'select' });
                    }}
                  />
                )}
              </div>
            </>
          }
          center={
            <ViewportArea
              revisionId={revisionId}
              failure={failure}
              loading={loading || content.isPending}
              contentError={content.isError}
              projectId={projectId}
              onRetry={() => void content.refetch()}
              top={
                // Под чертежом открыта панель: на телефоне строка над ним оставила бы ему полоску.
                <div
                  className={cx('contents', compact && compactPane === 'right' && 'max-sm:hidden')}
                >
                  {control?.top ??
                    (mode === 'cad' && cad.bar ? (
                      <WorkspaceCadBar
                        {...cad.bar}
                        approval={approval && { ...approval, canApprove: cadMode.allowed }}
                        editMode={editControls.toggle}
                        approved={isViewApproved(
                          pipeline.sheet,
                          cad.bar.diagnostics?.job_id ?? null,
                          cad.bar.view,
                        )}
                      />
                    ) : // У листа без вида CAD строки над чертежом нет, а зоны на нём править можно.
                    editControls.toggle ? (
                      <div className="relative flex-none border-b border-border bg-surface px-[var(--s-5)] py-[var(--s-3)]">
                        <EditModeToggle {...editControls.toggle} />
                      </div>
                    ) : null)}
                </div>
              }
            >
              <CanvasPanes
                beside={cad.beside}
                scene={
                  control || mode !== 'cad' ? null : cad.mask3d ? (
                    <MaskSheet3dLazy
                      key={`${cad.mask3d.latestJob?.job_id}:${cad.mask3d.sheet.id}`}
                      projectId={projectId}
                      state={cad.mask3d}
                    />
                  ) : cad.floor3d || cad.floor3dPending ? (
                    <CadFloor3dOverlay
                      projectId={projectId}
                      params={cad.floor3d?.params ?? null}
                      link={cad.floor3d?.link ?? null}
                      compact={cad.beside}
                      onSelectFloor={(floor) => void openBuildingFloor(floor)}
                      onExit={() => cad.floor3dPending?.onExit()}
                    />
                  ) : null
                }
              >
                <DrawingViewport
                  backend={backend}
                  documentKey={revisionId}
                  sheet={viewportSheet}
                  regions={overlayRegions}
                  hiddenTypes={hiddenTypes}
                  overlayVisible={!control && overlayVisible}
                  selectedId={selectedRegionId}
                  onSelect={(id) => setQuery({ region: id })}
                  camera={camera}
                  tool={control && activeTool === 'scale' ? 'pointer' : activeTool}
                  scaleDraft={control ? null : scaleDraft}
                  measurements={control ? [] : overlayMeasurements}
                  tools={!control && activeTab === 'takeoff' ? tools : null}
                  extraPainter={control ? control.painter : (cad.painter ?? sources.painter)}
                  pageOpacity={control ? 1 : cad.pageOpacity}
                  shared={!control && mode === 'cad' && cad.beside}
                  compact={compact}
                  onViewChange={(state) => setZoomPercent(Math.round(state.scale * 100))}
                  onError={setRenderError}
                />
                {viewportSheet && <DrawingScaleBadge scale={drawingScale} />}
                {!control && cad.capture && <CadRemarkCapture {...cad.capture} />}
                {compact && marking && (
                  <CaptureHint
                    onCancel={() => {
                      remarks?.onMarkingChange(false);
                      if (mask?.review?.drawing) mask.review.cancelFrame();
                    }}
                  />
                )}
                {viewportSheet && mask?.review?.draft && (
                  <MaskFramePopover
                    key={`${projectId}:${revisionId}:${viewportSheet.pageIndex}`}
                    camera={camera}
                    page={viewportSheet}
                    rect={mask.review.draft}
                    number={(mask.sheet.review_frames?.length ?? 0) + 1}
                    busy={mask.updating}
                    error={mask.updateError}
                    issue={mask.review.frameIssue}
                    rechecking={mask.review.rechecking}
                    hidden={
                      mode !== 'cad' ||
                      !!control ||
                      (!cad.beside && (!!cad.mask3d || !!cad.floor3d || !!cad.floor3dPending))
                    }
                    onSave={mask.review.saveFrame}
                    onCancel={mask.review.cancelFrame}
                  />
                )}
                {!control && cad.zoneCapture && <CadZoneCapture {...cad.zoneCapture} />}
                {!control && cad.styleCapture && <CadStyleCapture {...cad.styleCapture} />}
                {!control && cad.zoneEdit && (
                  <CadZoneEdit key={cad.zoneEdit.zoneId} {...cad.zoneEdit} />
                )}
                {!control && cad.zoneSplit && (
                  <CadZoneSplit key={cad.zoneSplit.zoneId} {...cad.zoneSplit} />
                )}
                {!control && cad.constructionPicker && (
                  <CadConstructionPicker
                    {...cad.constructionPicker}
                    disabled={activeTool === 'scale'}
                    // Панорама точек не ставит: щелчок с ней выбирает, как и без обмера.
                    tools={activeTool === 'pointer' && activeTab === 'takeoff' ? tools : null}
                  />
                )}
                {!control && cad.tenderPicker && (
                  <CadTenderPicker {...cad.tenderPicker} disabled={activeTool === 'scale'} />
                )}
                {!control &&
                  !cad.tenderPicker &&
                  cad.painter === null &&
                  activeTool !== 'scale' &&
                  // Во время рисования обмера щелчок ставит вершину, а не выбирает отметку.
                  (activeTab !== 'takeoff' || toolMode === 'select') &&
                  sources.picker && <CadTenderPicker {...sources.picker} />}
                {canCalibrate && draftPhase === 'complete' && draftA && draftB && sheetId && (
                  <div className="absolute top-[var(--s-4)] left-[var(--s-4)] z-10">
                    <ScaleDialog
                      pointA={draftA}
                      pointB={draftB}
                      geometry={geometryValue}
                      pending={createCalibration.isPending}
                      error={scaleError}
                      onCancel={() => {
                        scaleDraft.cancel();
                        setScaleError(null);
                      }}
                      onConfirm={(value, unit) => {
                        setScaleError(null);
                        createCalibration.mutate(
                          {
                            sheetId,
                            pointA: [draftA.x, draftA.y],
                            pointB: [draftB.x, draftB.y],
                            knownDistance: value,
                            unit,
                          },
                          {
                            onSuccess: () => {
                              scaleDraft.cancel();
                              setTool('pointer');
                            },
                            onError: (error) => setScaleError(describeScaleError(error)),
                          },
                        );
                      }}
                    />
                  </div>
                )}
              </CanvasPanes>
            </ViewportArea>
          }
          rightTitle={
            activeTab === 'takeoff'
              ? 'Свойства измерения'
              : mode === 'cad'
                ? 'CAD'
                : showSources
                  ? 'Данные с листа'
                  : 'Свойства области'
          }
          right={
            <div
              className={cx(
                'flex min-h-0 flex-1 flex-col overflow-auto overscroll-contain',
                mode !== 'cad' && 'gap-[var(--s-5)] p-[var(--s-4)]',
              )}
            >
              {control ? (
                control.side
              ) : mode === 'cad' ? (
                <>
                  {overlayVisible && selectedRegion && (
                    <div className="flex-none border-b border-border p-[var(--s-4)]">
                      <div className="mb-[var(--s-3)] flex items-center justify-between gap-[var(--s-3)]">
                        <span className="text-xs font-medium text-muted">Свойства блока</span>
                        <button
                          type="button"
                          aria-label="Закрыть свойства блока"
                          onClick={() => setQuery({ region: null })}
                          className="min-h-[32px] rounded-[var(--radius-sm)] border border-border px-[var(--s-3)] text-xs text-muted transition-colors duration-[var(--dur-fast)] hover:text-text"
                        >
                          Закрыть
                        </button>
                      </div>
                      <RegionInspector
                        region={selectedRegion}
                        sheetLabel={sheetLabel(sheet, pages.length)}
                      />
                    </div>
                  )}
                  <WorkspaceCadSide
                    {...cad.side}
                    zones={zonesWithAuto}
                    jobs={cad.left}
                    sideTab={editControls.sideTab}
                    onSideTabChange={editControls.onSideTabChange}
                    edit={editControls.side}
                    sourcePanel={sourceSheetPanel}
                  />
                </>
              ) : activeTab === 'takeoff' ? (
                <MeasurementInspector
                  measurement={selectedMeasurement}
                  item={
                    items.find((row) => row.id === selectedMeasurement?.takeoff_item_id) ?? null
                  }
                  calibration={
                    (calibrations.data ?? []).find(
                      (row) => row.id === selectedMeasurement?.scale_calibration_id,
                    ) ?? null
                  }
                  quantity={
                    selectedMeasurement
                      ? (quantityByMeasurement[selectedMeasurement.id] ?? null)
                      : null
                  }
                  sheetLabel={sheet?.page_label ?? null}
                  canEdit={canMeasure}
                  onDelete={setDeletingId}
                />
              ) : overlayVisible && selectedRegion ? (
                <RegionInspector
                  region={selectedRegion}
                  sheetLabel={sheetLabel(sheet, pages.length)}
                />
              ) : showSources ? (
                sourceSheetPanel
              ) : (
                <InspectorSection title="Ничего не выбрано">
                  <p className="text-xs text-muted">
                    Выберите область на чертеже — здесь появятся её идентификатор, тип, координаты и
                    распознанный текст.
                  </p>
                </InspectorSection>
              )}
            </div>
          }
          status={
            <>
              <span className="tabular">
                Лист {pages.length > 0 ? pageIndex + 1 : '—'} / {pages.length || '—'}
              </span>
              <span className="tabular">Масштаб вида {zoomPercent} %</span>
              {/* Масштаб задаётся вручную и только вручную: надпись «М 1:100» на чертеже
                  портал читать не имеет права (ADR-0018). */}
              <span>
                Масштаб чертежа:{' '}
                {defaultCalibration ? (
                  <span className="tabular">
                    {formatScaleFromMmPerPt(Number(defaultCalibration.mm_per_pt))}
                  </span>
                ) : (
                  'Не задан'
                )}
              </span>
              {takeoffError && (
                <span role="alert" className="text-danger">
                  {takeoffError}
                </span>
              )}
              <span className="ml-auto flex gap-[var(--s-6)]">
                <span className="tabular">
                  {countOf(regions.data?.total ?? 0, REGIONS_FORMS)} на листе
                </span>
                <span>рендер: {backend?.name ?? 'не подключён'}</span>
                {sheet?.width_px && (
                  <span className="tabular">
                    {sheet.width_px} × {sheet.height_px} px
                  </span>
                )}
              </span>
            </>
          }
        />
      </div>
      <DeleteMeasurementDialog
        open={deletingId !== null}
        busy={removeMeasurement.isPending}
        onClose={() => setDeletingId(null)}
        onConfirm={confirmDelete}
      />
    </>
  );
};

/* ------------------------------------------------------------------ вспомогательное */

const viewportSize = () => {
  const element = document.querySelector('[data-testid="viewport"]');
  return element
    ? { width: element.clientWidth, height: element.clientHeight }
    : { width: 1200, height: 800 };
};

const sheetLabel = (
  sheet: { page_index: number; page_label: string | null } | null,
  total: number,
): string => (sheet ? `${sheet.page_label ?? sheet.page_index + 1} из ${total}` : '—');

/**
 * Понятное сообщение по коду доменной ошибки.
 *
 * Портал показывает причину, а не «что-то пошло не так»: у калибровки причин отказа
 * ровно несколько, и каждая означает разное действие пользователя.
 */
const describeScaleError = (error: unknown): string => {
  const code =
    typeof error === 'object' && error !== null && 'detail' in error
      ? ((error as { detail?: { code?: string } }).detail?.code ?? '')
      : '';

  switch (code) {
    case 'SCALE_SEGMENT_TOO_SHORT':
      return 'Отрезок слишком короткий — поставьте точки дальше друг от друга.';
    case 'SCALE_GEOMETRY_REQUIRED':
      return 'Геометрия страницы ещё не извлечена: масштаб пока не к чему привязать.';
    case 'PERMISSION_DENIED':
      return 'Недостаточно прав, чтобы задать масштаб.';
    case 'NOT_FOUND':
      return 'Лист не найден.';
    default:
      return 'Не удалось сохранить масштаб. Попробуйте ещё раз.';
  }
};

/** Понятное сообщение по коду доменной ошибки обмера. */
const describeTakeoffError = (error: unknown): string => {
  const code =
    typeof error === 'object' && error !== null && 'detail' in error
      ? ((error as { detail?: { code?: string } }).detail?.code ?? '')
      : '';

  switch (code) {
    case 'MEASUREMENT_VERSION_CONFLICT':
      return 'Измерение изменил кто-то другой. Обновите лист и повторите правку.';
    case 'VALIDATION_FAILED':
      return 'Геометрия не подходит выбранной строке обмера.';
    case 'GEOMETRY_INVALID': {
      // Контур не сохранён: площади у такой фигуры нет. Сказать, что именно не так, — иначе
      // непонятно, какую вершину двигать.
      const issue = geometryIssueOf(error);
      return `Контур не сохранён: ${issue ? GEOMETRY_ISSUE_LABELS[issue] : 'он не годится для площади'}.`;
    }
    case 'TAKEOFF_NAME_TAKEN':
      return 'Строка с таким названием в проекте уже есть — в том числе в архиве.';
    case 'PERMISSION_DENIED':
      return 'Недостаточно прав для обмера.';
    case 'NOT_FOUND':
      return 'Строка обмера или лист не найдены.';
    default:
      return 'Не удалось сохранить обмер. Попробуйте ещё раз.';
  }
};

const toOverlayRegions = (regions: readonly RegionRead[]): OverlayRegion[] =>
  regions
    .filter((region) => region.coords_norm.length === 4)
    .map((region) => ({
      id: region.id,
      blockType: region.block_type,
      shapeType: region.shape_type,
      coords: [
        region.coords_norm[0] ?? 0,
        region.coords_norm[1] ?? 0,
        region.coords_norm[2] ?? 0,
        region.coords_norm[3] ?? 0,
      ] as const,
      polygon:
        region.polygon_points?.map(
          (point) => [point[0] ?? 0, point[1] ?? 0] as readonly [number, number],
        ) ?? null,
    }));

const countByType = (regions: readonly RegionRead[]): Record<string, number> => {
  const counts: Record<string, number> = {};
  for (const region of regions) {
    counts[region.block_type] = (counts[region.block_type] ?? 0) + 1;
  }
  return counts;
};

/* ---------------------------------------------------------------------- состояния */

interface IViewportAreaProps {
  revisionId: string | null;
  failure: string | null;
  loading: boolean;
  contentError: boolean;
  projectId: string;
  onRetry: () => void;
  /** Строка над холстом (вкладка CAD); холст остаётся один. */
  top?: React.ReactNode;
  children: React.ReactNode;
}

const ViewportArea = ({
  revisionId,
  failure,
  loading,
  contentError,
  projectId,
  onRetry,
  top = null,
  children,
}: IViewportAreaProps) => {
  if (!revisionId) {
    return (
      <div className="grid h-full place-items-center p-[var(--s-7)]">
        <EmptyState
          title="Ревизия не выбрана"
          description="Откройте рабочую область из карточки проекта — она передаст сюда готовый документ."
          action={
            <Link
              href={`/projects/${projectId}`}
              className="text-sm text-accent underline underline-offset-4"
            >
              К карточке проекта
            </Link>
          }
        />
      </div>
    );
  }

  if (contentError || failure) {
    return (
      <div className="grid h-full place-items-center p-[var(--s-7)]">
        <ErrorState
          title="Документ не открылся"
          code={failure}
          description={failure ? errorMessage(failure) : 'Файл ревизии недоступен в хранилище.'}
          onRetry={onRetry}
        />
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      {top}
      <div className="relative min-h-0 flex-1">
        {children}
        {loading && (
          <div className="pointer-events-none absolute inset-0 grid place-items-center">
            <span className="rounded-[var(--radius-sm)] bg-surface px-[var(--s-5)] py-[var(--s-3)] text-xs text-muted">
              Открываем документ…
            </span>
          </div>
        )}
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------- левая панель */

interface IRecognitionPanelProps {
  counts: Record<string, number>;
  hiddenTypes: ReadonlySet<string>;
  onToggleType: (type: string) => void;
  regions: readonly RegionRead[];
  search: string;
  onSearch: (value: string) => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
}

const RecognitionPanel = ({
  counts,
  hiddenTypes,
  onToggleType,
  regions,
  search,
  onSearch,
  selectedId,
  onSelect,
}: IRecognitionPanelProps) => {
  // Распознавание — необязательный слой: у обычного PDF разметки нет и не должно быть.
  // Это не ошибка и не повод требовать распознанный пакет, поэтому вместо пустых
  // фильтров показываем одно честное объяснение.
  if (regions.length === 0) {
    return (
      <p className="px-[var(--s-4)] py-[var(--s-5)] text-xs text-muted">
        Для этого PDF нет импортированной разметки распознавания. Просмотр и ручной обмер работают и
        без неё.
      </p>
    );
  }

  const query = search.trim().toLowerCase();
  const filtered = query
    ? regions.filter(
        (region) =>
          region.external_block_id.toLowerCase().includes(query) ||
          region.block_type.toLowerCase().includes(query),
      )
    : regions;

  return (
    <div className="flex flex-col">
      <p className="px-[var(--s-4)] pt-[var(--s-4)] pb-[var(--s-2)] text-micro tracking-[0.06em] text-muted uppercase">
        Типы областей
      </p>

      <div className="flex flex-col gap-[var(--s-2)] px-[var(--s-4)] pb-[var(--s-4)]">
        {Object.entries(counts).map(([type, count]) => {
          const hidden = hiddenTypes.has(type);
          const Icon = hidden ? IconEyeOff : IconEye;

          return (
            <button
              key={type}
              type="button"
              onClick={() => onToggleType(type)}
              aria-pressed={!hidden}
              className={cx(
                'flex items-center gap-[var(--s-3)] text-xs transition-opacity',
                hidden && 'opacity-45',
              )}
            >
              <span
                aria-hidden="true"
                className="h-[11px] w-[11px] flex-none rounded-[3px] border-[1.5px]"
                style={{
                  borderColor: `var(--region-${type})`,
                  background: `var(--region-${type})`,
                }}
              />
              <span className="flex-1 text-left">{blockType(type)}</span>
              <span className="tabular text-micro text-muted">{count}</span>
              <Icon width={13} height={13} className="text-muted" />
            </button>
          );
        })}
      </div>

      <div className="px-[var(--s-4)] pb-[var(--s-3)]">
        <input
          value={search}
          onChange={(event) => onSearch(event.target.value)}
          placeholder="Поиск по block_id"
          aria-label="Поиск области"
          className="h-[var(--h-ctl-ws)] w-full rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-4)] text-xs"
        />
      </div>

      <div className="flex flex-col">
        {filtered.map((region) => (
          <button
            key={region.id}
            type="button"
            onClick={() => onSelect(region.id)}
            className={cx(
              'flex h-[var(--h-row-region)] items-center gap-[var(--s-3)] px-[var(--s-4)] text-left text-xs transition-colors',
              region.id === selectedId
                ? 'bg-accent-soft text-text'
                : 'text-muted hover:bg-surface-muted hover:text-text',
            )}
          >
            <span
              aria-hidden="true"
              className="h-[8px] w-[8px] flex-none rounded-[2px]"
              style={{ background: `var(--region-${region.block_type})` }}
            />
            <span className="min-w-0 flex-1 truncate">
              {region.ordinal ? `#${region.ordinal} · ` : ''}
              {blockType(region.block_type)}
            </span>
            <span className="mono flex-none text-micro text-muted">
              {region.external_block_id.slice(0, 10)}
            </span>
          </button>
        ))}

        {filtered.length === 0 && (
          <p className="px-[var(--s-4)] py-[var(--s-3)] text-xs text-muted">
            {regions.length === 0 ? 'На листе нет распознанных областей.' : 'Ничего не найдено.'}
          </p>
        )}
      </div>
    </div>
  );
};

const WorkspaceRoute = ({ params }: IPageProps) => (
  <Suspense fallback={null}>
    <WorkspacePage params={params} />
  </Suspense>
);

export default WorkspaceRoute;
