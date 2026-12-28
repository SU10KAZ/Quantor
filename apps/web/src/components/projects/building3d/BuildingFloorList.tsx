'use client';

import type { CadBuilding3dFloorRead, CadBuilding3dGroupRead } from '@quantor/api-client';
import type { FC, ReactNode } from 'react';

import { AlignmentMark } from '@/components/workspace/cad/building3d/AlignmentMark';
import { alignmentNote, floorKey, sheetCountOf, splitFloors } from '@/lib/cad/building3d-geometry';
import { elevationText, shortFloorName } from '@/lib/cad/floor-names';
import { floorState } from '@/lib/cad/sheet-places';

import { useBuildingChrome } from './shell/building-chrome';
import { FloorRail, type IRailFloor } from './shell/FloorRail';

interface IBuildingFloorListProps {
  /** Этажи выбранного здания (в режиме «Весь объект» - всех зданий). */
  readonly floors: readonly CadBuilding3dFloorRead[];
  /** Режим «Весь объект»: список разбит по зданиям в порядке групп. */
  readonly groups?: readonly CadBuilding3dGroupRead[];
  readonly selectedKey: string | null;
  readonly onWhole: () => void;
  readonly onSelect: (key: string) => void;
  readonly onHover: (key: string | null) => void;
  readonly picker?: ReactNode;
}

/** Этажи здания по листам: с отметкой сверху вниз, без отметки - внизу (в 3D они не строятся). */
export const BuildingFloorList: FC<IBuildingFloorListProps> = ({
  floors,
  groups,
  selectedKey,
  onWhole,
  onSelect,
  onHover,
  picker,
}) => {
  const { places } = useBuildingChrome();
  const rows = (items: readonly CadBuilding3dFloorRead[]): readonly IRailFloor[] => {
    const { known, unknown } = splitFloors(items);
    const sheets = sheetCountOf(items);
    return [...known, ...unknown].map((floor) => {
      const note = alignmentNote(floor, sheets);
      return {
        key: floorKey(floor),
        name: shortFloorName(floor.label, floor.group_label),
        note: floor.elevation_known ? elevationText(floor.base_z_mm) : 'отметка не определена',
        state: floorState(places, [floor]),
        title: note?.title ?? floor.label,
        // В списке - только этаж, которому в модели верить нельзя; остальное - в карточке.
        mark: note?.warn && <AlignmentMark note={note} />,
      };
    });
  };
  return (
    <FloorRail
      picker={picker}
      selectedKey={selectedKey}
      onWhole={onWhole}
      onSelect={onSelect}
      onHover={onHover}
      groups={
        groups === undefined
          ? [{ key: 'all', label: null, floors: rows(floors) }]
          : groups.flatMap((group) => {
              const items = floors.filter((floor) => floor.group_key === group.key);
              return items.length === 0
                ? []
                : [{ key: group.key, label: group.label, floors: rows(items) }];
            })
      }
    />
  );
};
