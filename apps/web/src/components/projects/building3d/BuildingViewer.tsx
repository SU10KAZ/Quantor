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

import { BuildingFloorList } from './BuildingFloorList';
import { BuildingFloorPanel } from './BuildingFloorPanel';
import { BuildingGroupSelect } from './BuildingGroupSelect';
import { BuildingIfcExport } from './BuildingIfcExport';
import { BuildingLayers } from './BuildingLayers';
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
import { useBuildingCalc } from './useBuildingCalc';
import { useBuildingFacades } from './useBuildingFacades';
import { useFloorViewParams } from './useFloorViewParams';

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
 * Здание по листам АР: настоящие стены всех этажей. Щелчок по этажу открывает его карточку, двойной или
 * «Этаж подробно в 3D» - подробный вид на этой же странице (только чтение). «Весь объект» показывает
 * корпуса на своих местах; не поставленные на объект стоят отдельным блоком, полупрозрачные, причина и
 * ручная привязка - в «Настроить модель». Повторный щелчок по выбранному этажу, щелчок в пустоту или Esc
 * снимают выбор. Конструкции выбираются только в подробном виде этажа.
 */
export const BuildingViewer: FC<IBuildingViewerProps> = ({
  projectId,
  selection,
  onSelectionChange,
  onOpenSheet,
}) => {
  const query = useCadBuilding3dWalls(projectId);
  const { places } = useBuildingChrome();
  const [hoverKey, setHoverKey] = useState<string | null>(null);
  const [exploded, setExploded] = useState(false);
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
  // вид по умолчанию: без выбора (или с устаревшим корпусом в адресе) открывается весь объект.
  const isAll = groups.length > 1 && !groups.some((group) => group.key === selection.group);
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
  const calc = useBuildingCalc(projectId, floors);
  const view = useFloorViewParams(projectId, selected);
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
  // Снимок для главной - только когда здание пришло целиком, в нём ничего не скрыто и не добавлено.
  const complete = query.isSuccess && !query.isFetching && off.size === 0 && facades.on.size === 0;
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

  // Esc снимает выбор этажа. Подробный вид Esc обрабатывает сам. Фокус на переключателе здания Esc не
  // мешает: открытый список закрывается браузером и до страницы нажатие не доходит.
  useEffect(() => {
    if (detail || selection.floor === null) return undefined;
    const onKey = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement)
        return;
      onSelectionChange({ ...selection, floor: null, detail: false });
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [detail, selection, onSelectionChange]);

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
    stage = (
      <BuildingViewerCanvas
        floors={drawn}
        allGroups={isAll ? groups : null}
        selectedKey={selection.floor}
        hoverKey={hoverKey}
        exploded={exploded}
        measuring={measuring}
        fitSeq={fitSeq}
        calcItems={calc.items}
        snapshotVersion={snapshotVersion}
        onHover={setHoverKey}
        onSelect={select}
        onOpenDetail={openDetail}
        onError={setCanvasError}
      />
    );
  }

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
        notes={(openSetup) =>
          hasLost && (
            <button
              type="button"
              className="pointer-events-auto rounded-[var(--radius-sm)] border border-border bg-surface px-[var(--s-3)] py-[var(--s-1)] text-left text-xs text-muted hover:text-text"
              onClick={openSetup}
            >
              Полупрозрачные корпуса не поставлены на объект: их место условное
            </button>
          )
        }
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
