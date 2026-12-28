'use client';

import type {
  CadBuilding3dFloorRead,
  CadBuilding3dGroupRead,
  CadSitePinRead,
} from '@quantor/api-client';
import { useEffect, useMemo, useRef, useState, type FC, type ReactNode } from 'react';

import { Button } from '@/components/ui';
import { CadFloor3dLazy } from '@/components/workspace/cad/floor3d/CadFloor3dLazy';
import { Splitter } from '@/components/workspace/Splitter';
import {
  filterFloorsByGroup,
  floorKey,
  resolveGroupKey,
  sheetCountOf,
  splitFloors,
} from '@/lib/cad/building3d-geometry';
import { useCadBuilding3dWalls } from '@/lib/cad/building3d-queries';
import { ALL_GROUPS_KEY } from '@/lib/cad/building-viewer-layout';
import { cadErrorText } from '@/lib/cad/errors';
import { useCanEditSitePins } from '@/lib/cad/site-pin-queries';
import {
  calcRefOf,
  sameCalcObject,
  type IBuildingCalcSelection,
} from '@/lib/tender/building-calc-layer';
import { tenderInfo } from '@/lib/tender/info';
import { isElectrical } from '@/lib/tender/mep-groups';

import { BuildingCalcCard } from './BuildingCalcCard';
import { BuildingCalcPanel } from './BuildingCalcPanel';
import { BuildingFloorList } from './BuildingFloorList';
import { BuildingFloorPanel } from './BuildingFloorPanel';
import { BuildingGroupPlacement } from './BuildingGroupPlacement';
import { BuildingMepPanel } from './BuildingMepPanel';
import { BuildingSitePinDialog } from './BuildingSitePinDialog';
import { BuildingSitePinResult } from './BuildingSitePinResult';
import { BuildingViewerCanvas } from './BuildingViewerCanvas';
import { BuildingViewerNotes } from './BuildingViewerNotes';
import { BuildingViewerToolbar } from './BuildingViewerToolbar';
import { useBuildingCalc } from './useBuildingCalc';
import { useFloorViewParams } from './useFloorViewParams';
import { usePortions } from './usePortions';
import { useResizableWidth } from './useResizableWidth';

export interface IBuildingViewerSelection {
  /** Выбранное здание (`group_key`) или `all` - «Весь объект»; `null` - по умолчанию. */
  readonly group: string | null;
  /** Ключ выбранного этажа (`floorKey`); `null` - ничего не выбрано. */
  readonly floor: string | null;
  /** Детальный 3D этажа на этой же странице. */
  readonly detail: boolean;
}

/** Правая панель: ширину меняют разделителем, хранится в `localStorage`. */
const SIDE_WIDTH = { min: 240, max: 640, initial: 320 } as const;
const SIDE_WIDTH_KEY = 'quantor.building3d.sideWidth';

export interface IBuildingViewerProps {
  readonly projectId: string;
  /** Выбор живёт в адресе страницы: им управляет родитель. */
  readonly selection: IBuildingViewerSelection;
  readonly onSelectionChange: (next: IBuildingViewerSelection) => void;
  /** Открыть лист этажа в рабочей области (вкладка CAD). */
  readonly onOpenSheet: (floor: CadBuilding3dFloorRead) => void;
  /** Вкладка «ВИС (ЭОМ СС)»: сети ЭОМ и СС включены, стены и остальные системы - по галочке. */
  readonly mep?: boolean;
}

// Холст: на телефоне ~60dvh под панелью инструментов, от lg - вся свободная площадь.
const STAGE =
  'relative h-[60dvh] min-h-[320px] min-w-0 flex-none overflow-hidden lg:h-auto lg:min-h-0 lg:flex-1';
const SIDE =
  'min-w-0 flex-none divide-y divide-border border-t border-border bg-surface lg:min-h-0 lg:w-[var(--bv-side)] lg:overflow-y-auto lg:border-t-0 lg:[overscroll-behavior:contain]';

const Message: FC<{ children: ReactNode; alert?: boolean }> = ({ children, alert = false }) => (
  <p
    role={alert ? 'alert' : 'status'}
    className={alert ? 'p-[var(--s-5)] text-sm text-danger' : 'p-[var(--s-5)] text-sm text-muted'}
  >
    {children}
  </p>
);

/**
 * Просмотрщик объекта: здание из настоящих стен всех этажей (вращение, наклон, зум), клик по этажу -
 * параметры этажа справа или под холстом, двойной клик или «Этаж подробно» - детальный 3D этажа на этой
 * же странице (только чтение). Корпус и секция выбираются переключателем; «Разнести этажи» раздвигает
 * этажи по вертикали. «Весь объект» показывает корпуса на своих местах; не поставленные на объект стоят
 * отдельным блоком, полупрозрачные, с причиной в списке. Повторный клик по выбранному этажу, клик в
 * пустоту или Esc снимают выбор. Конструкции выбираются только в детальном 3D этажа. Правая панель
 * тянется разделителем, внизу неё - замечания сборки и служебные листы. Щелчок по изделию расчёта
 * открывает его карточку (ADR-0072).
 */
export const BuildingViewer: FC<IBuildingViewerProps> = ({
  projectId,
  selection,
  onSelectionChange,
  onOpenSheet,
  mep = false,
}) => {
  const query = useCadBuilding3dWalls(projectId);
  const [hoverKey, setHoverKey] = useState<string | null>(null);
  const [exploded, setExploded] = useState(false);
  const [wallsHidden, setWallsHidden] = useState(mep);
  const [fitSeq, setFitSeq] = useState(0);
  const [canvasError, setCanvasError] = useState<string | null>(null);
  const [sideWidth, setSideWidth] = useResizableWidth(SIDE_WIDTH_KEY, SIDE_WIDTH);
  const [pinGroup, setPinGroup] = useState<CadBuilding3dGroupRead | null>(null);
  const [createdPin, setCreatedPin] = useState<CadSitePinRead | null>(null);
  const canEditPins = useCanEditSitePins();
  const container = useRef<HTMLDivElement>(null);

  const groups = useMemo(() => query.data?.groups ?? [], [query.data]);
  const allFloors = query.data?.floors;
  // Здание выбранного этажа из адреса важнее умолчания, но не ручного выбора.
  const sheetGroup = useMemo(
    () => (allFloors ?? []).find((item) => floorKey(item) === selection.floor)?.group_key ?? null,
    [allFloors, selection.floor],
  );
  const groupKey = resolveGroupKey(groups, selection.group, sheetGroup);
  // Одно здание - «всего объекта» не отличить от него: режим только при двух и более группах. Он же
  // вид по умолчанию: без выбора (или с устаревшим корпусом в адресе) открывается весь объект.
  const isAll = groups.length > 1 && !groups.some((group) => group.key === selection.group);
  const floors = useMemo(
    () => (isAll ? (allFloors ?? []) : filterFloorsByGroup(allFloors ?? [], groupKey)),
    [allFloors, groupKey, isAll],
  );
  const selected = useMemo(
    () => floors.find((item) => floorKey(item) === selection.floor) ?? null,
    [floors, selection.floor],
  );
  const hasKnown = useMemo(() => splitFloors(floors).known.length > 0, [floors]);
  const calc = useBuildingCalc(projectId, floors, mep ? isElectrical : undefined);
  const calcItems = usePortions(
    calc.items,
    calc.rows.some((row) => row.selected && row.loaded + row.failed < row.floors),
  );
  const view = useFloorViewParams(projectId, selected);
  const [inside, setInside] = useState(true);
  const [clipsOverflow, setClipsOverflow] = useState(false);
  const [calcPick, setCalcPick] = useState<IBuildingCalcSelection | null>(null);
  // По всем загруженным расчётам, а не по порциям холста: иначе догрузка снимала бы выбор.
  const calcRef = useMemo(
    () => (calcPick === null ? null : calcRefOf(calc.items, calcPick)),
    [calc.items, calcPick],
  );
  // Расчёт выключен, корпус сменён или объект исчез из данных - выбор снят.
  if (calcPick !== null && calcRef === null) setCalcPick(null);
  const calcInfo = useMemo(
    () => (calcRef === null ? null : tenderInfo(calcRef, { joint: calcPick?.joint })),
    [calcRef, calcPick],
  );
  const floorItems = useMemo(
    () => calc.items.filter((item) => item.floorKey === selection.floor),
    [calc.items, selection.floor],
  );
  // Повторный щелчок в то же место снимает выбор.
  const pickCalc = (next: IBuildingCalcSelection | null): void =>
    setCalcPick((current) => (sameCalcObject(current, next) ? null : next));
  const detail = selection.detail && selected !== null;
  const groupSheetCount = useMemo(
    () =>
      selected === null
        ? 0
        : sheetCountOf(floors.filter((item) => item.group_key === selected.group_key)),
    [floors, selected],
  );
  const currentGroup = groups.find((group) => group.key === groupKey) ?? null;
  const hasLost = groups.some((group) => group.placement === 'none');

  // `null` - выбор снят (повторный щелчок по этажу, щелчок в пустоту).
  const select = (key: string | null): void =>
    onSelectionChange({ ...selection, floor: key, detail: key !== null && detail });
  const openDetail = (key: string): void => {
    setHoverKey(null);
    onSelectionChange({ ...selection, floor: key, detail: true });
  };

  // Esc снимает сначала объект расчёта, потом этаж. Детальный вид Esc обрабатывает сам. Фокус на
  // переключателе здания Esc не мешает: открытый список закрывается браузером и до страницы нажатие не
  // доходит.
  useEffect(() => {
    if (detail || (selection.floor === null && calcPick === null)) return undefined;
    const onKey = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement)
        return;
      if (calcPick !== null) setCalcPick(null);
      else onSelectionChange({ ...selection, floor: null, detail: false });
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [detail, selection, onSelectionChange, calcPick]);

  const sideStyle: Record<string, string> = { '--bv-side': `${sideWidth}px` };

  let stage: ReactNode;
  if (detail && selected !== null) {
    stage =
      view.params === null ? (
        <Message>
          {view.pending ? 'Загружаем лист этажа…' : 'У листа этажа нет готового результата CAD.'}
        </Message>
      ) : (
        <CadFloor3dLazy key={floorKey(selected)} params={view.params} readOnly />
      );
  } else if (canvasError !== null) {
    stage = <Message alert>{canvasError}</Message>;
  } else if (!hasKnown) {
    stage = <Message>Ни у одного этажа не определена отметка: в 3D нечего строить.</Message>;
  } else {
    stage = (
      <>
        <BuildingViewerCanvas
          floors={floors}
          allGroups={isAll ? groups : null}
          selectedKey={selection.floor}
          hoverKey={hoverKey}
          exploded={exploded}
          wallsHidden={wallsHidden}
          fitSeq={fitSeq}
          calcItems={calcItems}
          calcShells={inside ? 'ghost' : 'solid'}
          calcSelection={calcPick}
          calcContentsEverywhere={mep}
          onClipsOverflow={setClipsOverflow}
          onCalcSelect={pickCalc}
          onHover={setHoverKey}
          onSelect={select}
          onOpenDetail={openDetail}
          onError={setCanvasError}
        />
        {calc.available &&
          (mep ? (
            <BuildingMepPanel
              rows={calc.rows}
              onToggle={calc.onToggle}
              clipsOverflow={clipsOverflow}
              wallsShown={!wallsHidden}
              onWalls={(shown) => setWallsHidden(!shown)}
            />
          ) : (
            <BuildingCalcPanel
              rows={calc.rows}
              onToggle={calc.onToggle}
              clipsOverflow={clipsOverflow}
            />
          ))}
        {mep && calc.loaded && !calc.available && (
          <p
            role="status"
            className="absolute top-[var(--s-3)] right-[var(--s-3)] max-w-[calc(100%-24px)] rounded-[var(--radius-sm)] border border-border bg-surface/95 px-[var(--s-3)] py-[var(--s-2)] text-sm text-muted"
          >
            Расчётов сетей на этажах нет
          </p>
        )}
        {isAll && hasLost && (
          <p className="pointer-events-none absolute top-[var(--s-3)] left-[var(--s-3)] max-w-[calc(100%-24px)] rounded-[var(--radius-sm)] border border-border bg-surface/90 px-[var(--s-3)] py-[var(--s-1)] text-xs text-muted">
            Полупрозрачные корпуса не поставлены на объект: их место условное
          </p>
        )}
        {calcInfo !== null && calcPick !== null && (
          <BuildingCalcCard
            key={`${calcPick.floorKey}:${calcPick.calcId}:${calcPick.id}`}
            info={calcInfo}
            onClose={() => setCalcPick(null)}
          />
        )}
        {selected !== null && calcInfo === null && (
          <div className="pointer-events-none absolute right-[var(--s-3)] bottom-[var(--s-3)] left-[var(--s-3)] flex items-center justify-between gap-[var(--s-3)] rounded-[var(--radius-sm)] border border-border bg-surface/90 px-[var(--s-3)] py-[var(--s-2)] text-sm lg:hidden">
            <span className="min-w-0 [overflow-wrap:anywhere]">{selected.label}</span>
            <Button
              variant="primary"
              className="pointer-events-auto min-h-[44px] flex-none"
              disabled={view.params === null}
              onClick={() => openDetail(floorKey(selected))}
            >
              Подробно
            </Button>
          </div>
        )}
      </>
    );
  }

  let body: ReactNode;
  if (query.isPending) {
    body = <Message>Загружаем здание…</Message>;
  } else if (query.isError) {
    body = (
      <div className="flex flex-col items-start gap-[var(--s-3)] p-[var(--s-5)]">
        <p role="alert" className="text-sm text-danger [overflow-wrap:anywhere]">
          {cadErrorText(query.error)}
        </p>
        <Button className="min-h-[44px]" onClick={() => void query.refetch()}>
          Повторить
        </Button>
      </div>
    );
  } else if (floors.length === 0) {
    body = <Message>Нет листов с конструкциями</Message>;
  } else {
    body = (
      <div
        ref={container}
        // Ширина правой панели меняется пользователем - динамическое значение.
        style={sideStyle}
        className="flex min-h-0 flex-1 flex-col overflow-y-auto [overscroll-behavior:contain] lg:flex-row lg:overflow-hidden"
      >
        <div className={STAGE}>{stage}</div>
        {/* Ручки на телефоне нет: панель под холстом на всю ширину. */}
        <div className="hidden lg:flex">
          <Splitter
            side="right"
            label="Ширина правой панели"
            width={sideWidth}
            min={SIDE_WIDTH.min}
            max={SIDE_WIDTH.max}
            previewTarget={container}
            previewVariable="--bv-side"
            onResize={setSideWidth}
          />
        </div>
        <aside aria-label="Этаж и список этажей" className={SIDE}>
          <BuildingFloorPanel
            floor={selected}
            groupSheetCount={groupSheetCount}
            view={view}
            detail={detail}
            onOpenDetail={() => selected !== null && openDetail(floorKey(selected))}
            onOpenSheet={onOpenSheet}
            calcItems={floorItems}
            calcPending={selection.floor !== null && calc.pendingFloors.has(selection.floor)}
            onSelectCalc={setCalcPick}
          />
          {createdPin !== null && (
            <BuildingSitePinResult pin={createdPin} onDismiss={() => setCreatedPin(null)} />
          )}
          {!isAll && currentGroup !== null && (
            <BuildingGroupPlacement
              projectId={projectId}
              group={currentGroup}
              canEdit={canEditPins}
              onPin={setPinGroup}
            />
          )}
          <BuildingFloorList
            projectId={projectId}
            canEditPins={canEditPins}
            onPin={setPinGroup}
            floors={floors}
            groups={isAll ? groups : undefined}
            selectedKey={selection.floor}
            onSelect={select}
            onHover={setHoverKey}
          />
          <BuildingViewerNotes
            warnings={query.data?.warnings ?? []}
            serviceSheets={query.data?.service_sheets ?? []}
          />
        </aside>
      </div>
    );
  }

  return (
    <section
      aria-label="Просмотрщик объекта"
      className="flex h-full min-h-0 min-w-0 flex-1 flex-col bg-surface"
    >
      <BuildingViewerToolbar
        groups={groups}
        groupValue={isAll ? ALL_GROUPS_KEY : (groupKey ?? '')}
        detail={detail}
        exploded={exploded}
        wallsHidden={wallsHidden}
        disabled={!hasKnown || canvasError !== null}
        onGroupChange={(key) => {
          setHoverKey(null);
          onSelectionChange({ group: key, floor: null, detail: false });
        }}
        onToggleExploded={() => setExploded((value) => !value)}
        // На вкладке «ВИС» стены включает галочка «Архитектура» в панели.
        onToggleWalls={mep ? undefined : () => setWallsHidden((value) => !value)}
        inside={inside}
        onToggleInside={calc.available ? () => setInside((value) => !value) : undefined}
        onFit={() => setFitSeq((value) => value + 1)}
        onBack={() => onSelectionChange({ ...selection, detail: false })}
      />
      {body}
      {pinGroup !== null && (
        <BuildingSitePinDialog
          projectId={projectId}
          group={pinGroup}
          groups={groups}
          floors={allFloors ?? []}
          onClose={() => setPinGroup(null)}
          onCreated={setCreatedPin}
        />
      )}
    </section>
  );
};
