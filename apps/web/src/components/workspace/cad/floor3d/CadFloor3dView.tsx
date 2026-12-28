'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type FC, type ReactNode } from 'react';

import { Button, cx } from '@/components/ui';
import { ToolButton, ToolDivider } from '@/components/workspace/Toolbar';
import {
  WALLS_NOT_READY,
  isWallsActive,
  useCadConstructions,
  wallsJobStatus,
} from '@/lib/cad/constructions-queries';
import { floorTone, type SlabTone } from '@/lib/cad/building-viewer-colors';
import { cadErrorText } from '@/lib/cad/errors';
import { formatFloorTitle, formatFloorTitleFull } from '@/lib/cad/floor-title';
import { buildFloor3dPlan, isWindowPart } from '@/lib/cad/floor3d-geometry';
import { sectionLabelOf } from '@/lib/cad/floor3d-heights';
import {
  useApplyCadWindowLevelsToSection,
  useCadFloor3d,
  useCadProjectLevels,
  useSaveCadProjectLevels,
  useSaveFloor3dSheetLevels,
  useSetFloor3dHole,
} from '@/lib/cad/floor3d-queries';
import type { IMepPick } from '@/lib/cad/floor3d-mep-pick';
import { routesBaseZMm } from '@/lib/cad/floor3d-routes';
import type { IFloor3dPick } from '@/lib/cad/floor3d-scene';
import { layerGroupKeys, type CadLayerCategory } from '@/lib/cad/layer-categories';
import { useMepLayerVisibility } from '@/lib/cad/mep-layers';
import { useCadEomRoutes3d } from '@/lib/cad/eom-queries';
import { useCadMepRoutes3d } from '@/lib/cad/mep-routes3d-queries';
import type { ICadViewParams } from '@/lib/cad/view-queries';
import { extractCode } from '@/lib/errors';
import { tenderFloor3dInput } from '@/lib/tender/floor3d';
import { useMepEngineEnabled, useTenderViewLayers } from '@/lib/tender/layers';
import { useCompact } from '@/lib/use-compact';

import { layerVisibilityKey, readLayerVisibility } from '../useCadLayerVisibility';
import {
  CadFloor3dCanvas,
  type ICadFloor3dRoutes,
  type IFloor3dViewRequest,
} from './CadFloor3dCanvas';
import { CadFloor3dDxfButton } from './CadFloor3dDxfButton';
import { CadFloor3dHeights } from './CadFloor3dHeights';
import { CadFloor3dHoleList } from './CadFloor3dHoleList';
import { CadFloor3dInfoPanel } from './CadFloor3dInfoPanel';
import { CadFloor3dLegend } from './CadFloor3dLegend';
import { CadFloor3dMepPopover } from './CadFloor3dMepPopover';
import { CadFloor3dPopover } from './CadFloor3dPopover';
import { CadFloor3dWarnings } from './CadFloor3dWarnings';
import { CadFloor3dBuildingSlot } from './CadFloor3dBuildingSlot';
import { SCENE_3D_ROOT, Scene3dControls } from './Scene3dControls';
import { ESC_OWNERS } from '../ConstructionCard';
import { useFloor3dMepPick } from './useFloor3dMepPick';

export interface ICadFloor3dViewProps {
  /** Лист и вид, которые показывает план: те же задание, страница и вид. */
  readonly params: ICadViewParams;
  /** Общий выбор конструкций плана и 3D: подсвечиваются все его стены и плита. */
  readonly selectedIds?: ReadonlySet<string>;
  /** Клик по стене или плите - выбор этой конструкции; `null` - выбор снят (пустота, Esc, закрытие плашки). */
  readonly onSelectConstruction?: (id: string | null) => void;
  /**
   * Страж выбора: действие, снимающее конструкцию с карточки (`next` - что будет выбрано), ждёт
   * ответа о несохранённых параметрах. `false` - действие отложено.
   */
  readonly guardSelection?: (next: string | null, action: () => void) => boolean;
  /** Скрытые категории вкладки «Слои». */
  readonly hiddenCategories?: ReadonlySet<CadLayerCategory>;
  /** Конструкции, скрытые вкладкой «Слои» (категория или все слои-источники). */
  readonly hiddenConstructionIds?: ReadonlySet<string>;
  /** Только просмотр (страница объекта): без правки высот, отверстий и выгрузки DXF. */
  readonly readOnly?: boolean;
  /** Тон плиты этажа, если он известен (вкладка «Здание»); нет - по отметке этажа. */
  readonly slabTone?: SlabTone;
  /**
   * Route-задание, которое показывает план: 3D рисует те же трассы. `null` - на плане трасс нет.
   * Не задано (страница объекта) - автовыбор плана по заданию листа.
   */
  readonly routeJobId?: string | null;
  /**
   * Скрытые слои листа по именам (вкладка «Слои»): среди них расчёты TENDER (`tender:<calc_id>`).
   * Не задано (страница объекта) - читается из браузерного хранилища листа.
   */
  readonly hiddenLayerNames?: ReadonlySet<string>;
  /** Конструкция, чья карточка сейчас видна в правой панели: плашка у курсора её не повторяет. */
  readonly panelCardId?: string | null;
  /** Режим «Рядом»: на плане рисуют или правят контур, Esc сейчас относится к плану. */
  readonly planBusy?: boolean;
  /** Режим «Рядом»: на плане начат обмер, Esc отменяет его, а не выбор конструкции. */
  readonly measureDraft?: () => boolean;
  /** Колонка «Здание» для узкого экрана: места рядом нет, она открывается из панели «Вид 3D». */
  readonly building?: ReactNode;
}

/** Связь 3D-вида с общим выбором, слоями и трассами рабочей области: всё, кроме листа. */
export type ICadFloor3dLink = Pick<
  ICadFloor3dViewProps,
  | 'selectedIds'
  | 'onSelectConstruction'
  | 'guardSelection'
  | 'hiddenCategories'
  | 'hiddenConstructionIds'
  | 'routeJobId'
  | 'hiddenLayerNames'
  | 'panelCardId'
  | 'planBusy'
  | 'measureDraft'
>;

const NO_IDS: ReadonlySet<string> = new Set<string>();

/** Стена, перегородка или плита: клик по ним меняет общий выбор; перемычки, двери и отверстия - только локально. */
const isConstructionPick = (pick: IFloor3dPick): boolean =>
  pick.kind === 'prism' &&
  (pick.category === 'slab' ||
    pick.category === 'masonry' ||
    pick.category === 'monolith' ||
    pick.category === 'frame_partition');

const notReadyText = (error: unknown): string => {
  const status = wallsJobStatus(error);
  return isWallsActive(status)
    ? 'Конструкции считаются. Вид появится сам.'
    : 'Сначала постройте конструкции листа: «Правка», раздел «Конструкции».';
};

/**
 * 3D-вид этажа открытого листа (ADR-0039): плита с отверстиями, кладка и монолит, перемычки над
 * проёмами, панель высот. Модель собирает сервер; вид только показывает и принимает решения
 * человека (отверстия, высоты листа, толщина плиты проекта). Грузится лениво вместе с three.js.
 */
export const CadFloor3dView: FC<ICadFloor3dViewProps> = ({
  params,
  selectedIds = NO_IDS,
  onSelectConstruction,
  guardSelection,
  hiddenCategories,
  hiddenConstructionIds,
  readOnly = false,
  slabTone: knownTone,
  routeJobId,
  hiddenLayerNames,
  panelCardId = null,
  planBusy = false,
  measureDraft,
  building = null,
}) => {
  const query = useCadFloor3d(params, true);
  const projectLevels = useCadProjectLevels(params.projectId, true);
  const setHole = useSetFloor3dHole(params);
  const saveSheet = useSaveFloor3dSheetLevels(params);
  const applySection = useApplyCadWindowLevelsToSection(params);
  const saveProject = useSaveCadProjectLevels(params.projectId);
  // Тот же запрос и ключ, что у вкладки «Конструкции»: кеш общий. Из него - длина, площадь, объём стены.
  const constructions = useCadConstructions(params, true);

  // Ключи подгрупп сцены по слоям-источникам: пересборка только при смене содержимого, не данных.
  const keysNow = useMemo(
    () => layerGroupKeys(constructions.data?.constructions ?? []),
    [constructions.data],
  );
  const [groupKeys, setGroupKeys] = useState(keysNow);
  if (groupKeys.signature !== keysNow.signature) setGroupKeys(keysNow);

  const model = query.data ?? null;
  const slabTone =
    knownTone ??
    (model?.elevation_known ? floorTone(model.title?.corps ?? null, model.base_z_mm) : undefined);
  const plan = useMemo(() => (model ? buildFloor3dPlan(model) : null), [model]);

  // Трассы ВИС движка закрыты флагом `cad.mep_engine` (ADR-0051): выключен - ни запросов, ни трасс.
  const mepEngine = useMepEngineEnabled();
  // Трассы механики листа: сбой чтения или их отсутствие 3D-вид не ломают. Задание трасс - то же,
  // что рисует план, слои скрываются той же маской (общее хранилище): одна истина на плане и в 3D.
  const routesState = useCadMepRoutes3d({
    projectId: params.projectId,
    revisionId: params.revisionId,
    pageIndex: params.pageIndex,
    view: params.view,
    parentJobId: params.jobId,
    routeJobId,
    enabled: model !== null && mepEngine,
  });
  // ЭОМ и СС этажа (генератор cad_eom) - теми же слоями и маской, что трассы механики.
  const eomState = useCadEomRoutes3d(
    {
      projectId: params.projectId,
      revisionId: params.revisionId,
      pageIndex: params.pageIndex,
      view: params.view,
    },
    model !== null && mepEngine,
  );
  const routesMask = useMepLayerVisibility().mask;
  const routesData = mepEngine && routesState.status === 'ready' ? routesState.data : null;
  const eomData = mepEngine && eomState.status === 'ready' ? eomState.data : null;
  // Расчёты TENDER (ADR-0051): геометрия вида в системе вида, как трассы движка; слой сцены -
  // `tender:<calc_id>`, он же имя в хранилище видимости слоёв листа.
  const tenderLayers = useTenderViewLayers({
    projectId: params.projectId,
    revisionId: params.revisionId,
    pageIndex: params.pageIndex,
    view: params.view,
  });
  const tenderInput = useMemo(
    () => (tenderLayers.data ? tenderFloor3dInput(tenderLayers.data.layers) : null),
    [tenderLayers.data],
  );
  const storedHidden = useMemo(
    () =>
      hiddenLayerNames ??
      new Set(readLayerVisibility(layerVisibilityKey(params.revisionId, params.pageIndex)).layers),
    [hiddenLayerNames, params.revisionId, params.pageIndex],
  );
  const routes = useMemo<ICadFloor3dRoutes | null>(() => {
    const polylines = [
      ...(routesData?.polylines ?? []),
      ...(eomData?.polylines ?? []),
      ...(tenderInput?.polylines ?? []),
    ];
    if (!model || polylines.length === 0) return null;
    return {
      polylines,
      elements: [
        ...(routesData?.elements ?? []),
        ...(eomData?.elements ?? []),
        ...(tenderInput?.elements ?? []),
      ],
      baseZMm: routesBaseZMm(model),
      layerTokens: tenderInput?.layerTokens,
    };
  }, [routesData, eomData, tenderInput, model]);

  const [showSlabCap, setShowSlabCap] = useState(false);
  const [viewRequest, setViewRequest] = useState<IFloor3dViewRequest | null>(null);
  const [canvasError, setCanvasError] = useState<string | null>(null);
  const [panelError, setPanelError] = useState<string | null>(null);
  const [popoverError, setPopoverError] = useState<string | null>(null);
  const [picked, setPicked] = useState<{
    pick: IFloor3dPick;
    anchor: { x: number; y: number };
    bounds: { width: number; height: number };
  } | null>(null);
  // Выбранный элемент подсвечивается, пока не снят: клик в пустоту, Esc, закрытие плашки.
  const [selected, setSelected] = useState<IFloor3dPick | null>(null);
  // Конструкция, выбранная кликом здесь, в 3D: повторный клик по ней снимает выбор. Движение камеры
  // закрывает плашку, но не этот признак; выбор из плана его не ставит - первый клик открывает плашку.
  const [chosenId, setChosenId] = useState<string | null>(null);
  const [measuring, setMeasuring] = useState(false);
  const narrow = useCompact();
  // Узкий экран: панель управления раскрыта. С плашкой у курсора они друг друга сменяют.
  const [controlsOpen, setControlsOpen] = useState(false);
  const controlsShown = narrow && controlsOpen;
  const stage = useRef<HTMLDivElement>(null);
  // Выбор ВИС - по тем же данным, что в сцене: механика и ЭОМ/СС одним списком.
  const mep = useFloor3dMepPick(routes, stage);
  const { clear: clearMep } = mep;

  // Локальное: плашка и подсветка перемычки, двери, отверстия.
  const closeLocal = () => {
    setPicked(null);
    setSelected(null);
    setChosenId(null);
    mep.clear();
    setPopoverError(null);
  };
  // Смена общего выбора вместе с локальным: при несохранённых параметрах - после вопроса.
  const changeSelection = useCallback(
    (next: string | null, action: () => void): boolean => {
      if (guardSelection) return guardSelection(next, action);
      action();
      return true;
    },
    [guardSelection],
  );
  // Плашка закрыта или выбор снят: общий выбор конструкций тоже очищается.
  const closePick = () => {
    changeSelection(null, () => {
      closeLocal();
      onSelectConstruction?.(null);
    });
  };

  const toggleMeasuring = () => {
    closeLocal();
    setMeasuring((on) => !on);
    setControlsOpen(false);
  };
  const toggleControls = (open: boolean) => {
    setControlsOpen(open);
    if (!open) return;
    // Как при движении камеры: плашка уходит, выделение остаётся.
    setPicked(null);
    setPopoverError(null);
    mep.hidePopup();
  };

  useEffect(() => {
    if (
      picked === null &&
      selected === null &&
      mep.pick === null &&
      selectedIds.size === 0 &&
      !measuring
    ) {
      return undefined;
    }
    const onKey = (event: KeyboardEvent) => {
      // Раскрытую панель закрывает она сама, выбор под ней этого Esc не видит.
      if (event.key !== 'Escape' || event.defaultPrevented || controlsShown) return;
      // Esc в поле карточки справа относится к полю: выбор и черновик параметров остаются.
      if (event.target instanceof Element && event.target.closest(ESC_OWNERS)) return;
      if (measuring) {
        setMeasuring(false);
        // Отменён замер, а не выбор: карточка справа этот Esc не берёт.
        event.preventDefault();
        return;
      }
      if (planBusy || measureDraft?.()) return;
      const done = changeSelection(null, () => {
        setPicked(null);
        setSelected(null);
        setChosenId(null);
        clearMep();
        setPopoverError(null);
        onSelectConstruction?.(null);
      });
      // Открылся вопрос: этот Esc не должен дойти до него самого и закрыть.
      if (!done) {
        event.preventDefault();
        event.stopPropagation();
      }
    };
    // Перехват: 3D решает раньше карточки справа, чей обработчик стоит на документе.
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [
    picked,
    selected,
    mep.pick,
    clearMep,
    selectedIds,
    measuring,
    planBusy,
    measureDraft,
    controlsShown,
    onSelectConstruction,
    changeSelection,
  ]);

  const request = (kind: IFloor3dViewRequest['kind']) =>
    setViewRequest((current) => ({ kind, seq: (current?.seq ?? 0) + 1 }));

  const onPick = (pick: IFloor3dPick | null, anchor: { x: number; y: number }) => {
    // В режиме измерения клик ставит точку замера и плашку не открывает.
    if (measuring) return;
    // Решение по отверстию - запись: в режиме просмотра плашка отверстия не открывается.
    if (readOnly && pick?.kind === 'hole') return;
    // Стена и плита выбираются общим выбором (его подсвечивает холст), остальное - локально. Без общего
    // выбора (страница объекта) и стена подсвечивается локально.
    const construction =
      pick !== null && onSelectConstruction !== undefined && isConstructionPick(pick);
    // Повторный клик по уже выбранному элементу снимает выбор и в 3D, и в плане. Признак - сам выбор, а не
    // плашка: движение камеры плашку закрывает, а выделение оставляет.
    const again =
      pick !== null &&
      (construction
        ? chosenId === pick.id && selectedIds.has(pick.id)
        : selected !== null && selected.kind === pick.kind && selected.id === pick.id);
    if (again) {
      if (construction) closePick();
      else closeLocal();
      return;
    }
    const rect = stage.current?.getBoundingClientRect();
    const apply = () => {
      setPopoverError(null);
      if (pick !== null) setControlsOpen(false);
      mep.clear();
      setSelected(pick !== null && !construction ? pick : null);
      setChosenId(pick !== null && construction ? pick.id : null);
      if (pick === null || construction) onSelectConstruction?.(pick === null ? null : pick.id);
      setPicked(
        pick === null || !rect
          ? null
          : { pick, anchor, bounds: { width: rect.width, height: rect.height } },
      );
    };
    // Локальный выбор (проём, перемычка) общий не трогает - спрашивать не о чем.
    if (pick === null || construction) changeSelection(pick === null ? null : pick.id, apply);
    else apply();
  };

  // Трасса или элемент ВИС: повторный клик по выбранному снимает выбор; иначе выбор заменяет
  // конструкцию (общий выбор очищается), плашка открывается у курсора.
  const onPickMep = (pick: IMepPick, anchor: { x: number; y: number }) => {
    if (measuring || routes === null) return;
    if (mep.isSelected(pick)) {
      closePick();
      return;
    }
    changeSelection(null, () => {
      setPicked(null);
      setSelected(null);
      setChosenId(null);
      setPopoverError(null);
      onSelectConstruction?.(null);
      setControlsOpen(false);
      mep.select(pick, anchor);
    });
  };

  // «Выбрать стену» в плашке проёма: локальный выбор снимается, стена уходит в общий выбор,
  // плашка переключается на неё в той же точке.
  const selectHost = (id: string) => {
    const prism = plan?.prisms.find(
      (item) =>
        item.id === id &&
        item.category !== 'lintel' &&
        item.category !== 'door' &&
        !isWindowPart(item.category),
    );
    changeSelection(id, () => {
      setSelected(null);
      setChosenId(prism === undefined ? null : id);
      setPopoverError(null);
      setPicked((current) =>
        prism === undefined || current === null
          ? null
          : { ...current, pick: { kind: 'prism', category: prism.category, id } },
      );
      onSelectConstruction?.(id);
    });
  };

  // Плашка стены или плиты живёт, пока конструкция в общем выборе: выбор сняли в панели - плашка уходит.
  const popup =
    picked !== null &&
    (onSelectConstruction === undefined ||
      !isConstructionPick(picked.pick) ||
      selectedIds.has(picked.pick.id))
      ? picked
      : null;

  const notReady = query.isError && extractCode(query.error) === WALLS_NOT_READY;
  const outdated = model?.warnings.some((item) => item.code === 'walls_outdated') ?? false;
  const skipped = plan?.skipped.wallsWithoutTop ?? 0;
  const routesStale = routesState.status === 'stale';
  const routesMismatch = routesData !== null && !routesData.heights_match;

  let content: ReactNode;
  if (query.isPending) {
    content = (
      <p role="status" className="p-[var(--s-6)] text-sm text-muted">
        Читаем модель этажа…
      </p>
    );
  } else if (notReady) {
    content = (
      <p role="status" className="p-[var(--s-6)] text-sm text-muted">
        {notReadyText(query.error)}
      </p>
    );
  } else if (query.isError || model === null || plan === null) {
    content = (
      <div className="flex flex-col items-start gap-[var(--s-4)] p-[var(--s-6)]">
        <p role="alert" className="text-sm text-danger [overflow-wrap:anywhere]">
          {cadErrorText(query.error)}
        </p>
        <Button className="max-md:h-[44px]" onClick={() => void query.refetch()}>
          Повторить
        </Button>
      </div>
    );
  } else if (canvasError !== null) {
    content = (
      <p role="alert" className="p-[var(--s-6)] text-sm text-danger">
        {canvasError}
      </p>
    );
  } else if (plan.prisms.length === 0) {
    content = (
      <p role="status" className="p-[var(--s-6)] text-sm text-muted">
        {outdated
          ? 'Пересчитайте конструкции: в прежнем результате нет модели этажа.'
          : 'В модели этажа нет элементов для показа.'}
      </p>
    );
  } else {
    content = (
      <>
        <CadFloor3dCanvas
          plan={plan}
          slabTone={slabTone}
          routes={routes}
          hiddenRoutesMask={routesMask}
          hiddenLayerNames={storedHidden}
          showSlabCap={showSlabCap}
          viewRequest={viewRequest}
          selected={selected}
          selectedMep={mep.pick}
          selectedIds={selectedIds}
          hiddenCategories={hiddenCategories}
          hiddenConstructionIds={hiddenConstructionIds}
          groupKeyOf={groupKeys.keyOf}
          hostCategoryOf={groupKeys.categoryOf}
          measuring={measuring}
          onPick={onPick}
          onPickMep={onPickMep}
          // Камера пошла - плашка у курсора устарела, а выделение остаётся.
          onMove={() => {
            setPicked(null);
            setPopoverError(null);
            mep.hidePopup();
          }}
          onError={setCanvasError}
        />
        {mep.popup !== null && mep.info !== null && (
          <CadFloor3dMepPopover
            info={mep.info}
            anchor={mep.popup.anchor}
            bounds={mep.popup.bounds}
            onClose={closePick}
          />
        )}
        {popup !== null && (
          <CadFloor3dPopover
            pick={popup.pick}
            model={model}
            constructions={constructions.data}
            anchor={popup.anchor}
            bounds={popup.bounds}
            saving={setHole.isPending}
            error={popoverError}
            onDecide={(key, enabled) => {
              setPopoverError(null);
              setHole.mutate(
                { key, enabled },
                { onSuccess: closePick, onError: (error) => setPopoverError(cadErrorText(error)) },
              );
            }}
            onSelectHost={selectHost}
            // Плашка перемычки, двери или отверстия выбор стены не трогает: её карточка остаётся справа.
            onClose={isConstructionPick(popup.pick) ? closePick : closeLocal}
            cardInPanel={panelCardId === popup.pick.id}
          />
        )}
      </>
    );
  }

  // Подпись этажом из заголовка плана; заголовка нет - без подписи, как раньше.
  const floorTitle = formatFloorTitle(model?.title, '');
  const interactive =
    model !== null && plan !== null && plan.prisms.length > 0 && canvasError === null;

  // Кнопка вида нажата - смотрят на модель: панель её больше не закрывает.
  const look = (kind: IFloor3dViewRequest['kind']) => {
    request(kind);
    setControlsOpen(false);
  };
  // `walls_outdated` уже есть среди предупреждений модели.
  const attention =
    (model?.warnings.length ?? 0) +
    [skipped > 0, routesStale, routesMismatch].filter(Boolean).length;
  const notices = (outdated || skipped > 0 || routesStale || routesMismatch) && (
    <div
      className={cx(
        'flex flex-none flex-col gap-[var(--s-2)]',
        !narrow && 'border-b border-border bg-surface px-[var(--s-4)] py-[var(--s-3)]',
      )}
    >
      {outdated && (
        <p role="alert" className="text-xs text-danger">
          Пересчитайте конструкции: они посчитаны по прежним правилам или без плиты и перемычек.
        </p>
      )}
      {routesStale && (
        <p role="note" className="text-xs text-warning">
          Трассы построены по прежним правилам — перестройте трассы.
        </p>
      )}
      {routesMismatch && (
        <p role="note" className="text-xs text-warning">
          Высоты трасс не совпадают с уровнями листа — перестройте трассы.
        </p>
      )}
      {skipped > 0 && (
        <p role="note" className="text-xs text-muted">
          Стены без высоты не построены: {skipped}.
        </p>
      )}
    </div>
  );
  const legend = (
    <CadFloor3dLegend
      slabTone={slabTone}
      hasWindows={(model?.windows ?? []).length > 0}
      hasCandidateWindows={(model?.windows ?? []).some((item) => !item.accepted)}
      inline={narrow}
    />
  );

  return (
    <div
      data-testid="floor3d-view"
      className={cx('absolute inset-0 z-20 flex min-h-0 flex-col bg-bg', narrow && SCENE_3D_ROOT)}
    >
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <Scene3dControls
          compact={narrow}
          open={controlsOpen}
          onOpenChange={toggleControls}
          attention={attention}
          wideClassName="relative z-30 flex flex-none flex-wrap items-center gap-x-[var(--s-2)] gap-y-[var(--s-1)] border-b border-border bg-surface px-[var(--s-4)] py-[var(--s-2)]"
          lead={
            <>
              {narrow && measuring ? (
                <>
                  <p role="status" className="min-w-0 truncate text-xs">
                    Укажите две точки
                  </p>
                  {/* На телефоне Esc нет: из измерения выходят кнопкой. */}
                  <Button className="h-[44px] flex-none" onClick={toggleMeasuring}>
                    Закончить
                  </Button>
                </>
              ) : (
                floorTitle !== '' && (
                  <h3
                    data-testid="floor3d-title"
                    title={formatFloorTitleFull(model?.title) ?? undefined}
                    className={cx(
                      'min-w-0 text-xs font-semibold',
                      narrow ? 'truncate' : '[overflow-wrap:anywhere]',
                    )}
                  >
                    {floorTitle}
                  </h3>
                )
              )}
              {!narrow && floorTitle !== '' && <ToolDivider />}
            </>
          }
        >
          <div className={narrow ? 'flex flex-none flex-wrap items-center' : 'contents'}>
            <ToolButton
              wide
              label="Сверху"
              hint="вид сверху на план"
              disabled={!interactive}
              onClick={() => look('top')}
            >
              Сверху
            </ToolButton>
            <ToolButton
              wide
              label="Изометрия"
              hint="вид под углом"
              disabled={!interactive}
              onClick={() => look('iso')}
            >
              Изометрия
            </ToolButton>
            <ToolButton
              wide
              label="Вписать"
              hint="весь этаж в экран"
              disabled={!interactive}
              onClick={() => look('fit')}
            >
              Вписать
            </ToolButton>
            <ToolButton
              wide
              label="Измерить"
              hint="две точки на модели, Esc — выход"
              active={measuring}
              disabled={!interactive}
              onClick={toggleMeasuring}
            >
              Измерить
            </ToolButton>
            {!narrow && <ToolDivider />}
            <ToolButton
              wide
              label="Плита сверху"
              hint="показать или скрыть плиту перекрытия"
              active={showSlabCap}
              disabled={!interactive}
              onClick={() => setShowSlabCap((v) => !v)}
            >
              Плита сверху
            </ToolButton>
            {!readOnly && (
              <>
                {!narrow && <ToolDivider />}
                <CadFloor3dDxfButton
                  params={params}
                  model={model}
                  title={model?.title}
                  disabled={!interactive}
                  hasCandidates={
                    model?.slab_holes.some((hole) => hole.state === 'candidate') ?? false
                  }
                />
              </>
            )}
          </div>
          {narrow && notices}
          {narrow && interactive && legend}
          {narrow && building && <CadFloor3dBuildingSlot>{building}</CadFloor3dBuildingSlot>}
          {model !== null && readOnly && model.warnings.length > 0 && (
            <CadFloor3dInfoPanel label="Предупреждения модели этажа" inline={narrow}>
              <CadFloor3dWarnings warnings={model.warnings} />
            </CadFloor3dInfoPanel>
          )}
          {model !== null && !readOnly && (
            <CadFloor3dInfoPanel inline={narrow}>
              <CadFloor3dHeights
                heights={model.heights}
                elevationKnown={model.elevation_known}
                projectLevels={projectLevels.data}
                sheetSaving={saveSheet.isPending}
                projectSaving={saveProject.isPending}
                error={panelError}
                sectionLabel={sectionLabelOf(model.title)}
                onPreviewSection={() => applySection.mutateAsync({ dryRun: true })}
                onApplySection={() => applySection.mutateAsync({ dryRun: false })}
                onSaveSheet={(write) => {
                  setPanelError(null);
                  saveSheet.mutate(write, {
                    onError: (error) => setPanelError(cadErrorText(error)),
                  });
                }}
                onSaveProject={(write) => {
                  setPanelError(null);
                  saveProject.mutate(write, {
                    onError: (error) => setPanelError(cadErrorText(error)),
                  });
                }}
              />
              <CadFloor3dHoleList
                holes={model.slab_holes}
                saving={setHole.isPending}
                onDecide={(key, enabled) => {
                  setPanelError(null);
                  setHole.mutate(
                    { key, enabled },
                    { onError: (error) => setPanelError(cadErrorText(error)) },
                  );
                }}
              />
              <CadFloor3dWarnings warnings={model.warnings} />
            </CadFloor3dInfoPanel>
          )}
        </Scene3dControls>
        {!narrow && notices}
        <div ref={stage} className="relative min-h-0 flex-1 overflow-hidden">
          {content}
          {interactive && measuring && !narrow && (
            <p
              role="status"
              className="pointer-events-none absolute top-[var(--s-4)] left-[var(--s-4)] max-w-[calc(100%-16px)] rounded-[var(--radius-sm)] bg-surface/80 px-[var(--s-3)] py-[var(--s-2)] text-xs"
            >
              Измерение: укажите две точки. Esc - выход.
            </p>
          )}
          {interactive && !narrow && legend}
        </div>
      </div>
    </div>
  );
};
