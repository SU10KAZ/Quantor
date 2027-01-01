'use client';

import type {
  CadBuilding3dFloorRead,
  CadBuilding3dGroupRead,
  CadSitePinRead,
} from '@quantor/api-client';
import { useEffect, useMemo, useState, type FC, type ReactNode } from 'react';

import { Button } from '@/components/ui';
import { IconChevronLeft } from '@/components/ui/icons';
import { CadFloor3dLazy } from '@/components/workspace/cad/floor3d/CadFloor3dLazy';
import {
  filterFloorsByGroup,
  floorKey,
  resolveGroupKey,
  sheetCountOf,
  splitFloors,
} from '@/lib/cad/building3d-geometry';
import { useCadBuilding3dWalls } from '@/lib/cad/building3d-queries';
import {
  arKindsOf,
  withLiftShafts,
  withoutKinds,
  type BuildingKind,
  type IArFloor,
} from '@/lib/cad/building-kinds';
import { sheetFloorTone } from '@/lib/cad/building-viewer-colors';
import { ALL_GROUPS_KEY } from '@/lib/cad/building-viewer-layout';
import { cadErrorText } from '@/lib/cad/errors';
import { withFacadeShells } from '@/lib/cad/facade-shell';
import { shortFloorName } from '@/lib/cad/floor-names';
import { useModelIfcEnabled } from '@/lib/cad/model-ifc-queries';
import { floorState, placeOf } from '@/lib/cad/sheet-places';
import { useCanEditSitePins } from '@/lib/cad/site-pin-queries';
import {
  calcRefOf,
  sameCalcObject,
  type IBuildingCalcSelection,
} from '@/lib/tender/building-calc-layer';
import { neighboursOf } from '@/lib/tender/calc-near';
import { tenderInfo } from '@/lib/tender/info';
import { isElectrical, loadingPercent } from '@/lib/tender/mep-groups';

import { BuildingCalcCard } from './BuildingCalcCard';
import { ClipsOverflowNote } from './BuildingCalcPanel';
import { BuildingFloorList } from './BuildingFloorList';
import { BuildingFloorPanel } from './BuildingFloorPanel';
import { BuildingGroupSelect } from './BuildingGroupSelect';
import { BuildingIfcExport } from './BuildingIfcExport';
import { BuildingLayers } from './BuildingLayers';
import { BuildingMepPanel } from './BuildingMepPanel';
import { BuildingSetup, groupsToSetUp } from './BuildingSetup';
import { BuildingSitePinDialog } from './BuildingSitePinDialog';
import { BuildingSitePinResult } from './BuildingSitePinResult';
import { BuildingViewerCanvas } from './BuildingViewerCanvas';
import { BuildingViewerNotes } from './BuildingViewerNotes';
import { FloorDxfDownload } from './FloorDxfDownload';
import { floorTones } from './ModelColors';
import { useBuildingChrome } from './shell/building-chrome';
import { BuildingShell } from './shell/BuildingShell';
import { WholeCard } from './shell/WholeCard';
import { useBuildingCalc, useCalcLine } from './useBuildingCalc';
import { useBuildingFacades } from './useBuildingFacades';
import { useFloorViewParams } from './useFloorViewParams';
import { usePortions } from './usePortions';

export interface IBuildingViewerSelection {
  /** Выбранное здание (`group_key`) или `all` - «Весь объект»; `null` - по умолчанию. */
  readonly group: string | null;
  /** Ключ выбранного этажа (`floorKey`); `null` - ничего не выбрано. */
  readonly floor: string | null;
  /** Детальный 3D этажа на этой же странице. */
  readonly detail: boolean;
}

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

const Message: FC<{ children: ReactNode; alert?: boolean }> = ({ children, alert = false }) => (
  <p
    role={alert ? 'alert' : 'status'}
    className={alert ? 'p-[var(--s-5)] text-sm text-danger' : 'p-[var(--s-5)] text-sm text-muted'}
  >
    {children}
  </p>
);

/**
/**
 * Здание по листам АР: настоящие стены всех этажей. Щелчок по этажу открывает его карточку, двойной или
 * «Этаж подробно в 3D» - подробный вид на этой же странице (только чтение). «Весь объект» показывает
 * корпуса на своих местах; не поставленные на объект стоят отдельным блоком, полупрозрачные, причина и
 * ручная привязка - в «Настроить модель». Повторный щелчок по выбранному этажу, щелчок в пустоту или Esc
 * снимают выбор. Конструкции выбираются только в подробном виде этажа. Щелчок по изделию расчёта
 * открывает его карточку (ADR-0087).
 */
export const BuildingViewer: FC<IBuildingViewerProps> = ({
  projectId,
  selection,
  onSelectionChange,
  onOpenSheet,
  mep = false,
}) => {
  const query = useCadBuilding3dWalls(projectId);
  const { places } = useBuildingChrome();
  const [hoverKey, setHoverKey] = useState<string | null>(null);
  const [exploded, setExploded] = useState(false);
  const [wallsHidden, setWallsHidden] = useState(mep);
  const [measuring, setMeasuring] = useState(false);
  const [off, setOff] = useState<ReadonlySet<BuildingKind>>(new Set());
  const [fitSeq, setFitSeq] = useState(0);
  const [canvasError, setCanvasError] = useState<string | null>(null);
  const [pinGroup, setPinGroup] = useState<CadBuilding3dGroupRead | null>(null);
  const [createdPin, setCreatedPin] = useState<CadSitePinRead | null>(null);
  const canEditPins = useCanEditSitePins();
  const ifcEnabled = useModelIfcEnabled();

  const groups = useMemo(() => query.data?.groups ?? [], [query.data]);
  const allFloors = useMemo(
    () => query.data && withLiftShafts(query.data.floors, query.data.lift_shafts),
    [query.data],
  );
  // Здание выбранного этажа из адреса важнее умолчания, но не ручного выбора.
  const sheetGroup = useMemo(
    () => (allFloors ?? []).find((item) => floorKey(item) === selection.floor)?.group_key ?? null,
    [allFloors, selection.floor],
  );
  const groupKey = resolveGroupKey(groups, selection.group, sheetGroup);
  // Одно здание - «всего объекта» не отличить от него: режим только при двух и более группах. Он же
  // вид по умолчанию: без выбора (или с устаревшим корпусом в адресе) открывается весь объект. На «ВИС»
  // весь объект - только по выбору человека: сети всех корпусов строятся около минуты.
  const isAll =
    groups.length > 1 &&
    !groups.some((group) => group.key === selection.group) &&
    (!mep || selection.group === ALL_GROUPS_KEY);
  const floors = useMemo<readonly IArFloor[]>(
    () => (isAll ? (allFloors ?? []) : filterFloorsByGroup(allFloors ?? [], groupKey)),
    [allFloors, groupKey, isAll],
  );
  const selected = useMemo(
    () => floors.find((item) => floorKey(item) === selection.floor) ?? null,
    [floors, selection.floor],
  );
  const facades = useBuildingFacades(projectId, floors);
  const drawn = useMemo(
    () => withFacadeShells(withoutKinds(floors, off), facades.shells, facades.on),
    [floors, off, facades.shells, facades.on],
  );
  const tones = useMemo(() => floorTones(drawn), [drawn]);
  const arKinds = useMemo(() => arKindsOf(floors), [floors]);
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
  // Выбрана линия расчёта: этажи вне открытого корпуса догружаются только данными.
  const line = useCalcLine(projectId, floors, allFloors, calc, calcPick);
  // По всем загруженным расчётам, а не по порциям холста: иначе догрузка снимала бы выбор.
  const calcRef = useMemo(
    () => (calcPick === null ? null : calcRefOf(line.items, calcPick)),
    [line.items, calcPick],
  );
  // Расчёт выключен, корпус сменён или объект исчез из данных - выбор снят.
  if (calcPick !== null && calcRef === null) setCalcPick(null);
  const calcInfo = useMemo(
    () => (calcRef === null ? null : tenderInfo(calcRef, { joint: calcPick?.joint })),
    [calcRef, calcPick],
  );
  // «Рядом»: пучок под щелчком и кабели лотка.
  const neighbours = useMemo(
    () => (calcPick === null ? [] : neighboursOf(line.items, calcPick)),
    [line.items, calcPick],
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
  const shownGroups = isAll ? groups : groups.filter((group) => group.key === groupKey);
  const hasLost = isAll && groups.some((group) => group.placement === 'none');
  // Состояние листа неизвестно - значит, принятым его не называем.
  const unverified = floors.some((floor) => placeOf(places, floor)?.state !== 'done');
  const canvasReady = hasKnown && canvasError === null;
  // Снимок для главной - только когда здание пришло целиком, в нём ничего не скрыто и не добавлено; «ВИС» - не он.
  const complete =
    !mep &&
    !wallsHidden &&
    query.isSuccess &&
    !query.isFetching &&
    off.size === 0 &&
    facades.on.size === 0;
  const snapshotVersion = complete ? `ar:${query.dataUpdatedAt}` : null;

  // `null` - выбор снят (повторный щелчок по этажу, щелчок в пустоту).
  const select = (key: string | null): void =>
    onSelectionChange({ ...selection, floor: key, detail: key !== null && detail });
  const openDetail = (key: string): void => {
    setHoverKey(null);
    onSelectionChange({ ...selection, floor: key, detail: true });
  };
  const showWhole = (): void => {
    setFitSeq((value) => value + 1);
    if (selection.floor !== null) onSelectionChange({ ...selection, floor: null, detail: false });
  };
  const toggleMeasure = (): void => {
    setHoverKey(null);
    if (!measuring) setExploded(false);
    setMeasuring(!measuring);
  };

  // Esc снимает сначала объект расчёта, потом этаж. Подробный вид Esc обрабатывает сам. Фокус на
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

  if (query.isPending) return <Message>Загружаем здание…</Message>;
  if (query.isError) {
    return (
      <div className="flex flex-col items-start gap-[var(--s-3)] p-[var(--s-5)]">
        <p role="alert" className="text-sm text-danger [overflow-wrap:anywhere]">
          {cadErrorText(query.error)}
        </p>
        <Button className="min-h-[44px]" onClick={() => void query.refetch()}>
          Повторить
        </Button>
      </div>
    );
  }

  let stage: ReactNode;
  if (detail && selected !== null) {
    stage =
      view.params === null ? (
        <Message>
          {view.pending ? 'Загружаем лист этажа…' : 'У листа этажа нет готового расчёта.'}
        </Message>
      ) : (
        <CadFloor3dLazy
          key={floorKey(selected)}
          params={view.params}
          slabTone={sheetFloorTone(selected)}
          readOnly
        />
      );
  } else if (canvasError !== null) {
    stage = <Message alert>{canvasError}</Message>;
  } else if (floors.length === 0) {
    stage = <Message>Нет листов с конструкциями</Message>;
  } else if (!hasKnown) {
    stage = <Message>Ни у одного этажа не определена отметка: в 3D нечего строить.</Message>;
  } else {
    // Фрагмент постоянный: карточка объекта не должна пересоздавать холст.
    stage = (
      <>
        <BuildingViewerCanvas
          floors={drawn}
          allGroups={isAll ? groups : null}
          selectedKey={selection.floor}
          hoverKey={hoverKey}
          exploded={exploded}
          wallsHidden={wallsHidden}
          measuring={measuring}
          fitSeq={fitSeq}
          calcItems={calcItems}
          calcShells={inside ? 'ghost' : 'solid'}
          calcSelection={calcPick}
          calcLineItems={line.linkItems}
          // Кабели в лотках всего объекта не различить, а строить их дольше всего: там - на выбранном этаже.
          calcContentsEverywhere={mep && !isAll}
          onClipsOverflow={setClipsOverflow}
          onCalcSelect={pickCalc}
          snapshotVersion={snapshotVersion}
          onHover={setHoverKey}
          onSelect={select}
          onOpenDetail={openDetail}
          onError={setCanvasError}
        />
        {calcInfo !== null && calcPick !== null && (
          <BuildingCalcCard
            key={`${calcPick.floorKey}:${calcPick.calcId}:${calcPick.id}`}
            info={calcInfo}
            onClose={() => setCalcPick(null)}
            nearby={neighbours.map(({ label, selection: next }) => ({
              label,
              onSelect: () => setCalcPick(next),
            }))}
          />
        )}
      </>
    );
  }

  const mepLoading = mep && !detail ? loadingPercent(calc.rows) : null;
  const selectedName =
    selected === null ? 'Всё здание' : shortFloorName(selected.label, selected.group_label);
  return (
    <>
      <BuildingShell
        label="Здание по листам АР"
        current={selectedName}
        unverified={unverified}
        whole={selected === null}
        onWhole={showWhole}
        measuring={measuring && canvasReady}
        onMeasure={canvasReady ? toggleMeasure : undefined}
        layersLabel={mep ? 'Сети' : undefined}
        notes={(openSetup) => (
          <>
            {hasLost && (
              <button
                type="button"
                className="pointer-events-auto rounded-[var(--radius-sm)] border border-border bg-surface px-[var(--s-3)] py-[var(--s-1)] text-left text-xs text-muted hover:text-text"
                onClick={openSetup}
              >
                Полупрозрачные корпуса не поставлены на объект: их место условное
              </button>
            )}
            {clipsOverflow && canvasReady && <ClipsOverflowNote />}
            {mepLoading !== null && (
              <p
                role="status"
                className="tabular rounded-[var(--radius-sm)] border border-border bg-surface px-[var(--s-3)] py-[var(--s-1)] text-xs text-muted"
              >
                {`Сети: загрузка ${mepLoading} %`}
              </p>
            )}
            {mep && calc.loaded && !calc.available && (
              <p
                role="status"
                className="rounded-[var(--radius-sm)] border border-border bg-surface px-[var(--s-3)] py-[var(--s-1)] text-xs text-muted"
              >
                Расчётов сетей на этажах нет
              </p>
            )}
          </>
        )}
        strip={
          detail ? (
            <div className="flex flex-none items-center gap-[var(--s-3)] border-b border-border bg-surface px-[var(--s-3)] py-[var(--s-1)] max-md:justify-end">
              <Button
                variant="ghost"
                icon={<IconChevronLeft />}
                onClick={() => onSelectionChange({ ...selection, detail: false })}
              >
                К зданию
              </Button>
              <span className="min-w-0 truncate text-sm text-muted max-md:hidden">
                {selectedName}
              </span>
            </div>
          ) : undefined
        }
        rail={
          <BuildingFloorList
            floors={floors}
            groups={isAll ? groups : undefined}
            selectedKey={selection.floor}
            onWhole={showWhole}
            onSelect={select}
            onHover={setHoverKey}
            picker={
              <BuildingGroupSelect
                groups={groups}
                value={isAll ? ALL_GROUPS_KEY : (groupKey ?? '')}
                onChange={(key) => {
                  setHoverKey(null);
                  onSelectionChange({ group: key, floor: null, detail: false });
                }}
              />
            }
          />
        }
        stage={stage}
        layers={
          canvasReady && (
            <BuildingLayers
              off={off}
              onOff={setOff}
              exploded={exploded}
              explodeDisabled={measuring}
              onExploded={setExploded}
              calc={calc}
              mepPanel={
                mep ? (
                  <BuildingMepPanel
                    rows={calc.rows}
                    onToggle={calc.onToggle}
                    wallsShown={!wallsHidden}
                    onWalls={(shown) => setWallsHidden(!shown)}
                  />
                ) : undefined
              }
              wallsHidden={wallsHidden}
              onWallsHidden={setWallsHidden}
              inside={inside}
              onInside={setInside}
              tones={tones}
              arKinds={arKinds}
              facades={facades}
            />
          )
        }
        download={
          floors.length > 0 && (
            <div className="divide-y divide-border">
              {ifcEnabled && <BuildingIfcExport projectId={projectId} />}
              {selected !== null && view.params !== null ? (
                <FloorDxfDownload
                  key={floorKey(selected)}
                  params={view.params}
                  floorName={selectedName}
                />
              ) : (
                <p className="p-[var(--s-5)] text-xs text-muted">
                  Чтобы скачать этаж в DXF, выберите его на модели или в списке
                </p>
              )}
            </div>
          )
        }
        setup={
          (createdPin !== null || groupsToSetUp(shownGroups).length > 0) && (
            <>
              {createdPin !== null && (
                <BuildingSitePinResult pin={createdPin} onDismiss={() => setCreatedPin(null)} />
              )}
              <BuildingSetup
                projectId={projectId}
                groups={shownGroups}
                canEdit={canEditPins}
                onPin={setPinGroup}
              />
            </>
          )
        }
        card={
          <>
            {selected === null ? (
              <WholeCard />
            ) : (
              <BuildingFloorPanel
                floor={selected}
                state={floorState(places, [selected])}
                groupSheetCount={groupSheetCount}
                view={view}
                detail={detail}
                onOpenDetail={() => openDetail(floorKey(selected))}
                onOpenSheet={onOpenSheet}
                calcItems={floorItems}
                calcPending={selection.floor !== null && calc.pendingFloors.has(selection.floor)}
                onSelectCalc={setCalcPick}
              />
            )}
            <BuildingViewerNotes
              warnings={query.data.warnings ?? []}
              serviceSheets={query.data.service_sheets ?? []}
            />
          </>
        }
      />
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
    </>
  );
};
