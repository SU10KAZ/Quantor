'use client';

import type { CadBuilding3dDoorRead, CadBuilding3dFloorRead } from '@quantor/api-client';
import type { FC, ReactNode } from 'react';

import { Button } from '@/components/ui';
import { AlignmentMark } from '@/components/workspace/cad/building3d/AlignmentMark';
import { alignmentNote, alignmentQuality, floorKey } from '@/lib/cad/building3d-geometry';
import { AR_KINDS, arElements, type ArKind, type IArFloor } from '@/lib/cad/building-kinds';
import { countWalls } from '@/lib/cad/building-viewer-geometry';
import { elevationText, shortFloorName } from '@/lib/cad/floor-names';
import type { SheetState } from '@/lib/cad/sheet-state';
import { formatNumber } from '@/lib/cad/view-format';
import type { IBuildingCalcItem, IBuildingCalcSelection } from '@/lib/tender/building-calc-layer';

import { BuildingCeiling } from './BuildingCeiling';
import { BuildingFloorTotals } from './BuildingFloorTotals';
import { FloorCard } from './shell/FloorCard';
import type { IFloorViewParams } from './useFloorViewParams';

interface IBuildingFloorPanelProps {
  readonly floor: IArFloor;
  readonly state: SheetState | null;
  /** Число листов здания выбранного этажа: здание из одного листа совмещать не с чем. */
  readonly groupSheetCount: number;
  readonly view: IFloorViewParams;
  /** Подробный вид уже открыт: кнопка «Этаж подробно» не нужна. */
  readonly detail: boolean;
  readonly onOpenDetail: () => void;
  readonly onOpenSheet: (floor: CadBuilding3dFloorRead) => void;
  /** Включённые расчёты выбранного этажа: по ним раздел «Потолок». */
  readonly calcItems?: readonly IBuildingCalcItem[];
  readonly onSelectCalc?: (selection: IBuildingCalcSelection) => void;
  /** Геометрия включённых расчётов этажа ещё не вся загружена. */
  readonly calcPending?: boolean;
}

const Row: FC<{ label: string; value: ReactNode }> = ({ label, value }) => (
  <div className="flex items-baseline justify-between gap-[var(--s-3)] py-[var(--s-1)] text-sm">
    <dt className="flex-none text-muted">{label}</dt>
    <dd className="min-w-0 text-right [overflow-wrap:anywhere]">{value}</dd>
  </div>
);

const NOT_DEFINED = 'не определена, показана типовая';
const BY_STACK = 'не определена, показана по отметке следующего этажа';

const meters = (mm: number): string => formatNumber(mm / 1000, 3, 'м');

/** «Окна: принятые N, кандидаты M» (кандидат - вид фасада не принят); окон не запрошено - «—». */
export const windowsSummary = (windows: CadBuilding3dFloorRead['windows']): string => {
  if (windows === null || windows === undefined) return '—';
  const candidates = windows.filter((window) => !window.accepted).length;
  return `принятые ${windows.length - candidates}, кандидаты ${candidates}`;
};

const AR_ROWS: Readonly<Record<ArKind, string>> = {
  doors: 'Двери',
  lift_doors: 'Двери лифтов',
  lintels: 'Перемычки',
  stairs: 'Лестницы',
  shafts: 'Шахты лифтов',
};

const EXCLUDED: Readonly<Record<NonNullable<CadBuilding3dDoorRead['excluded_reason']>, string>> = {
  marker_row: 'маячный ряд',
  without_finish: 'квартира без отделки',
  no_gap: 'нет проёма',
  height_missing: 'нет высоты',
};

/** Строки АР карточки: только то, что есть на этаже; ответ без АР - ни одной. */
export const arSummaryRows = (floor: IArFloor): readonly (readonly [string, string])[] => {
  const elements = arElements(floor);
  const rows = AR_KINDS.filter((kind) => elements[kind].length > 0).map((kind) => {
    const total = elements[kind].length;
    const assumed = elements[kind].filter(Boolean).length;
    return [
      AR_ROWS[kind],
      assumed > 0 ? `${total}, по допущению ${assumed}` : String(total),
    ] as const;
  });
  const skipped = new Map<string, number>();
  for (const { excluded_reason: reason } of floor.doors ?? [])
    if (reason) skipped.set(EXCLUDED[reason], (skipped.get(EXCLUDED[reason]) ?? 0) + 1);
  if (skipped.size === 0) return rows;
  const reasons = [...skipped].map(([reason, count]) => `${reason} ${count}`).join(', ');
  return [...rows, ['Двери не показаны', reasons]];
};

/** Шахты этажа, у которых не на всех уровнях есть вырез в плите или есть разрыв по высоте. */
export const shaftWarning = (floor: IArFloor): string | null => {
  const broken = (floor.lift_shafts ?? []).filter((shaft) => shaft.missing_slab_openings?.length);
  if (broken.length === 0) return null;
  const places = new Set(broken.flatMap((shaft) => shaft.missing_slab_openings ?? [])).size;
  return `Шахт лифтов с разрывами: ${broken.length}. Уровней без выреза в плите или с разрывом по высоте: ${places}. Проверьте отверстия плит на листах.`;
};

/** Карточка этажа по листу АР: количества листа считает сервер, параметры этажа - в «Подробнее». */
export const BuildingFloorPanel: FC<IBuildingFloorPanelProps> = ({
  floor,
  state,
  groupSheetCount,
  view,
  detail,
  onOpenDetail,
  onOpenSheet,
  calcItems = [],
  onSelectCalc,
  calcPending = false,
}) => {
  const note = alignmentNote(floor, groupSheetCount);
  const typical = floor.typical_of ?? null;
  const heightUnknown = floor.floor_height_source === 'derived_stack' ? BY_STACK : NOT_DEFINED;
  const counts = countWalls(floor.walls);
  const pendingHeights = floor.walls?.filter((wall) => wall.height_pending).length ?? 0;
  const shafts = shaftWarning(floor);
  const place = [
    floor.corps ? `Корпус ${floor.corps}` : null,
    floor.section ? `секция ${floor.section}` : null,
  ]
    .filter((part): part is string => part !== null)
    .join(', ');

  return (
    <FloorCard
      title={shortFloorName(floor.label, floor.group_label)}
      place={place}
      state={state}
      elevation={floor.elevation_known ? elevationText(floor.base_z_mm) : null}
      onOpenPlan={() => onOpenSheet(floor)}
      secondary={
        !detail && (
          <Button
            variant="ghost"
            className="w-full justify-center"
            disabled={view.params === null}
            onClick={onOpenDetail}
          >
            Этаж подробно в 3D
          </Button>
        )
      }
      details={
        <dl className="divide-y divide-border">
          <Row
            label="Высота этажа"
            value={
              floor.floor_height_known
                ? meters(floor.floor_height_mm)
                : `${heightUnknown} (${meters(floor.floor_height_mm)})`
            }
          />
          <Row
            label="Толщина плиты"
            value={
              floor.slab_thickness_known
                ? meters(floor.slab_thickness_mm)
                : `${NOT_DEFINED} (${meters(floor.slab_thickness_mm)})`
            }
          />
          {note && <Row label="Совмещение" value={<AlignmentMark note={note} />} />}
          {floor.alignment === 'axes' && (
            <Row label="Качество совмещения" value={alignmentQuality(floor)} />
          )}
          {counts && (
            <>
              <Row label="Монолит, конструкций" value={String(counts.monolith)} />
              <Row label="Кладка, конструкций" value={String(counts.masonry)} />
              {counts.partition > 0 && (
                <Row label="Перегородки ГКЛ, конструкций" value={String(counts.partition)} />
              )}
              <Row label="Окна" value={windowsSummary(floor.windows)} />
            </>
          )}
          {arSummaryRows(floor).map(([label, value]) => (
            <Row key={label} label={label} value={value} />
          ))}
        </dl>
      }
    >
      {typical === null ? (
        <BuildingFloorTotals params={view.params} pending={view.pending} state={state} />
      ) : (
        // Объёмы листа у копии не показываются: типовой лист посчитан один раз, на своём этаже.
        <p className="text-sm text-muted [overflow-wrap:anywhere]">
          Этаж показан по типовому листу «{typical}»: геометрия листа на отметке этого этажа. В
          объёмы листа этаж не входит.
        </p>
      )}
      {pendingHeights > 0 && (
        <p className="text-xs text-warning">
          Участков стен без высоты: {pendingHeights}. Эти контуры видны на листе, но не показаны в
          3D. Проверьте помещения и высоты на листе.
        </p>
      )}
      {shafts !== null && <p className="text-xs text-warning">{shafts}</p>}
      {onSelectCalc && (
        <BuildingCeiling
          items={calcItems}
          floorKey={floorKey(floor)}
          floorLabel={floor.label}
          onSelect={onSelectCalc}
          pending={calcPending}
        />
      )}
    </FloorCard>
  );
};
