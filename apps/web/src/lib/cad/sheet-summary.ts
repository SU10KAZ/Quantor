import type { CadConstructionsRead } from '@quantor/api-client';

import { isFloorSlab, isFramePartition, isMonolith } from './construction-labels';
import {
  STATUS_GROUP_PREFIX,
  statusIds,
  sumGroups,
  type ConstructionGroup,
  type IGroupSum,
} from './constructions';

/** Итоги листа и строки того, что требует внимания: общие для свода и карточки «Итог листа». */

export const roundVolume = (value: number): number => Math.round(value * 10_000) / 10_000;

/** Итог по группам: шт., длина, площадь - только стен, объём - со стенами и перемычками. */
export const sumWithLintels = (
  groups: readonly ConstructionGroup[],
  pick: (group: ConstructionGroup) => boolean,
): IGroupSum | null => {
  const walls = sumGroups(groups, (group) => group.element !== 'lintel' && pick(group));
  const lintels = groups.filter((group) => group.element === 'lintel' && pick(group));
  if (lintels.length === 0) return walls;
  const volume = lintels.reduce((total, group) => total + (group.volume_m3 ?? 0), 0);
  const base = walls ?? { count: 0, length_m: 0, wall_area_m2: 0, volume_m3: 0 };
  return { ...base, volume_m3: roundVolume(base.volume_m3 + volume) };
};

export interface ISheetSpecial {
  readonly key: string;
  readonly label: string;
  readonly count: number;
  /** Конструкции строки; пусто - показать на чертеже нечего. */
  readonly ids: readonly string[];
}

export const sheetSpecials = (data: CadConstructionsRead): readonly ISheetSpecial[] => {
  const { constructions, summary } = data;
  const materialCheckIds = constructions
    .filter((item) => item.computed.warnings.includes('material_check'))
    .map((item) => item.id);

  return [
    {
      key: `${STATUS_GROUP_PREFIX}thickness_check`,
      label: 'Толщина не определена',
      count: summary.thickness_check_count,
      ids: statusIds(constructions, 'thickness_check'),
    },
    {
      key: `${STATUS_GROUP_PREFIX}height_missing`,
      label: 'Нет высоты',
      count: summary.height_missing_count,
      ids: statusIds(constructions, 'height_missing'),
    },
    {
      key: `${STATUS_GROUP_PREFIX}material_check`,
      label: 'Проверить материал',
      count: materialCheckIds.length,
      ids: materialCheckIds,
    },
    { key: 'gaps', label: 'Проёмы без данных', count: summary.unaccounted_gap_openings, ids: [] },
    { key: 'doors', label: 'Двери без стены', count: summary.door_openings_without_host, ids: [] },
    {
      key: 'lintels',
      label: 'Перемычки без объёма',
      count: summary.lintels_without_volume ?? 0,
      ids: [],
    },
  ];
};

/** То же без пустых строк: только то, что на этом листе есть. */
export const sheetAttention = (data: CadConstructionsRead): readonly ISheetSpecial[] =>
  sheetSpecials(data).filter((row) => row.count > 0);

export interface ISheetSum {
  readonly label: string;
  readonly value: number;
  readonly unit: string;
  readonly digits: number;
}

export const sheetSums = ({ totals, openings }: CadConstructionsRead): readonly ISheetSum[] => {
  const walls = totals.filter((group) => !isFloorSlab(group.kind));
  const slabs = totals.filter((group) => isFloorSlab(group.kind) && group.volume_m3 !== null);
  const masonry = sumWithLintels(
    walls,
    (group) => !isMonolith(group.kind) && !isFramePartition(group.kind),
  );
  const monolith = sumWithLintels(walls, (group) => isMonolith(group.kind));
  const frame = sumWithLintels(walls, (group) => isFramePartition(group.kind));
  const pieces = (label: string, kind: 'door' | 'window'): ISheetSum | null => {
    const value = openings.filter((opening) => opening.kind === kind).length;
    return value > 0 ? { label, value, unit: 'шт.', digits: 0 } : null;
  };
  const rows: readonly (ISheetSum | null)[] = [
    masonry && { label: 'Кладка', value: masonry.volume_m3, unit: 'м³', digits: 1 },
    monolith && {
      label: 'Монолит, для сверки с КР',
      value: monolith.volume_m3,
      unit: 'м³',
      digits: 1,
    },
    frame && { label: 'Перегородки ГКЛ', value: frame.wall_area_m2, unit: 'м²', digits: 1 },
    slabs.length > 0
      ? {
          label: 'Плита перекрытия',
          value: slabs.reduce((sum, group) => sum + (group.volume_m3 ?? 0), 0),
          unit: 'м³',
          digits: 1,
        }
      : null,
    pieces('Двери', 'door'),
    pieces('Окна', 'window'),
  ];
  return rows.filter((row): row is ISheetSum => row !== null);
};
